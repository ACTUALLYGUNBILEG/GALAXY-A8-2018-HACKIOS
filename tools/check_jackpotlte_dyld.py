#!/usr/bin/env python3
"""Trace pinned local 20H392 dyld under Unicorn with a synthetic exec stack.

By default stop at mprotect. With --kernel verify linked dispatch entries
and model calls through the first Sandbox request. With --missing-sandbox
feed back only the linked missing-policy error, then stop at the AMFI request.
With --ignition, test the missing response for both, then trace device opens
and the root status request made by libignition. Stop at the failure report.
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
       242: ("_fsctl", 4), 95: ("_fsync", 1)}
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
    lookup(b"security.mac.max_slots", 0, 3)
    lookup(b"hw.target", 0, 2)
    lookup(b"hw.osenvironment", 0, 2)
    lookup(b"security.mac.img4.ignition_blob", 2, 2)
    lookup(b"security.mac.img4.ignition_failure_blob", 2, 2)
    print(f"Linked name2oid with {len(seen)} early registrations found all controls and returned "
          "ENOENT after security.mac for the IMG4 lookup. Runtime registrations are outside this test.")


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
    missing = check_missing_policy(cpu, symbols, b"Sandbox", 2)
    require(missing == check_missing_policy(cpu, symbols, b"AMFI", 90), "different missing-policy errors")
    print("Policy registration requires a runtime inventory, independent of kernel strings.")
    return missing


class Ignition:
    """Synthetic file descriptors, console sink and read-only boot argument lookup."""
    def __init__(self, top, occupied):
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
        self.calls += [(242, None), (-10, None), (5, 4), (95, 4), (202, 7)]

    def step(self, mu, index, nr, a, b, c, d, e):
        """Negative results are Darwin errno values. None stops the guest."""

        from check_jackpotlte_target import CATALOG_ARGS

        expected, slot = self.calls[index]
        require(nr == expected, "unexpected libignition call")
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
            require(a == 3 and 0 < c <= 32, "unexpected console write")
            self.output.extend(mu.mem_read(b, c))
            return c

        if nr == 242:
            require(mu.mem_read(a, 2) == b"/\0" and b == 0x40084a6a and not d and
                    self.top - 0x100000 <= c <= self.top - 8, "unexpected root device query")
            return -45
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
                require(b"failed to query root device status: 45" in mu.mem_read(self.page, 0x4000),
                        "missing root device status failure")
                mu.emu_stop()
                return None
            data = {0: self.oid, 3: self.env_oid, 5: self.target_oid}[slot]
        else:
            oid = {1: self.oid, 4: self.env_oid, 6: self.target_oid}[slot]
            require(mu.mem_read(a, 8) == oid and not e and not newlen, "unexpected sysctl read")
            if slot == 4:
                return -22
            # v28 ADT target-type, with no chosen/osenvironment value.
            data = CATALOG_ARGS.encode() + b"\0" if slot == 1 else b"D22\0"
        require(len(data) <= capacity, "sysctl result too large")
        mu.mem_write(c, data)
        mu.mem_write(d, struct.pack("<Q", len(data)))
        return 0


def check(images, slide, executable, region_errno=None, path_case="normal", shift=12, missing=None,
          occupied=None):
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    map_image(cpu, images["/sbin/a8launchd"], 0)
    start, const = map_image(cpu, images["/usr/lib/dyld"], slide)
    require(start is not None, "missing dyld entry")
    top = 0x166000000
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
    stack = [0x100000000, 1, string(executable), 0, 0,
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
        ignition = Ignition(top, occupied)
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
    cpu.emu_start(start, 0, count=1000000)
    require(tuple(traps) == expected, f"incomplete trace {traps}")
    pc = cpu.reg_read(UC_ARM64_REG_PC) - slide - 4
    if occupied is not None:
        require(pc == 0x656a4, "unexpected ignition stop")
        print(f"{executable.decode()} {slide:#x} shift {shift} errno {region_errno} {path_case} "
              f"stdio occupied={occupied}, libignition root status ENOTSUP, failure report at +{pc:#x}")
        return
    require(pc == (0x6798 if region_errno is None else 0x1011c), "unexpected trap position")
    msg = ("mprotect(__DATA_CONST, read)" if region_errno is None else
           f"kernel shift {shift}, region errno {region_errno}, VFS {path_case}, stopped at __mac_syscall(Sandbox, 2)")
    if missing is not None:
        msg = msg.replace("stopped at __mac_syscall(Sandbox, 2)",
                          "Sandbox returned ENOPOLICY, stopped at __mac_syscall(AMFI, 90)")
    print(f"{executable.decode()} dyld slide {slide:#x}, entry +{start-slide:#x}, {msg} at +{pc:#x}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ios_bin", type=Path, help="directory containing launchd and dyld")
    parser.add_argument("--kernel", type=Path, help="extended trace with linked A8 dispatch checks")
    parser.add_argument("--missing-sandbox", action="store_true",
                        help="also trace the linked ENOPOLICY response up to the AMFI call")
    parser.add_argument("--adt", type=Path, help="v28 A8 tree with target-type and chosen inputs")
    parser.add_argument("--ignition", action="store_true",
                        help="trace missing-policy responses through the MockFS failure report")
    args = parser.parse_args()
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
    if args.kernel:
        missing = check_kernel(args.kernel.read_bytes(), args.ignition)
    images = {}
    for path, (size, sha) in IOS16_FILES.items():
        source = args.ios_bin / ("dyld" if path == "/usr/lib/dyld" else "launchd")
        require(source.is_file() and source.stat().st_size == size, f"bad size for {path}")
        data = source.read_bytes()
        require(hashlib.sha256(data).hexdigest() == sha, f"wrong 20H392 binary for {path}")
        images[path] = data
    for slide in (0x140000000, 0x151238000):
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
                                    check(images, slide, executable, error, case, shift, missing, occupied)


if __name__ == "__main__":
    main()
