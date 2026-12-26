#!/usr/bin/env python3
"""Exercise the built diagnostic PID 1 in Unicorn with simulated Darwin syscalls.

Pass the static Mach-O from the diagnostic root and the actual packed BOOT.
This checks PID 1 control flow and buffer validation, not XNU or the eMMC host.
"""
import argparse
import hashlib
import struct
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_INTR, UC_MODE_ARM
from unicorn.arm64_const import (
    UC_ARM64_REG_NZCV, UC_ARM64_REG_SP, UC_ARM64_REG_X0, UC_ARM64_REG_X1,
    UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X16,
)

from inspect_jackpotlte_hfsx import IOS16_FILES


BASE = 0x100000000
STACK = 0x200000000
TICK = b"A530N PID 1: heartbeat\n"


def check(image, page, case, expected, *, access=None, files=None, fault=None):
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(BASE, 0x8000)
    cpu.mem_write(BASE, image)
    cpu.mem_map(STACK, 0x10000)
    top = STACK + 0x10000
    cpu.reg_write(UC_ARM64_REG_SP, top)
    calls, writes, paths, closed = [], [], [], []
    lookup = b"/sbin/Launchd\0" in image
    mock = b"A8 MD0 CASE PASS\n" in image
    fixture = b"A8 VFS TEXT 4K PASS\n" in image
    child = b"/sbin/a8launchd\0" in image
    target = b"/sbin/launchd" if fixture else b"/dev/emmcroot0"

    hx = b"/dev/a8hx/usr/lib/dyld\0" in image
    mapping = 0x300000000
    opened, mapped, pos = None, False, 0
    ios_paths = [b"/dev/a8hx/sbin/launchd", b"/dev/a8hx/usr/lib/dyld"]
    ios_calls, ios_closed = [], []
    unmaps = boot_reads = 0

    def syscall(mu, interrupt, _):
        nonlocal opened, mapped, pos, unmaps, boot_reads
        assert interrupt == 2, interrupt
        nr = mu.reg_read(UC_ARM64_REG_X16)
        fd, buf, count = map(mu.reg_read, (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2))
        calls.append(nr)
        result, failed, errno = 0, False, 5
        if nr == 5 and hx and bytes(mu.mem_read(fd, 10)) == b"/dev/a8hx/":
            path = bytes(mu.mem_read(fd, 32)).split(b"\0")[0]
            assert opened is None and not mapped and buf == count == 0
            assert path == ios_paths[len(ios_calls)]
            ios_calls.append(path)
            failed = not files or fault == ("E1" if len(ios_calls) == 1 else "E3")
            if not failed:
                opened, pos, result = files[len(ios_calls) - 1], 0, 7
        elif nr == 197:
            assert hx and opened is files[1] and not mapped and pos == 0
            assert (fd, buf, count) == (0, len(opened), 1)
            assert [mu.reg_read(reg) for reg in (UC_ARM64_REG_X3, UC_ARM64_REG_X4,
                                                  UC_ARM64_REG_X5)] == [2, 7, 0]
            failed = fault == "E4"
            if not failed:
                mapped, result = True, mapping
                mu.mem_map(mapping, 226 * 4096)
                mu.mem_write(mapping, opened)
                if fault == "mismatch":
                    mu.mem_write(mapping + 4096, bytes([opened[4096] ^ 1]))
                if fault == "tail":
                    mu.mem_write(mapping + 226 * 4096 - 1, b"\x01")
        elif nr == 73:
            assert mapped and (fd, buf) == (mapping, len(opened))
            mapped, failed = False, fault == "E7"
            unmaps += 1
            mu.mem_unmap(mapping, 226 * 4096)
        elif nr == 3 and fd == 7:
            assert opened and count == 4096 and mapped == (opened is files[1])
            assert buf == top - 4112
            block = opened[pos:pos + 4096]
            if fault == "E2" and not mapped and pos == 4096:
                block = block[:-1]
            if fault == "crc" and not mapped and not pos:
                block = bytes([block[0] ^ 1]) + block[1:]
            if fault == "eof" and mapped and pos == len(opened):
                block = b"x"
            failed = fault == "E5" and mapped
            if block and not failed:
                mu.mem_write(buf, block)
            result = len(block)
            pos += result
        elif nr == 6 and fd == 7:
            assert opened and not mapped
            ios_closed.append(ios_calls[-1])
            failed = fault == "E8" and opened is files[1]
            opened = None
        elif nr == 33:  # access(path, F_OK) never allocates a descriptor
            assert mock and buf == 0 and writes[-1] == TICK
            path = bytes(mu.mem_read(fd, 16)).split(b"\0")[0]
            paths.append(path)
            if access is not None:
                errno = access(path)
                failed = errno != 0
            elif path == b"/sbin/launchd":
                failed, errno = case == "exact", 2
            else:
                assert path == b"/sbin/Launchd"
                failed = case != "folded"
                errno = {"denied": 13, "io": 5}.get(case, 2)
        elif nr == 5:
            path = bytes(mu.mem_read(fd, 16)).split(b"\0")[0]
            paths.append(path)
            if len(calls) == 1:
                assert path == b"/dev/console" and buf == 2
                result = 3
            elif lookup and writes[-1] == TICK and path in (b"/sbin/launchd", b"/sbin/Launchd"):
                assert not mock, "MockFS open returns ENOTSUP, use access(F_OK)"
                assert buf == count == 0
                if path == b"/sbin/launchd":
                    result, failed = 5, case == "exact"
                else:
                    result, failed = 6, case != "folded"
                    errno = 13 if case == "denied" else 2
            else:
                assert path == target and buf == count == 0
                prefix = b"A8 MD0 " if mock else b"A8 HFSX "
                assert writes[-1].startswith(prefix) if lookup else writes[-1] == TICK
                result, failed = 4, case == "missing"
        elif nr == 2:
            assert child and calls.count(2) == 1
            assert writes[-2:] == [b"A8 HFSX CASE PASS\n", b"A8 VFS TEXT 4K PASS\n"]
            mu.reg_write(UC_ARM64_REG_X1, int(case == "exec"))
            result, failed = 42, case == "fork"
        elif nr == 59:
            assert case == "exec" and calls[-2] == 2
            assert mu.mem_read(fd, 16) == b"/sbin/a8launchd\0"
            assert buf == top - 32 and count == buf + 16
            assert mu.mem_read(buf, 24) == struct.pack("<QQQ", fd, 0, 0)
            failed, errno = True, 8
        elif nr == 1:
            assert calls[-2] == 59 and fd == 127
            mu.emu_stop()
        elif nr == 7:
            assert fd == 42 and buf == top - 16 and count == 1
            assert mu.reg_read(UC_ARM64_REG_X3) == 0 and writes[-1] == TICK
            if case == "interrupt" and calls.count(7) == 1:
                failed, errno = True, 4
            else:
                failed = case == "wait"
                result = 0 if case == "running" else 42
                mu.mem_write(buf, struct.pack("<I", 6 if case == "signal" else 127 << 8))
        elif nr == 20:
            result = 1
        elif nr == 93:
            assert mu.reg_read(UC_ARM64_REG_SP) == top
            assert mu.mem_read(mu.reg_read(UC_ARM64_REG_X4), 16) == struct.pack("<QQ", 5, 0)
        elif nr == 4:
            assert fd == 3 and 0 < count < 128
            writes.append(bytes(mu.mem_read(buf, count)))
            result = count
            if writes.count(TICK) == (4 if case in ("interrupt", "running") else 3):
                mu.emu_stop()
        elif nr == 3:
            boot_reads += 1
            assert fd == 4 and count == 4096 and buf == top - count
            result, failed = (512 if case == "short" else 4096), case == "error"
            if not failed:
                mu.mem_write(buf, page[:result])
        elif nr == 6:
            closed.append(fd)
            failed = fd == 5 and case == "close"
        else:
            raise AssertionError(f"unexpected syscall {nr}")
        mu.reg_write(UC_ARM64_REG_X0, errno if failed else result)
        mu.reg_write(UC_ARM64_REG_NZCV, (1 << 29) if failed else 0)

    cpu.hook_add(UC_HOOK_INTR, syscall)
    cpu.emu_start(BASE + 0x400, BASE + 0x4000, count=25000000 if files else 20000)
    probes, fds, reports = [], [], []
    if lookup:
        probes = [b"/sbin/launchd"]
        if case not in ("exact", "close"):
            probes.append(b"/sbin/Launchd")
        if not mock and case != "exact":
            fds.append(5)
        if not mock and case == "folded":
            fds.append(6)
        label = {"exact": b"EXACT FAIL", "folded": b"CASE FOLDED",
                 "denied": b"LOOKUP ERROR", "close": b"LOOKUP ERROR"}.get(case, b"CASE PASS")
        if mock:
            assert calls.count(33) == len(probes)
            failed = case in ("exact", "folded", "denied", "io")
            reports.append(b"A8 MD0 CASE FAIL\n" if failed else b"A8 MD0 CASE PASS\n")
        else:
            reports.append(b"A8 HFSX " + label + b"\n")
    assert paths == [b"/dev/console", *probes, target]
    assert closed == fds + ([] if case == "missing" else [4])
    assert boot_reads == int(case != "missing"), (case, calls)
    prefix = b"A8 VFS " if fixture else b"A8 eMMC "
    sequence = [TICK, *reports, prefix + expected + b"\n"]
    if hx:
        why = fault if files else "E1"
        codes = []
        if why not in ("E1", "E2", "crc"):
            codes.append("01")
            if why != "E3":
                codes.append("02")
                if why != "E4":
                    codes.append("03")
        codes.append({"crc": "E6", "mismatch": "E6", "tail": "E6",
                      "eof": "E5"}.get(why, why or "04"))
        assert not opened and not mapped
        assert ios_calls == ios_paths[:1 + int("01" in codes)]
        assert ios_closed == (ios_calls[:-1] if why in ("E1", "E3") else ios_calls)
        assert unmaps == int("03" in codes)
        if files and not fault:
            assert calls.count(3) == 1 + 133 + 1 + 226 + 1
        sequence.extend(f"A8HX {code}\n".encode() for code in codes)
        if files:
            print("PID 1 read/mmap", fault or "complete", codes)
    fork = child and case in ("valid", "fork", "exec", "wait", "running", "signal", "interrupt")
    assert calls.count(2) == int(fork), (case, calls)
    if case == "exec":
        assert calls[-3:] == [2, 59, 1] and writes[3:] == sequence
        print("child execve path, argv, envp and error exit 127 OK")
        return
    assert 59 not in calls and 1 not in calls
    waits = 0
    if fork:
        sequence.append(b"A8 CHILD FORK FAIL\n" if case == "fork" else b"A8 CHILD FORK OK\n")
        if case != "fork":
            waits = 2 if case in ("interrupt", "running") else 1
            if case == "interrupt":
                sequence.append(TICK)
            if case == "running":
                sequence.append(TICK)
            else:
                status = {"wait": b"WAIT FAIL", "signal": b"SIGNAL"}.get(case, b"EXITED")
                sequence.extend([TICK, b"A8 CHILD " + status + b"\n"])
    assert calls.count(7) == waits, (case, calls)
    sequence.extend([TICK] if waits and case != "running" else [TICK, TICK])
    assert calls.count(93) == sequence.count(TICK)
    assert writes[3:] == sequence, (case, writes, sequence)
    print(f"{case}: {expected.decode()}, {waits} wait calls, heartbeat continues")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("init", type=Path)
    parser.add_argument("boot", type=Path)
    parser.add_argument("--root", type=Path, help="local 20H392 image for v51 syscall tests")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to enable assertions")
    image = args.init.read_bytes()
    fixture = b"A8 VFS TEXT 4K PASS\n" in image
    success = b"TEXT 4K PASS" if fixture else b"BOOT 4K PASS"
    with args.boot.open("rb") as f:
        if fixture:
            f.seek(16 << 20)
            root = f.read(8 << 20)
            assert len(root) == 8 << 20 and root.count(image) == 1
            offset = root.index(image)
            page = root[offset:offset + 4096]
        else:
            page = f.read(4096)
    assert len(page) == 4096 and image[:4] == b"\xcf\xfa\xed\xfe"
    if args.root:
        assert args.root.is_file() and args.root.stat().st_size == 16 << 30
        assert b"/dev/a8hx/usr/lib/dyld\0" in image
        with args.root.open("rb") as stream:
            files = []
            # Reference offsets apply only to this 20H392 fixture. The
            # older 8 MiB fixture uses the same launchd under a8launchd.
            for block, name in ((159446, "/sbin/a8launchd"), (127542, "/usr/lib/dyld")):
                n, digest = IOS16_FILES[name]
                stream.seek(block * 4096)
                files.append(stream.read(n))
                assert hashlib.sha256(files[-1]).hexdigest() == digest
        for fault in (None, "E1", "E2", "E3", "E4", "E5", "E7", "E8", "crc", "mismatch", "eof", "tail"):
            check(image, page, "valid", success, files=files, fault=fault)
    check(image, page, "valid", success)
    if b"/sbin/a8launchd\0" in image:
        for case in ("fork", "exec", "wait", "running", "signal", "interrupt"):
            check(image, page, case, success)
    if b"/sbin/Launchd\0" in image:
        for case in ("exact", "folded", "denied", "io" if b"A8 MD0 CASE PASS\n" in image else "close"):
            check(image, page, case, success)
    check(image, page, "missing", b"OPEN FAIL")
    for case in ("short", "error"):
        check(image, page, case, b"READ FAIL")
    checks = [("first byte", 0), ("middle", 2048), ("last byte", 4095)] if fixture else [
        ("magic", 0), ("page size", 36), ("board", 48), ("board padding", 63), ("shim", 2104)]
    for case, offset in checks:
        corrupt = bytearray(page)
        corrupt[offset] ^= 1
        check(image, bytes(corrupt), case, b"DATA MISMATCH")


if __name__ == "__main__":
    main()
