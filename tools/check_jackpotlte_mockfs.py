#!/usr/bin/env python3
"""Exercise the linked MockFS mount, lookup and paging calls in Unicorn.

Use the A8 DEVELOPMENT arm64 vnode layout. Simulate the buffer cache,
device registration, allocator, lock setup, vnode wrapping and cluster I/O.
"""
import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
    UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X6, UC_ARM64_REG_SP,
    UC_ARM64_REG_LR, UC_ARM64_REG_PC,
)

from a530n_boot import parse_boot
from check_jackpotlte_console import ARGS, PATH, SLIDE, TOP, machine, read_symbols
from check_jackpotlte_diag import check as run_pid1
from check_jackpotlte_package import verify_control
from check_jackpotlte_target import CONTROL, PAIR, check_control, control_args
from mkpayload_jackpotlte import parse_macho, reference_tools_path


def check_memdev(cpu, symbols, disk, requests):
    """Execute XNU's memory disk reader on the block numbers returned by MockFS."""
    base, sink = 0x50000000, 0x60000000
    stop = ARGS + 2048
    cpu.mem_map(base, len(disk))
    cpu.mem_write(base, disk)
    cpu.mem_map(sink, 65536)
    blank = b"\xa5" * 65536

    def buffer(mu, address, size, name):
        nonlocal count, resid, error, done
        assert mu.reg_read(UC_ARM64_REG_X0) == ARGS and not done
        value = mu.reg_read(UC_ARM64_REG_X1)
        result = 0
        if name == "_buf_device":
            result = 0  # minor zero
        elif name == "_buf_blkno":
            result = number
        elif name == "_buf_count":
            result = count
        elif name == "_buf_flags":
            result = 1  # B_READ
        elif name == "_buf_map":
            mu.mem_write(value, struct.pack("<Q", sink))
        elif name == "_buf_setcount":
            count = value
        elif name == "_buf_setresid":
            resid = value
        elif name == "_buf_seterror":
            error = value
        elif name == "_buf_biodone":
            done = True
        else:
            assert name == "_buf_unmap"
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_buf_device", "_buf_blkno", "_buf_count", "_buf_flags", "_buf_map",
                 "_buf_setcount", "_buf_setresid", "_buf_seterror", "_buf_biodone", "_buf_unmap"):
        cpu.hook_add(UC_HOOK_CODE, buffer, name, begin=symbols[name], end=symbols[name])

    for block, pages in requests.items():
        # mdBase and mdSize count 4 KiB pages. IOFindBSDRoot registers virtual md0.
        cpu.mem_write(symbols["_mdev"], struct.pack("<QIII", base >> 12, len(disk) >> 12, 1, block))
        eof = len(disk) // block
        cases = [(n, 4096, disk[pos:pos + 4096], 0) for pos, n in pages]
        # VM pages and cluster runs over the same sector map. Include
        # partial final runs and verify untouched bytes beyond the result.
        for width in (16384, 65536):
            cases.extend((n, width, disk[pos:pos + width], 0)
                         for pos, n in pages if pos % width == 0)
        cases.extend(((eof - 1, 8192, disk[-block:], 0), (eof, 4096, b"", 0),
                      (eof + 1, 4096, b"", 22)))
        for number, count, expected, expected_error in cases:
            resid, error, done = None, 0, False
            cpu.mem_write(sink, blank)
            cpu.reg_write(UC_ARM64_REG_X0, ARGS)
            cpu.reg_write(UC_ARM64_REG_SP, TOP)
            cpu.reg_write(UC_ARM64_REG_LR, stop)
            cpu.emu_start(symbols["_mdevstrategy"], stop, count=50000)
            assert cpu.reg_read(UC_ARM64_REG_PC) == stop and done
            assert (error, resid) == (expected_error, 0 if expected else count)
            assert cpu.mem_read(sink, len(blank)) == expected + blank[len(expected):]
    assert cpu.mem_read(base, len(disk)) == disk
    print("Linked md0 reader matched 4/16/64 KiB requests, clipped reads, EOF and EINVAL")


