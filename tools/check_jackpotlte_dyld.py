#!/usr/bin/env python3
"""Trace pinned local 20H392 dyld under Unicorn with a synthetic exec stack.

By default stop at mprotect. With --kernel verify linked dispatch entries
and model calls through the first Sandbox request. With --missing-sandbox
feed back only the linked missing-policy error, then stop at the AMFI request.
With --ignition, test the missing response for both, then trace device opens
and the root status request made by libignition. Stop at the proposed abort
or the first openat of the shared cache after a missing cache directory.
With --catalog, also use the linked HFSX reader to trace to the original
loader's file signature request. Replay the successful v67 return and stop
at the next mmap request. For indexed kernels, model successful file I/O
and inspect the proposed shared region without executing any cache code.
Never grant a policy decision or dispatch guest calls to the host or a phone.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_INTR, UC_MODE_ARM, UC_PROT_READ
from unicorn.arm64_const import (
    UC_ARM64_REG_SP, UC_ARM64_REG_PC, UC_ARM64_REG_X0, UC_ARM64_REG_X1,
    UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X16,
    UC_ARM64_REG_NZCV, UC_ARM64_REG_TPIDRRO_EL0,
)

from inspect_jackpotlte_hfsx import IOS16_FILES, require
from check_jackpotlte_target import CATALOG_ARGS, PAIR_ARGS, pair_capable


def map_image(cpu, data, slide):
    commands, length = struct.unpack_from("<II", data, 16)
    pos, entry, const = 32, None, None
    for _ in range(commands):
        cmd, size = struct.unpack_from("<II", data, pos)
        if cmd == 0x19:  # LC_SEGMENT_64
            addr, n, off, count, _, prot = struct.unpack_from("<4QII", data, pos + 24)
            if prot:
                cpu.mem_map(addr + slide, n, prot)
                cpu.mem_write(addr + slide, data[off:off + count])
            if data[pos+8:pos+24].rstrip(b"\0") == b"__DATA_CONST":
                const = addr + slide, n
        elif cmd == 5:  # LC_UNIXTHREAD, ARM_THREAD_STATE64
            require(struct.unpack_from("<II", data, pos + 8) == (6, 68), "bad thread state")
            pc, = struct.unpack_from("<Q", data, pos + 16 + 32 * 8)
            entry = pc + slide
        pos += size
    require(pos == 32 + length and const, "invalid load commands")
    return entry, const


# Match the A8 DEVELOPMENT arm64 sysent and mach_trap_t layouts.
BSD = {74: ("_mprotect", 3), 372: ("_thread_selfid", 0), 294: ("_shared_region_check_np", 1),
       20: ("_getpid", 0), 5: ("_open", 3), 92: ("_sys_fcntl", 3), 6: ("_sys_close", 1),
       381: ("___mac_syscall", 3), 4: ("_write", 3), 90: ("_sys_dup2", 2), 202: ("_sysctl", 6),
       242: ("_fsctl", 4), 345: ("_statfs64", 2), 463: ("_openat", 4),
       339: ("_sys_fstat64", 2), 153: ("_pread", 4), 427: ("_fsgetpath", 4),
       536: ("_shared_region_map_and_slide_2_np", 4),
       95: ("_fsync", 1), 48: ("_sigprocmask", 3), 521: ("_abort_with_payload", 6)}
MACH = {28: ("_task_self_trap", 0), 26: ("_mach_reply_port", 0),
        10: ("__kernelrpc_mach_vm_allocate_trap", 4), 14: ("__kernelrpc_mach_vm_protect_trap", 5),
        12: ("__kernelrpc_mach_vm_deallocate_trap", 3), 18: ("__kernelrpc_mach_port_deallocate_trap", 2),
        19: ("__kernelrpc_mach_port_mod_refs_trap", 4)}
TRACE = (74, -28, -26, 372, 0x80000000, 294, -10, -14, 20, 5, 92, 6, 381)


def check_missing_policy(cpu, symbols, target, request):
    """Run the linked MAC dispatcher with an empty list and two unmatched entries."""
    from check_jackpotlte_console import ARGS, TOP, PATH
    from unicorn import UC_HOOK_CODE
    from unicorn.arm64_const import UC_ARM64_REG_LR

    def validate(mu, addr, size, _):
        # Only the synthetic user pointer needs a stand-in address-space validator.
        mu.reg_write(UC_ARM64_REG_X0, 0)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    address = symbols["_copy_validate"]
    hook = cpu.hook_add(UC_HOOK_CODE, validate, begin=address, end=address)
    stop = ARGS + 1024
    entries, conf, name, ops = (ARGS + n for n in (1104, 1120, 1248, 1280))
    cpu.mem_write(PATH, target + b"\0")
    cpu.mem_write(ARGS, struct.pack("<QQQ", PATH, request, 0))
    cpu.mem_write(entries, struct.pack("<Q", conf))
    cpu.mem_write(conf, struct.pack("<Q24xQ", name, ops))
    for n, policy, slot in ((0, b"", 0), (1, target + b"Test", 1), (1, target, 0)):
        cpu.mem_write(symbols["_mac_policy_list"], struct.pack("<6IQ", n, n, 0, n, 0, n, entries))
        cpu.mem_write(name, policy + b"\0")
        cpu.mem_write(ops + 117 * 8, struct.pack("<Q", slot))
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.reg_write(UC_ARM64_REG_X0, ARGS + 128)
        cpu.reg_write(UC_ARM64_REG_X1, ARGS)
        cpu.reg_write(UC_ARM64_REG_X2, ARGS + 256)
        cpu.emu_start(symbols["___mac_syscall"], stop, count=2000)
        require(cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP,
                "MAC dispatcher did not return")
        require(cpu.reg_read(UC_ARM64_REG_X0) == 103, "expected ENOPOLICY")
    cpu.hook_del(hook)
    print(f"{target.decode()} {request} returned ENOPOLICY for empty, different-name and no-callback fixtures")
    return cpu.reg_read(UC_ARM64_REG_X0)


def check_ignition_registry(data, symbols):
    """Run XNU name2oid on the linked early-registration records only.

    The emulator lacks runtime drivers. Rebuild the static lists in memory,
    preserving parents, names and handlers. Numeric OID_AUTO assignments are
    illustrative. The test only uses name resolution and the component count.
    """
    from check_jackpotlte_console import ARGS, SLIDE, TOP, PATH, machine, parse_macho
    from unicorn.arm64_const import UC_ARM64_REG_LR

    segments = parse_macho(data)["segments"]
    cpu = machine(data, segments)
    boot, = (s for s in segments if s["name"] == "__BOOTDATA")
    base = boot["vmaddr"] - SLIDE
    cpu.mem_map(base, boot["vmsize"])
    cpu.mem_write(base, data[boot["fileoff"]:boot["fileoff"] + boot["filesize"]])

    # The keys are the actual list heads in the kernel, including children
    # of kern, hw, security and security.mac. Only these branches are queried.
    heads = {symbols[f"_sysctl__{name}children"]: 0 for name in ("", "kern_", "security_", "security_mac_", "hw_")}
    seen = set()
    for name, address in sorted(symbols.items()):
        if not name.startswith("___startup_SYSCTL_entry_"):
            continue
        phase, function, oid = struct.unpack("<3Q", cpu.mem_read(address, 24))
        if function != symbols["_sysctl_register_oid_early"] + SLIDE:
            continue
        node = oid - SLIDE
        require(phase & 0xffffffff == 15 and node not in seen, "unexpected registration record")
        seen.add(node)
        parent, link, number, kind, arg, _, label, handler = struct.unpack("<QQiI4Q", cpu.mem_read(node, 56))
        head = parent - SLIDE
        if head not in heads or number == -2147483648:  # dynamic list anchor
            continue
        require(not link, "early registration already linked")
        cpu.mem_write(node + 8, struct.pack("<Q", heads[head]))
        if number == -1:
            cpu.mem_write(node + 16, struct.pack("<I", 0x1000 + len(seen)))
        if kind & 15 == 1 and not handler and arg:
            cpu.mem_write(node + 24, struct.pack("<Q", arg - SLIDE))
        cpu.mem_write(node + 40, struct.pack("<Q", label - SLIDE))
        heads[head] = node
    for head, first in heads.items():
        require(first, "missing sysctl branch")
        cpu.mem_write(head, struct.pack("<Q", first))

    stop = ARGS + 1024
    def lookup(key, error, components):
        cpu.mem_write(PATH, key + b"\0")
        cpu.mem_write(ARGS, bytes(72))
        for reg, value in ((UC_ARM64_REG_X0, PATH), (UC_ARM64_REG_X1, ARGS), (UC_ARM64_REG_X2, ARGS + 64),
                           (UC_ARM64_REG_LR, stop), (UC_ARM64_REG_SP, TOP)):
            cpu.reg_write(reg, value)
        cpu.emu_start(symbols["_name2oid"], stop, count=400_000)
        require(cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP,
                "name2oid did not return")
        require(cpu.reg_read(UC_ARM64_REG_X0) == error and
                struct.unpack("<Q", cpu.mem_read(ARGS + 64, 8))[0] == components,
                f"unexpected early registry result for {key!r}")

    lookup(b"kern.bootargs", 0, 2)
    lookup(b"kern.dyld_flags", 0, 2)
    lookup(b"security.mac.max_slots", 0, 3)
    lookup(b"hw.target", 0, 2)
    lookup(b"hw.osenvironment", 0, 2)
    lookup(b"security.mac.img4.ignition_blob", 2, 2)
    lookup(b"security.mac.img4.ignition_failure_blob", 2, 2)
    print(f"Linked name2oid with {len(seen)} early registrations found all controls and returned "
          "ENOENT after security.mac for the IMG4 lookup. Runtime registrations are outside this test.")


def pair_stats(files=7, *, indexed=False, fsid=(0, 0)):
    """Expected Darwin statfs64 record for the immutable 20H392 RAM root."""
    from jackpotlte_pair import SIZE, PAGE, STARTUP_SIZE
    size = STARTUP_SIZE if indexed else SIZE
    return struct.pack("<Ii5Q2i4I16s1024s1024s8I", 4096, PAGE, size // 4096, 0, 0, files, 0,
                       *fsid, 0, 0x6d6f636b, 0x5001, 0, b"mockfs", b"/", b"root_device", *([0] * 8))


def check_root_query(data, symbols):
    """Run fsctl_internal through VNOP_IOCTL for a 64-bit process and thread.

    Start with a directory vnode on the linked MockFS vfstable entry.
    A separate direct err_ioctl test below isolates the method itself.
    """
    from check_jackpotlte_console import ARGS, SLIDE, TOP, PATH, machine, parse_macho
    from unicorn import UC_HOOK_CODE
    from unicorn.arm64_const import UC_ARM64_REG_LR
    cpu = machine(data, parse_macho(data)["segments"])
    tab = symbols["_vfstbllist"]
    match, = (tab + i * 96 for i in range(16) if
              cpu.mem_read(tab + i * 96, 15) == struct.pack("<Q", symbols["_mockfs_vfsops"] + SLIDE) + b"mockfs\0")
    flags, = struct.unpack("<I", cpu.mem_read(match + 64, 4))
    require(flags == 4, "expected VFC_VFSGENERICARGS without VFC_VFS64BITREADY")
    stop, vp, mp, ctx = ARGS + 2048, ARGS + 128, ARGS + 512, ARGS + 768
    cpu.mem_write(ARGS, struct.pack("<Q", vp))
    cpu.mem_write(vp + 0x70, struct.pack("<H", 2))
    cpu.mem_write(vp + 0xd8, struct.pack("<Q", mp))
    cpu.mem_write(mp + 0x30, struct.pack("<Q", match))
    cpu.mem_write(PATH, b"untouched")
    seen = []

    def hook(mu, addr, size, name):
        seen.append(name)
        if name == "_VNOP_IOCTL":
            require(mu.reg_read(UC_ARM64_REG_X0) == vp and mu.reg_read(UC_ARM64_REG_X1) == 0x40084a6a,
                    "unexpected root vnode or selector")
        elif name in ("_proc_is64bit", "_uthread_is64bit", "_current_uthread"):
            mu.reg_write(UC_ARM64_REG_X0, ctx + 128 if name == "_current_uthread" else 1)
            mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_VNOP_IOCTL", "_proc_is64bit", "_uthread_is64bit", "_current_uthread", "_err_ioctl"):
        cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])
    for reg, value in ((UC_ARM64_REG_SP, TOP), (UC_ARM64_REG_LR, stop), (UC_ARM64_REG_X0, ctx + 64),
                       (UC_ARM64_REG_X1, ARGS), (UC_ARM64_REG_X2, 0x40084a6a), (UC_ARM64_REG_X3, PATH),
                       (UC_ARM64_REG_X4, 0), (UC_ARM64_REG_X5, ctx)):
        cpu.reg_write(reg, value)
    cpu.emu_start(symbols["_fsctl_internal"], stop, count=5000)
    require(cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP and
            cpu.reg_read(UC_ARM64_REG_X0) == 25 and cpu.mem_read(PATH, 9) == b"untouched" and
            seen == ["_proc_is64bit", "_VNOP_IOCTL", "_current_uthread", "_uthread_is64bit"],
            f"unexpected 64-bit fsctl dispatch {seen}")
    expected = symbols["_a8_pair_stats"] + SLIDE if "_a8_pair_stats" in symbols else 0
    require(cpu.mem_read(symbols["_mockfs_vfsops"] + 40, 8) == struct.pack("<Q", expected),
            "unrecognized MockFS vfs_getattr callback")
    print("Linked arm64 fsctl_internal returned ENOTTY before the MockFS ioctl handler")


def check_ignition_handlers(cpu, symbols):
    """Execute the actual empty environment and unsupported MockFS ioctl handlers."""
    from check_jackpotlte_console import ARGS, SLIDE, TOP
    from unicorn.arm64_const import UC_ARM64_REG_LR

    table = symbols["_mockfs_vnodeop_entries"]
    for index in range(128):
        op, fn = struct.unpack("<QQ", cpu.mem_read(table + 16 * index, 16))
        if not op or op - SLIDE == symbols["_vnop_ioctl_desc"]:
            break
    require(op - SLIDE == symbols["_vnop_ioctl_desc"] and fn - SLIDE == symbols["_err_ioctl"],
            "unexpected MockFS ioctl dispatch")
    for handler, error in (("_err_ioctl", 45), ("_sysctl_osenvironment", 22)):
        stop = ARGS + 1024
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.reg_write(UC_ARM64_REG_X0, ARGS)
        cpu.emu_start(symbols[handler], stop, count=200)
        require(cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP and
                cpu.reg_read(UC_ARM64_REG_X0) == error, f"unexpected {handler} response")
    print("Linked empty OS environment returned EINVAL and MockFS ioctl returned ENOTSUP")


def check_kernel(data, ignition=False):
    from check_jackpotlte_console import SLIDE, machine, parse_macho, read_symbols

    symbols = {k: a - SLIDE for k, a in read_symbols(data)[1].items()}
    cpu = machine(data, parse_macho(data)["segments"])
    for table, stride, offset, count_offset, entries in (
            ("_sysent", 24, 0, 20, BSD), ("_mach_trap_table", 32, 8, 0, MACH)):
        for number, (name, nargs) in entries.items():
            entry = symbols[table] + number * stride
            target, = struct.unpack("<Q", cpu.mem_read(entry + offset, 8))
            count = cpu.mem_read(entry + count_offset, 2 if table == "_sysent" else 1)
            require(target == symbols[name] + SLIDE and int.from_bytes(count, "little") == nargs,
                    f"wrong handler or argument count for {name}")
    for name in ("_platform_syscall", "_thread_set_cthread_self", "_thread_get_cthread_self"):
        require(name in symbols, f"missing {name}")
    print(f"Linked entry points match {len(BSD)} BSD calls, {len(MACH)} Mach traps and ARM thread setup")
    if ignition:
        check_ignition_registry(data, symbols)
        check_ignition_handlers(cpu, symbols)
        check_root_query(data, symbols)
    missing = check_missing_policy(cpu, symbols, b"Sandbox", 2)
    require(missing == check_missing_policy(cpu, symbols, b"AMFI", 90), "different missing-policy errors")
    print("Policy registration requires a runtime inventory, independent of kernel strings.")
    return missing


class CacheTrace:
    """Synthetic successful file calls for the verified 20H392 cache set."""
    mapping = 0x700000000
    device = 1

    def mapped(self, mu, maps, page):
        """Base trace stops at the mapping request."""
        mu.emu_stop()
        return None

    def __init__(self, reader, main, members, forks):
        self.members = members
        self.headers = [reader.read(fork, 0, 16384) for fork in forks]
        # Each pread uses the offset in that file's header. Some tables
        # start at zero, and others are beyond the 16 KiB header mapping.
        self.tables = []
        for fork, header in zip(forks, self.headers):
            offset, = struct.unpack_from("<I", header, 392)
            chunk = reader.read(fork, offset, 0xe00)
            require(len(chunk) == 0xe00, "short subcache table read")
            self.tables.append((offset, chunk))
        table, = struct.unpack_from("<I", main, 392)
        self.paths = [b"dyld_shared_cache_arm64" + suffix + b"\0" for suffix in
                      [b""] + [main[table+56*i+24:table+56*i+56].split(b"\0")[0] for i in range(42)]]
        self.calls = [(nr, fd) for fd in range(1, 44) for nr in (463, 339, 153, 92, 197, 73, 153)]
        self.calls += [(-10, None), (536, None)]

    def step(self, mu, fd, nr, a, b, c, d, e, top, page):
        if nr == 536:
            require(a == 44 and c == 52, "unexpected shared region counts")
            files = list(struct.iter_unpack("<iII", mu.mem_read(b, a*12)))
            maps = list(struct.iter_unpack("<5QII", mu.mem_read(d, c*48)))
            require(files[-1] == (-1, 1, 0) and maps[-1][1:] == (16384, page, 0, 0, 1, 1),
                    "unexpected dynamic config page")
            index = 0
            for i, (_, header, _) in enumerate(self.members):
                table, count = struct.unpack_from("<II", header, 16)
                require(files[i] == (i+1, count, 0 if i else 0x55214000), "bad file or slide")
                for j in range(count):
                    source = struct.unpack_from("<QQQ", header, table+32*j)
                    require(maps[index][:3] == source, "mapping differs from original header")
                    index += 1
            require(index == 51, "incomplete mappings")
            return self.mapped(mu, maps, page)
        header = self.headers[fd-1]
        size = self.members[fd-1][2]
        if nr == 463:
            name = self.paths[fd-1]
            require(a == c == d == 0 and mu.mem_read(b, len(name)) == name, "unexpected cache path")
            return fd
        if nr == 339:
            require(a == fd and top-0x100000 <= b <= top-144, "unexpected cache stat")
            record = bytearray(144)
            struct.pack_into("<IHHQ", record, 0, self.device, 0o100755, 1, 655+fd)
            struct.pack_into("<qqi", record, 96, size, size//512, 4096)
            mu.mem_write(b, bytes(record))
            return 0
        if nr == 153:
            offset, chunk = self.tables[fd-1]
            require(a == fd and top-0x100000 <= b <= top-c and
                    (c, d) in ((len(header), 0), (len(chunk), offset)), "unexpected pread")
            mu.mem_write(b, header if c == len(header) else chunk)
            return c
        if nr == 92:
            require((a, b) == (fd, 97) and mu.mem_read(c, 24) == bytes(8)+header[40:56],
                    "unexpected signature request")
            mu.mem_write(c, header[40:48])
            return 0
        if nr == 197:
            require((a, b, c, d, e, mu.reg_read(UC_ARM64_REG_X5)) == (0, 16384, 5, 0x40002, fd, 0),
                    "unexpected header mmap")
            mu.mem_map(self.mapping, b, UC_PROT_READ)
            mu.mem_write(self.mapping, header)
            return self.mapping
        require(nr == 73 and (a, b) == (self.mapping, 16384), "unexpected header unmap")
        mu.mem_unmap(a, b)
        return 0


class IdentityTrace(CacheTrace):
    """Trace the pinned loader with the v68 or v69 volume identity.

    Simulate an unslid shared region after the real guest constructs the
    mapping request. Map only read-only metadata. No cached code runs.
    """
    reason = b"dyld shared region dynamic config data was not set\n"
    base = 0x180000000
    info = 0x1e5770000  # 20H392 cache metadata accessed at dyld +0x4d05c

    post_map = {"free", "region", "path", "flags", "console", "prefix", "first", "last", "unblock", "abort"}

    def __init__(self, reader, main, members, forks, device):
        super().__init__(reader, main, members, forks)
        self.device = device
        signed = struct.unpack("<i", struct.pack("<I", device))[0]
        self.fsid = (signed, 0x6d6f636b if device else 0)
        self.ids = struct.pack("<qQ", signed, 656)
        self.calls += [(-12, "free")] + [(6, fd) for fd in range(1, 44)]
        self.calls.append((294, "region"))
        if device:
            self.calls += [(427, "path"), (345, None), (202, "flags")]
        else:
            self.calls += [(5, "console"), (4, "prefix"), (4, "first"), (4, "last"),
                           (6, 1), (48, "unblock"), (521, "abort")]
        self.metadata = None
        for fork, header in zip(forks, self.headers):
            off, count = struct.unpack_from("<II", header, 16)
            for j in range(count):
                start, length, pos = struct.unpack_from("<QQQ", header, off + 32*j)
                if start <= self.info and self.info + 16384 <= start + length:
                    require(self.metadata is None, "overlapping cache metadata")
                    self.metadata = reader.read(fork, pos + self.info - start, 16384)
        require(self.metadata is not None, "missing cache metadata")

    def mapped(self, mu, maps, page):
        config = bytes(mu.mem_read(page, 16384))
        offset, size = struct.unpack_from("<QQ", self.headers[0], 0x1f0)
        require(maps[0][0] == self.base and maps[-1][:2] == (self.base + offset, size)
                and config[:32] == b"dyld_data    v0\0" + self.ids, "incorrect guest config")
        for addr, contents in ((self.base, self.headers[0]), (self.base + offset, config),
                               (self.info, self.metadata)):
            mu.mem_map(addr, 16384, UC_PROT_READ)
            mu.mem_write(addr, contents)
        return 0

    def after_map(self, mu, slot, a, b, c, d, e, top, page):
        if slot == "free":
            require((a, b, c) == (0x103, page, 16384), "unexpected VM release")
            mu.mem_unmap(page, 16384)
        elif slot == "region":
            require(top-0x100000 <= a <= top-8, "bad shared region output")
            mu.mem_write(a, struct.pack("<Q", self.base))
        elif slot == "path":
            require(top-0x100000 <= a <= top-1024 and b == 1024 and
                    mu.mem_read(c, 8) == self.ids[:8] and d == 656, "bad fsgetpath identity")
            path = b"/System/Library/Caches/com.apple.dyld/" + self.paths[0]
            mu.mem_write(a, path)
            return len(path)
        elif slot == "flags":
            require(b == 2 and mu.mem_read(a, 8) == struct.pack("<II", 0, 3)
                    and mu.mem_read(e, 16) == b"kern.dyld_flags\0", "wrong post-map query")
            mu.emu_stop()
            return None
        elif slot == "console":
            require(mu.mem_read(a, 13) == b"/dev/console\0" and b == 0x20001,
                    "unexpected abort console")
            return 1  # descriptor zero still refers to the cache directory
        elif slot in ("prefix", "first", "last"):
            msg = {"prefix": b"dyld[1]: ", "first": self.reason[:32],
                   "last": self.reason[32:] + b"\n"}[slot]
            require(a == (2 if slot == "prefix" else 1) and c == len(msg) and
                    mu.mem_read(b, c) == msg, "different dyld output")
            return c
        elif slot == "unblock":
            require(a == 2 and mu.mem_read(b, 4) == struct.pack("<I", 32), "expected SIGABRT")
        else:
            require(slot == "abort" and (a, b) == (6, 9) and
                    mu.mem_read(e, len(self.reason)+1) == self.reason + b"\0", "wrong abort payload")
            mu.emu_stop()
            return None
        return 0


class Ignition:
    """Synthetic file descriptors, console sink and read-only boot argument lookup."""
    def __init__(self, top, occupied, command, root_error, stats, region_errno, cache):
        self.indexed = isinstance(cache, CacheTrace)
        self.cache = cache
        self.stats = stats
        self.region_errno = region_errno
        self.root_error = root_error
        self.failure = (b"statfs failed: 45" if root_error == 25 else
                        b"failed to query root device status: 45")
        self.command = command
        self.top = top
        self.occupied = occupied
        self.output = bytearray()
        self.env_oid = struct.pack("<II", 6, 0x124)
        self.target_oid = struct.pack("<II", 6, 0x125)
        self.page = 0x201000000
        self.calls = []
        self.oid = struct.pack("<II", 1, 0x123)  # local, opaque OID_AUTO fixture
        for fd in range(3):
            self.calls.extend([(5, fd), (90, fd)])
            if occupied:
                self.calls.append((6, fd))
        self.calls += [(5, 3)] + [(4, None)] * 4 + [(202, 0), (202, 1)] + [(4, None)] * 8 + [(202, 2)]

        self.calls += [(4, None)] * 2 + [(202, i) for i in range(3, 7)]
        self.calls += [(242, None)]
        if root_error == 25:
            self.calls.append((345, None))
        if stats:
            # Pinned 20H392 writes configuration and a two-stage ramdisk log.
            self.calls += [(4, None)] * 54 + [(5, "root")] + [(4, None)] * 6
            self.calls += [(6, fd) for fd in (0, 1, 2, 4, 3)]
            self.calls += [(5, "cache"), (294, None), (463, None)]
            if self.indexed:
                self.calls[-1:] = cache.calls
            elif cache:
                self.calls += [(339, None), (153, None), (92, None), (197, None)]
            return
        self.calls += [(-10, None), (5, 4), (95, 4), (202, 7)]
        self.calls += [(4, 2), (4, 2), (48, None), (521, None)]

    def step(self, mu, index, nr, a, b, c, d, e):
        """Negative results are Darwin errno values. None stops the guest."""

        expected, slot = self.calls[index]
        require(nr == expected, "unexpected libignition call")
        if isinstance(self.cache, IdentityTrace) and slot in self.cache.post_map:
            return self.cache.after_map(mu, slot, a, b, c, d, e, self.top, self.page)
        if self.indexed and (nr == 536 or (nr in (463, 339, 153, 92, 197, 73) and slot is not None)):
            return self.cache.step(mu, slot, nr, a, b, c, d, e, self.top, self.page)
        if nr == 5 and slot == "root":
            require(mu.mem_read(a, 2) == b"/\0" and (b, c) == (0x20100000, 0)
                    and b" : ramdisk\n" in self.output, "unexpected ramdisk open")
            return 4
        if nr == 6 and index > 10 and self.stats:
            require(a == slot, "unexpected descriptor cleanup")
            return 0
        if nr == 5 and slot == "cache":
            path = b"/System/Library/Caches/com.apple.dyld/\0"
            require(mu.mem_read(a, len(path)) == path and b == c == 0
                    and self.output.endswith(b"goodbye: ignition sequence complete\n"),
                    "unexpected post-ignition directory")
            return 0 if self.cache else -2  # first free fd, or missing directory
        if nr == 294:
            require(self.top - 0x100000 <= a <= self.top - 8, "second shared-region output off stack")
            return -self.region_errno
        if nr == 463:
            path = b"dyld_shared_cache_arm64\0"
            require(a == (0 if self.cache else 0xffffffff) and mu.mem_read(b, len(path)) == path
                    and c == d == 0, "unexpected main cache openat")
            if self.cache:
                return 1
            mu.emu_stop()
            return None
        if nr == 339:
            require(a == 1 and self.top - 0x100000 <= b <= self.top - 144, "unexpected fstat64")
            # Synthetic stat metadata, using the verified fork length and vnode mode.
            record = bytearray(144)
            struct.pack_into("<IHHQ", record, 0, 1, 0o100400, 1, 10)
            struct.pack_into("<qqi", record, 96, len(self.cache), len(self.cache) // 512, 4096)
            mu.mem_write(b, bytes(record))
            return 0
        if nr == 153:
            require((a, c, d) == (1, 16384, 0) and self.top - 0x100000 <= b <= self.top - c,
                    "expected exact main cache header pread")
            mu.mem_write(b, self.cache[:c])
            return c
        if nr == 92:
            require((a, b) == (1, 97) and self.top - 0x100000 <= c <= self.top - 24 and
                    mu.mem_read(c, 24) == bytes(8) + self.cache[40:56], "unexpected file signature request")
            mu.mem_write(c, self.cache[40:48])  # fs_file_start returns the signed byte count
            return 0
        if nr == 197:
            require((a, b, c, d, e, mu.reg_read(UC_ARM64_REG_X5)) == (0, 16384, 5, 0x40002, 1, 0),
                    "expected a 16 KiB private RX mapping of the main cache header")
            mu.emu_stop()
            return None
        if nr == 5:
            path = b"/dev/null\0" if slot < 3 else b"/dev/console\0"
            flags = (0x20000, 0x20001, 0x20002, 0x20001, 1)[slot]
            require(mu.mem_read(a, len(path)) == path and (b, c) == (flags, 0), "wrong device open")
            return 3 if self.occupied and slot < 3 else slot
        if nr == 90:
            require((a, b) == (3 if self.occupied else slot, slot), "wrong dup2")
            return b
        if nr == 6:
            require(self.occupied and a == 3, "unexpected temporary descriptor")
            return 0
        if nr == 4:
            require(a == (2 if slot == 2 else 3) and 0 < c <= 32, "unexpected console write")
            self.output.extend(mu.mem_read(b, c))
            return c

        if nr == 48:
            require(self.output.endswith(b"failed to write BRA failure blob: 2\n"),
                    "unexpected failure reporting log")
            require(a == 2 and not c and self.top - 0x100000 <= b <= self.top - 4 and
                    mu.mem_read(b, 4) == struct.pack("<I", 1 << 5), "expected SIG_UNBLOCK for SIGABRT")
            return 0
        if nr == 521:
            reason = self.failure + b"\0"
            require((a, b, c, d, e, mu.reg_read(UC_ARM64_REG_X5)) ==
                    (35, 6, 0, 0, self.page + 40, 0x40) and mu.mem_read(e, len(reason)) == reason,
                    "unexpected libignition abort reason")
            mu.emu_stop()
            return None
        if nr == 345:
            require(mu.mem_read(a, 2) == b"/\0" and self.root_error == 25, "unexpected statfs64 fallback")
            if self.stats:
                if self.indexed:
                    ids = self.cache.fsid if isinstance(self.cache, IdentityTrace) else (0, 0)
                    mu.mem_write(b, pair_stats(697, indexed=True, fsid=ids))
                else:
                    mu.mem_write(b, pair_stats(8 if self.cache else 7))
                return 0
            return -45
        if nr == 242:
            require(mu.mem_read(a, 2) == b"/\0" and b == 0x40084a6a and not d and
                    self.top - 0x100000 <= c <= self.top - 8, "unexpected root device query")
            return -self.root_error
        if nr == -10:
            require((a, c, d) == (0x103, 0x4000, 1) and self.top - 0x100000 <= b <= self.top - 8,
                    "unexpected failure allocation")
            mu.mem_map(self.page, c, 3)
            mu.mem_write(b, struct.pack("<Q", self.page))
            return 0
        if nr == 95:
            require(a == 4, "unexpected fsync")
            return 0

        require(b == 2 and self.top - 0x100000 <= d <= self.top - 8, "unexpected sysctl args")
        capacity, = struct.unpack("<Q", mu.mem_read(d, 8))
        require(self.top - 0x100000 <= c <= self.top - capacity, "sysctl output off stack")
        newlen = mu.reg_read(UC_ARM64_REG_X5)
        keys = {0: b"kern.bootargs", 2: b"security.mac.img4.ignition_blob",
                3: b"hw.osenvironment", 5: b"hw.target", 7: b"security.mac.img4.ignition_failure_blob"}
        if slot in keys:
            key = keys[slot]
            require(mu.mem_read(a, 8) == struct.pack("<II", 0, 3) and capacity == 56 and
                    newlen == len(key) and mu.mem_read(e, newlen) == key, "unexpected name2oid")
            if slot == 2:
                require(self.output.startswith(b"Darwin Ignition Sequence Version") and
                        b"ignition level    : 0x5" in self.output, "unexpected ignition log")
                return -2
            if slot == 7:
                require(self.failure in mu.mem_read(self.page, 0x4000),
                        "missing root device status failure")
                return -2  # no early failure-blob sysctl
            data = {0: self.oid, 3: self.env_oid, 5: self.target_oid}[slot]
        else:
            oid = {1: self.oid, 4: self.env_oid, 6: self.target_oid}[slot]
            require(mu.mem_read(a, 8) == oid and not e and not newlen, "unexpected sysctl read")
            if slot == 4:
                return -22
            # v28 ADT target-type, with no chosen/osenvironment value.
            data = self.command.encode() + b"\0" if slot == 1 else b"D22\0"
        require(len(data) <= capacity, "sysctl result too large")
        mu.mem_write(c, data)
        mu.mem_write(d, struct.pack("<Q", len(data)))
        return 0


def check(images, slide, executable, region_errno=None, path_case="normal", shift=12, missing=None,
          occupied=None, command=CATALOG_ARGS, root_error=25, stats=False, cache=None,
          before_start=None, main_slide=0, stack_top=0x166000000):
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    map_image(cpu, images["/sbin/a8launchd"], main_slide)
    start, const = map_image(cpu, images["/usr/lib/dyld"], slide)
    require(start is not None, "missing dyld entry")
    top = stack_top
    cpu.mem_map(top - 0x100000, 0x100000, 3)
    cpu.mem_map(0xfffffc000, 16384, UC_PROT_READ)
    if region_errno is not None:
        require(region_errno in (12, 22), "unknown shared-region case")
        # XNU arm/cpu_capabilities.h and arm/commpage/commpage.c.
        cpu.mem_map(0xfffff4000, 16384, UC_PROT_READ)
        for base in (0xfffff4000, 0xfffffc000):
            cpu.mem_write(base + 0x37, bytes([shift]))
            cpu.mem_write(base + 0x25, bytes([14]))
    at = top - 4096

    def string(value):
        nonlocal at
        ptr = at
        cpu.mem_write(ptr, value + b"\0")
        at += len(value) + 1
        return ptr

    # Main image header, argc, argv, empty environment and sample Apple strings.
    stack = [0x100000000 + main_slide, 1, string(executable), 0, 0,
             string(b"executable_path=" + executable), string(b"stack_guard=0x12345678"),
             string(b"malloc_entropy=0x3456,0x1234"), 0]
    sp = top - 0x2008
    cpu.mem_write(sp, struct.pack(f"<{len(stack)}Q", *stack))
    cpu.reg_write(UC_ARM64_REG_SP, sp)
    require(path_case in ("normal", "no-path", "unsupported"), "unexpected VFS case")
    expected = (74,) if region_errno is None else TRACE
    if path_case == "unsupported":
        expected = TRACE[:10] + (5, 381)
    if missing is not None:
        require(region_errno is not None and missing == 103, "need linked ENOPOLICY")
        expected += (381,)
    prefix = len(expected)
    if occupied is not None:
        require(missing == 103, "ignition requires both missing-policy results")
        require(root_error in (25, 45), "unsupported root status fixture")
        require(not stats or (command == PAIR_ARGS and root_error == 25), "stats require pair and ENOTTY")
        require(cache is None or (stats and (isinstance(cache, CacheTrace) or len(cache) == 393216)), "invalid cache fixture")
        ignition = Ignition(top, occupied, command, root_error, stats, region_errno, cache)
        expected += tuple(n for n, _ in ignition.calls)
    traps = []

    def trap(mu, interrupt, _):
        nr, a, b, c, d, e = (mu.reg_read(r) for r in (UC_ARM64_REG_X16, UC_ARM64_REG_X0,
                            UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4))
        if nr >= 1 << 63:
            nr -= 1 << 64
        traps.append(nr)
        require(interrupt == 2 and tuple(traps) == expected[:len(traps)], f"unexpected traps {traps}")
        value, error = 0, False
        if len(traps) > prefix:
            value = ignition.step(mu, len(traps) - prefix - 1, nr, a, b, c, d, e)
            if value is None:
                return
            if value < 0:
                value, error = -value, True
        elif nr == 74:
            require((a, b, c) == (*const, UC_PROT_READ), "unexpected mprotect")
            if region_errno is None:
                mu.emu_stop()
                return
            mu.mem_protect(a, b, c)
        elif nr == -28:
            value = 0x103  # synthetic task port
        elif nr == -26:
            value = 0x203  # synthetic reply port
        elif nr == 372:
            value = 0x301  # synthetic thread ID
        elif nr == 0x80000000:
            require(d == 2 and a == slide + 0x8dee0, "unexpected ARM thread setup")
            mu.reg_write(UC_ARM64_REG_TPIDRRO_EL0, a)
            value = a
        elif nr == 294:
            require(top - 0x100000 <= a <= top - 8, "expected region output on stack")
            value, error = region_errno, True
        elif nr == -10:
            require((a, c, d) == (0x103, 0x44000, 0x3c000001), "unexpected allocation")
            require(top - 0x100000 <= b <= top - 8, "unexpected allocation output")
            mu.mem_map(0x200000000, c, 3)
            mu.mem_write(b, struct.pack("<Q", 0x200000000))
        elif nr == -14:
            require((a, b, c, d, e) == (0x103, 0x200040000, 0x4000, 1, 0), "wrong guard page")
            mu.mem_protect(b, c, 0)
        elif nr == 20:
            value = 1
        elif nr == 5:
            if traps.count(5) == 1:
                require(b == c == 0 and mu.mem_read(a, len(executable) + 1) == executable + b"\0",
                        "expected read-only reopen of main executable")
                value = 3
            else:
                require(b == 0x100000 and c == 0 and mu.mem_read(a, 6) == b"/sbin\0",
                        "expected /sbin O_DIRECTORY fallback")
            if path_case == "unsupported":
                value, error = 45, True  # ENOTSUP from MockFS open
        elif nr == 92:
            require((a, b) == (3, 50) and top - 0x100000 <= c <= top - 1024, "expected F_GETPATH")
            if path_case == "no-path":
                value, error = 2, True  # ENOENT
            else:
                mu.mem_write(c, executable + b"\0")
        elif nr == 6:
            require(a == 3, "unexpected close")
        elif nr == 381:
            if traps.count(381) == 1:
                require(mu.mem_read(a, 8) == b"Sandbox\0" and b == 2, "unexpected Sandbox request")
                if missing is None:
                    mu.emu_stop()
                    return
                value, error = missing, True
            else:
                require(mu.mem_read(a, 5) == b"AMFI\0" and b == 90 and top - 0x100000 <= c < top,
                        "expected AMFI call after ENOPOLICY")
                if occupied is None:
                    mu.emu_stop()
                    return
                value, error = missing, True
        else:
            raise ValueError(f"unexpected syscall {nr}")
        mu.reg_write(UC_ARM64_REG_X0, value)
        mu.reg_write(UC_ARM64_REG_NZCV, int(error) << 29)

    cpu.hook_add(UC_HOOK_INTR, trap)
    if before_start is not None:
        before_start(cpu, start, const, sp)
    cpu.emu_start(start, 0, count=1000000)
    require(tuple(traps) == expected, f"incomplete trace {traps}")
    pc = cpu.reg_read(UC_ARM64_REG_PC) - slide - 4
    if occupied is not None:
        if isinstance(cache, IdentityTrace):
            require(pc == (0x656a4 if cache.device else 0x64ee0), "unexpected identity trace endpoint")
            outcome = "fsgetpath, statfs64, kern.dyld_flags" if cache.device else "namespace 6 code 9, config unset"
            print(f"{slide:#x} modeled shared region st_dev {cache.device:#x} reached {outcome}")
            return
        if isinstance(cache, CacheTrace):
            require(pc == 0x6561c, "unexpected shared region syscall")
            print(f"{slide:#x} shift {shift} {path_case} modeled 43 F_ADDFILESIGS_RETURN and RX mmap "
                  f"requests, 51 file mappings and config page, stopped at syscall 536 +{pc:#x}")
            return
        if cache:
            require(pc == 0xfa58, "unexpected cache mmap position")
            print(f"{executable.decode()} {slide:#x} shift {shift} errno {region_errno} {path_case} "
                  f"stdio occupied={occupied}, ignition complete, pread 16K, F_ADDFILESIGS_RETURN, RX mmap +{pc:#x}")
            return
        if stats:
            require(pc == 0x652f0, "unexpected cache openat location")
            print(f"{executable.decode()} {slide:#x} shift {shift} errno {region_errno} {path_case} "
                  f"stdio occupied={occupied}, ignition complete, cache directory ENOENT, openat +{pc:#x}")
            return
        require(pc == 0x64ee0, "unexpected ignition stop")
        print(f"{executable.decode()} {slide:#x} shift {shift} errno {region_errno} {path_case} "
              f"stdio occupied={occupied}, libignition root errno {root_error}, abort 35/6 at +{pc:#x}")
        return
    require(pc == (0x6798 if region_errno is None else 0x1011c), "unexpected trap position")
    msg = ("mprotect(__DATA_CONST, read)" if region_errno is None else
           f"kernel shift {shift}, region errno {region_errno}, VFS {path_case}, stopped at __mac_syscall(Sandbox, 2)")
    if missing is not None:
        msg = msg.replace("stopped at __mac_syscall(Sandbox, 2)",
                          "Sandbox returned ENOPOLICY, stopped at __mac_syscall(AMFI, 90)")
    print(f"{executable.decode()} dyld slide {slide:#x}, entry +{start-slide:#x}, {msg} at +{pc:#x}")


def check_early_faults(images, slide):
    """Remove access to one page at a time in an isolated copy of dyld."""
    from unicorn import (UC_HOOK_MEM_INVALID, UC_MEM_FETCH_UNMAPPED, UC_MEM_READ_UNMAPPED,
                         UC_MEM_WRITE_PROT, UcError, UC_ERR_FETCH_UNMAPPED, UC_ERR_READ_UNMAPPED,
                         UC_ERR_WRITE_PROT)

    for name, kind, error, offset in (
            ("entry", UC_MEM_FETCH_UNMAPPED, UC_ERR_FETCH_UNMAPPED, 0x151b0),
            ("stack", UC_MEM_WRITE_PROT, UC_ERR_WRITE_PROT, 0x13c00),
            ("commpage", UC_MEM_READ_UNMAPPED, UC_ERR_READ_UNMAPPED, 0x22b8),
            ("linkedit", UC_MEM_READ_UNMAPPED, UC_ERR_READ_UNMAPPED, 0x2fcc),
            ("data-const", UC_MEM_WRITE_PROT, UC_ERR_WRITE_PROT, 0x53418)):
        failures = []

        def prepare(cpu, start, const, sp):
            target = {"entry": start, "stack": (sp & ~15) - 0x60,
                      "commpage": 0xfffffc100, "linkedit": slide + 0x90004,
                      "data-const": const[0] + 0x10}[name]
            page = target & ~0xfff
            if error == UC_ERR_WRITE_PROT:
                cpu.mem_protect(page, 4096, UC_PROT_READ)
            else:
                cpu.mem_unmap(page, 4096)

            def invalid(mu, access, addr, length, value, data):
                failures.append((access, mu.reg_read(UC_ARM64_REG_PC) - slide, addr - target))
                return False

            cpu.hook_add(UC_HOOK_MEM_INVALID, invalid)

        try:
            check(images, slide, b"/sbin/launchd", before_start=prepare)
        except UcError as exc:
            require(exc.errno == error, f"{name} unexpected stop {exc}")
        require(failures == [(kind, offset, 0)], f"{name} unexpected memory access {failures}")
        print(f"Simulated {name} fault, dyld slide {slide:#x}, PC +{offset:#x}")


def check_error_paths(images, slide):
    """Test if two distinct fixup errors produce the same pre-TLS abort.

    Change only disposable Unicorn pages. No image writes or syscall
    dispatch. Use the observed XNU behavior for the null task name.
    """
    for name, offset, data, caller in (
            ("chain format", 0x9003e, bytes(2), 0x6d2f4),
            ("bind ordinal", 0x80010, struct.pack("<Q", 1 << 63), 0x5bdc4)):
        check_error_case(images, slide, name, offset, data, [0x62cf8, caller])


def check_error_case(images, slide, name, offset, data, expected, task=0, size=0):
    """Apply a temporary overlay and verify trap arguments, callers and the fault."""
    from unicorn import UC_HOOK_MEM_INVALID, UC_MEM_READ_UNMAPPED, UcError, UC_ERR_READ_UNMAPPED
    from unicorn.arm64_const import UC_ARM64_REG_FP, UC_ARM64_REG_LR

    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    map_image(cpu, images["/sbin/a8launchd"], 0)
    entry, _ = map_image(cpu, images["/usr/lib/dyld"], slide)
    top = 0x166000000
    sp = top - 512
    cpu.mem_map(top - 0x100000, 0x100000, 3)
    cpu.mem_map(0xfffffc000, 16384, UC_PROT_READ)
    cpu.mem_write(sp, struct.pack("<9Q", 0x100000000, 1, sp + 100, 0, 0, 0, 0, 0, 0))
    cpu.mem_write(sp + 100, b"/sbin/launchd\0")
    cpu.reg_write(UC_ARM64_REG_SP, sp)
    cpu.mem_write(slide + offset, data)
    calls, frames, faults = [], [], []

    def trap(mu, num, _):
        regs = (UC_ARM64_REG_X16, UC_ARM64_REG_X0, UC_ARM64_REG_X2, UC_ARM64_REG_TPIDRRO_EL0)
        require(num == 2 and [mu.reg_read(r) for r in regs] == [(1 << 64) - 10, task, size, 0],
                "expected pre-TLS allocation with predicted arguments")
        calls.append(mu.reg_read(UC_ARM64_REG_PC) - slide)
        fp = mu.reg_read(UC_ARM64_REG_FP)
        for _ in range(9):
            require(mu.reg_read(UC_ARM64_REG_SP) <= fp <= top - 16 and fp % 16 == 0,
                    "unexpected frame pointer")
            fp, ret = struct.unpack("<QQ", mu.mem_read(fp, 16))
            frames.append(ret - slide)
        mu.reg_write(UC_ARM64_REG_X0, 0x10000003)  # MACH_SEND_INVALID_DEST

    def invalid(mu, access, addr, length, value, data):
        faults.append((access, addr, mu.reg_read(UC_ARM64_REG_PC) - slide,
                       mu.reg_read(UC_ARM64_REG_LR) - slide))
        return False

    cpu.hook_add(UC_HOOK_INTR, trap)
    cpu.hook_add(UC_HOOK_MEM_INVALID, invalid)
    try:
        cpu.emu_start(entry, 0, count=400000)
    except UcError as exc:
        require(exc.errno == UC_ERR_READ_UNMAPPED, f"unexpected {name} stop {exc}")
    require(calls == [0x11990] and frames[:len(expected)] == expected, "unexpected call sequence")
    require(faults == [(UC_MEM_READ_UNMAPPED, 0x10, 0x67cf0, 0x7f58)], "unexpected abort")
    print(f"Simulated {name} error, dyld PC +0x67cf0 LR +0x7f58 FAR 0x10, "
          f"return offsets {' '.join(format(i, 'x') for i in frames)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ios_bin", type=Path, help="directory containing launchd and dyld")
    parser.add_argument("--faults", action="store_true", help="exercise synthetic EL0 faults before mprotect")
    parser.add_argument("--kernel", type=Path, help="extended trace with linked A8 dispatch checks")
    parser.add_argument("--missing-sandbox", action="store_true",
                        help="also trace the linked ENOPOLICY response up to the AMFI call")
    parser.add_argument("--adt", type=Path, help="v28 A8 tree with target-type and chosen inputs")
    parser.add_argument("--ignition", action="store_true",
                        help="trace missing-policy responses through the MockFS failure report")
    parser.add_argument("--catalog", type=Path, help="local 20H392 HFSX with the runtime caches")
    args = parser.parse_args()
    cache = None
    identities = []
    if args.catalog and not args.ignition:
        parser.error("--catalog requires --ignition")
    if args.ignition:
        args.missing_sandbox = True
        if not args.adt or not args.adt.is_file():
            parser.error("--ignition requires --adt with the A8 device tree")
        from mkpayload_jackpotlte import reference_tools_path
        import sys
        sys.path.insert(0, str(reference_tools_path(None)))
        import adt
        tree, _ = adt.parse(args.adt.read_bytes())
        chosen, = (child for child in tree.children if child.name == "chosen")
        require(tree.prop("target-type") == b"D22\0" and
                all(key != "osenvironment" for key, _, _ in chosen.props), "unexpected A8 platform inputs")
    if args.missing_sandbox and not args.kernel:
        parser.error("--missing-sandbox and --ignition require --kernel")
    command, stats = CATALOG_ARGS, False
    if args.kernel:
        data = args.kernel.read_bytes()
        missing = check_kernel(data, args.ignition)
        if args.ignition and pair_capable(data):
            command = PAIR_ARGS
            stats = b"v61 PID 1 statfs64 OK\0" in data
            print("Using the paired boot arguments for kern.bootargs")
    if args.catalog:
        if not stats or b"v62 main cache header 16K read\0" not in data:
            parser.error("--catalog requires the v62 cache reader")
        from check_jackpotlte_cache_reads import Catalog, cache_members
        with args.catalog.open("rb") as image:
            reader = Catalog(data, image)
            main, members, forks = cache_members(reader)
            cache = CacheTrace(reader, main, members, forks) if b"v68 startup disk ready\0" in data else main
            if isinstance(cache, CacheTrace):
                # Empty mount list fixture with nblkdev=24 and FT_MOCKFS.
                identities = [IdentityTrace(reader, main, members, forks, dev)
                              for dev in (0, 0x83000001)]
    images = {}
    for path, (size, sha) in IOS16_FILES.items():
        source = args.ios_bin / ("dyld" if path == "/usr/lib/dyld" else "launchd")
        require(source.is_file() and source.stat().st_size == size, f"bad size for {path}")
        data = source.read_bytes()
        require(hashlib.sha256(data).hexdigest() == sha, f"wrong 20H392 binary for {path}")
        images[path] = data
    for slide in (0x140000000, 0x151238000):
        for fixture in identities:
            check(images, slide, b"/sbin/launchd", 12, "normal", 14, missing,
                  False, command, 25, stats=True, cache=fixture)
        if args.faults:
            check_early_faults(images, slide)
            check_error_paths(images, slide)
        for executable in (b"/sbin/a8launchd", b"/sbin/launchd"):
            check(images, slide, executable)
            if args.kernel:
                for shift in (12, 14):
                    for error in (12, 22):
                        for case in ("normal", "no-path", "unsupported"):
                            check(images, slide, executable, error, case, shift)
                            if args.missing_sandbox:
                                check(images, slide, executable, error, case, shift, missing)
                            if args.ignition:
                                for occupied in (False, True):
                                    for root_error in (25, 45):
                                        check(images, slide, executable, error, case, shift, missing,
                                              occupied, command, root_error)
                                    if stats and executable == b"/sbin/launchd" and case != "unsupported":
                                        check(images, slide, executable, error, case, shift, missing,
                                              occupied, command, 25, stats=True)
                                        if cache:
                                            check(images, slide, executable, error, case, shift, missing,
                                                  occupied, command, 25, stats=True, cache=cache)


if __name__ == "__main__":
    main()