def exercise(kernel, diag, boot=None, reference_tools=None):
    check_control(diag)
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    symbols = {name: addr - SLIDE for name, addr in read_symbols(kernel)[1].items()}
    stop, dev, buf = ARGS + 2048, ARGS + 64, ARGS + 384
    parent, component, output = ARGS + 768, ARGS + 1024, ARGS + 1152
    directory, devdir, program = ARGS + 1280, ARGS + 1360, ARGS + 1440
    mount_data, spec, file_vp = ARGS + 1520, ARGS + 1584, ARGS + 1664
    mapped = (len(diag) + 4095) & ~4095
    allocations = iter((mount_data, directory, devdir, program))
    calls = []

    def word(addr):
        return struct.unpack("<Q", cpu.mem_read(addr, 8))[0]

    # This A8 build has a 24-byte sysent with sy_narg at byte 20.
    calls_used = ((3, "_read", 3), (4, "_write", 3), (5, "_open", 3),
                  (6, "_sys_close", 1), (20, "_getpid", 0),
                  (33, "_access", 2), (93, "_select", 5))
    if b"/dev/a8hx/usr/lib/dyld\0" in diag:
        calls_used += ((73, "_munmap", 2), (197, "_mmap", 6))
    if b"A8HX 08\n" in diag:
        calls_used += ((153, "_pread", 4),)
    if b"A8V 377\n" in diag:
        calls_used += ((294, "_shared_region_check_np", 1),)
    if b"A8D 378\n" in diag:
        calls_used += ((74, "_mprotect", 3), (92, "_sys_fcntl", 3), (372, "_thread_selfid", 0))
    for number, name, nargs in calls_used:
        entry = symbols["_sysent"] + 24 * number
        assert word(entry) == symbols[name] + SLIDE, (number, name)
        assert struct.unpack("<H", cpu.mem_read(entry + 20, 2))[0] == nargs
    print(f"Linked syscall numbers and argument counts match all {len(calls_used)} PID 1 calls")

    def hook(mu, address, size, name):
        a, b, c, d, e = (mu.reg_read(reg) for reg in (UC_ARM64_REG_X0, UC_ARM64_REG_X1,
                         UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4))
        if name == "_PE_parse_boot_argn":
            assert mu.mem_read(a, 7) == b"a8pair\0" and c == 4
            mu.reg_write(UC_ARM64_REG_X0, 0)
            mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))
            return
        calls.append(name)
        result = 0
        if name == "_buf_meta_bread":
            assert (a, b, c, d) == (dev, 0, 512, 0)
            mu.mem_write(e, struct.pack("<Q", buf))
            result = io_error
        elif name == "_buf_dataptr":
            assert a == buf
            result = PATH
        elif name in ("_buf_markinvalid", "_buf_brelse"):
            assert a == buf
        elif name == "_kalloc_type_impl_internal":
            result = next(allocations)
            size, = struct.unpack("<I", mu.mem_read(a + 44, 4))
            assert size in (48, 56, 64, 72)
            mu.mem_write(result, bytes(size))
        elif name == "_VNOP_IOCTL":
            assert (a, b, d, e) == (dev, 0x4018645a, 0, 0)  # DKIOCGETMEMDEVINFO
            # IOFindBSDRoot registers a virtual RAM disk, size in 4 KiB pages.
            mu.mem_write(c, struct.pack("<III4xQ", 1, 0, 0x1234, mapped >> 12))
        elif name == "_vfs_context_proc":
            result = ARGS + 0xb00
        elif name in ("_lck_mtx_lock", "_lck_mtx_unlock"):
            assert a
        elif name == "_lck_mtx_init":
            assert a == mount_data
        elif name == "_mockfs_fsnode_vnode":
            assert a in (directory, devdir, program) and b == output
            mu.mem_write(b, struct.pack("<Q", a))
        elif name == "_cluster_read":
            assert (a, b, c, d) == (file_vp, buf, mapped, 0)
            result = cluster_error
        elif name == "_cluster_pagein":
            assert (a, b, c, d, e) == (file_vp, buf, 0, offset, 4096)
            assert (mu.reg_read(UC_ARM64_REG_X5), mu.reg_read(UC_ARM64_REG_X6)) == (mapped, 0)
            result = cluster_error
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_PE_parse_boot_argn", "_buf_meta_bread", "_buf_dataptr", "_buf_markinvalid", "_buf_brelse",
                 "_kalloc_type_impl_internal", "_VNOP_IOCTL", "_lck_mtx_init",
                 "_mockfs_fsnode_vnode", "_cluster_read", "_cluster_pagein",
                 "_vfs_context_proc", "_lck_mtx_lock", "_lck_mtx_unlock"):
        cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])

    def run(symbol):
        calls.clear()
        cpu.reg_write(UC_ARM64_REG_X0, ARGS)
        cpu.reg_write(UC_ARM64_REG_X1, dev)
        cpu.reg_write(UC_ARM64_REG_X2, 0)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.emu_start(symbols[symbol], stop, count=1500)
        return cpu.reg_read(UC_ARM64_REG_PC), cpu.reg_read(UC_ARM64_REG_X0)

    # mount.mnt_devvp -> vnode.v_specinfo -> specinfo.si_devsize in bytes
    cpu.mem_write(ARGS + 0x980, struct.pack("<Q", dev))
    cpu.mem_write(dev + 0x78, struct.pack("<Q", spec))
    cpu.mem_write(spec + 0x30, struct.pack("<Q", mapped))
    for data, io_error, expected in ((bytes(512), 0, 22), (b"ANDROID!" + bytes(504), 0, 22),
                                     (diag[:512], 5, 5), (diag[:512], 0, 0)):
        cpu.mem_write(PATH, data)
        pc, result = run("_mockfs_mountroot")
        sequence = ["_buf_meta_bread"] + ([] if io_error else ["_buf_dataptr"])
        sequence.extend(["_buf_markinvalid", "_buf_brelse"])
        assert (pc, result) == (stop, expected)
        if not expected:
            sequence.extend(["_kalloc_type_impl_internal"] * 4 + ["_VNOP_IOCTL", "_lck_mtx_init"])
        assert calls == sequence, calls
    assert word(ARGS + 0x8f8) == mount_data and word(mount_data + 16) == directory
    assert word(mount_data + 24) == 0  # no direct physical mapping
    assert word(mount_data + 40) == mapped >> 12
    assert word(directory + 40) == devdir and word(directory + 48) == program
    assert word(program) == mapped and word(program + 16) == ARGS
    assert word(program + 32) == directory and word(devdir + 32) == directory
    print(f"MockFS mounted a simulated {mapped}-byte md0 and rejected blank, BOOT and I/O error")

    # The same fsnodes built by the linked mount are used for lookup and file I/O.
    cpu.mem_write(ARGS, struct.pack("<4Q", 0, parent, output, component))
    cpu.mem_write(parent + 0xe0, struct.pack("<Q", directory))  # v_data

    def lookup(name, operation=0):
        cpu.mem_write(component, struct.pack("<I", operation))
        cpu.mem_write(component + 40, struct.pack("<QI", PATH, len(name)))
        cpu.mem_write(output, bytes(8))
        cpu.mem_write(PATH, name + b"/rest\0")
        pc, result = run("_mockfs_lookup")
        assert pc == stop and result in (0, 2), (name, pc, result)
        target = word(output)
        assert bool(target) == (result == 0)
        assert cpu.mem_read(PATH, len(name) + 6) == name + b"/rest\0"
        assert calls == (["_mockfs_fsnode_vnode"] if target else [])
        return result, target

    for name, target in ((b"sbin", directory), (b"dev", devdir), (b"launchd", program),
                         (b"Launchd", 0), (b"launchd.extra", 0), (b"launch", 0), (b"bin", 0)):
        assert lookup(name) == (0 if target else 2, target), name
    # v49 traversed the MockFS root with CREATE. v50 first resolves /dev
    # with LOOKUP, then performs a relative CREATE within devfs.
    assert lookup(b"dev", 1) == (2, 0)
    assert lookup(b"dev") == (0, devdir)
    print("Linked MockFS passed seven component checks and dev CREATE=ENOENT, LOOKUP=OK")

    # A successful lookup does not imply the file can be opened by PID 1.
    table = symbols["_mockfs_vnodeop_entries"]
    operations = {}
    for index in range(128):
        key, function = struct.unpack("<QQ", cpu.mem_read(table + 16 * index, 16))
        if not key:
            break
        operations[key - SLIDE] = function - SLIDE
    for op in ("open", "close"):
        impl = f"_a8_pair_{op}" if PAIR in kernel else f"_err_{op}"
        assert operations[symbols[f"_vnop_{op}_desc"]] == symbols[impl]
        assert run(impl) == (stop, 45)  # legacy diagnostic still returns ENOTSUP
    for op in ("lookup", "getattr", "read", "blockmap", "pagein"):
        assert operations[symbols[f"_vnop_{op}_desc"]] == symbols[f"_mockfs_{op}"]
    print("MockFS open and close return ENOTSUP as expected")

    if boot is not None:
        def exists(path):
            # Model the pathname walk while executing the actual linked lookup
            # for both components. MockFS aliases sbin to its root.
            slash, folder, name = path.split(b"/")
            assert not slash and lookup(folder) == (0, directory)
            return lookup(name)[0]

        run_pid1(diag, boot[:4096], "linked lookup", b"BOOT 4K PASS", access=exists)

    # Model the crossing at /dev only. Run the linked devfs_lookup and
    # dev_findname on a blank DEV_DIR, including a non-final CREATE control.
    empty = ARGS + 0xb80
    cpu.mem_write(empty, bytes(128))
    cpu.mem_write(parent + 0xe0, struct.pack("<Q", empty))
    cpu.mem_write(PATH, b"a8hx/rest\0")
    cpu.mem_write(component + 40, struct.pack("<QI", PATH, 4))
    last = 0x8000  # ISLASTCN
    for op, flags, status in ((0, last, 2), (1, 8, 2), (1, 0x480008 | last, -2)):
        cpu.mem_write(component, struct.pack("<IIQ", op, flags, ARGS + 0xa80))
        cpu.mem_write(output, struct.pack("<Q", devdir))
        pc, result = run("_devfs_lookup")
        assert pc == stop and (result & 0xffffffff) == (status & 0xffffffff) and not word(output)
        assert calls == ["_vfs_context_proc", "_lck_mtx_lock", "_lck_mtx_unlock"]
        assert cpu.mem_read(PATH, 10) == b"a8hx/rest\0"
    print("Linked devfs returned EJUSTRETURN only for the final CREATE on an empty directory")

    cpu.mem_write(file_vp + 0x70, struct.pack("<H", 1))  # VREG
    cpu.mem_write(file_vp + 0xd8, struct.pack("<QQ", ARGS, program))
    attrs = ARGS + 0xc00
    cpu.mem_write(ARGS, struct.pack("<4Q", 0, file_vp, attrs, 0))
    assert run("_mockfs_getattr") == (stop, 0) and not calls
    assert word(attrs) == 0x2023e and word(attrs + 24) == 1  # supported fields, link count
    assert struct.unpack("<4Q", cpu.mem_read(attrs + 32, 32)) == (mapped,) * 4
    assert struct.unpack("<H", cpu.mem_read(attrs + 76, 2)) == (0o700,)
    assert word(attrs + 176) == 2  # va_fileid = MOCKFS_FILE
    requests = {512: [], 4096: []}
    for block, pages in requests.items():
        cpu.mem_write(ARGS + 0x91c, struct.pack("<I", block))
        for offset in range(0, mapped, 4096):
            cpu.mem_write(ARGS, struct.pack("<6Q", 0, file_vp, offset, 4096, output, output + 8))
            assert run("_mockfs_blockmap") == (stop, 0) and not calls
            assert (word(output), word(output + 8)) == (offset // block, mapped - offset)
            pages.append((offset, word(output)))
    for cluster_error in (0, 5):
        cpu.mem_write(ARGS, struct.pack("<4Q", 0, file_vp, buf, 0))
        assert run("_mockfs_read") == (stop, cluster_error) and calls == ["_cluster_read"]
        for offset in range(0, mapped, 4096):
            cpu.mem_write(ARGS, struct.pack("<7Q", 0, file_vp, buf, 0, offset, 4096, 0))
            assert run("_mockfs_pagein") == (stop, cluster_error) and calls == ["_cluster_pagein"]
    print("All md0 pages mapped at 512 and 4096 bytes per block, cluster success and EIO propagated")
    if boot is not None:
        payload = parse_boot(boot)["ramdisk"]
        assert verify_control(payload, diag, reference_tools_path(reference_tools), control_args(kernel)) == mapped
        # The loader copies the segment's file bytes and zeroes the virtual tail.
        check_memdev(cpu, symbols, diag.ljust(mapped, b"\0"), requests)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("diagnostic", type=Path)
    parser.add_argument("--boot", type=Path, help="also verify the md0 payload, reads and PID 1 lookup")
    parser.add_argument("--reference-tools", type=Path, help="directory containing the ADT parser")
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    kernel = args.kernel.read_bytes()
    if CONTROL not in kernel:
        parser.error("expected the iPhoneOS md0 kernel")
    exercise(kernel, args.diagnostic.read_bytes(), args.boot.read_bytes() if args.boot else None,
             args.reference_tools)
