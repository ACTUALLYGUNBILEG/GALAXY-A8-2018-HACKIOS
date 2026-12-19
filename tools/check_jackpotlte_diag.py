#!/usr/bin/env python3
"""Exercise the built diagnostic PID 1 in Unicorn with simulated Darwin syscalls.

Pass the static Mach-O from the diagnostic root and the actual packed BOOT.
This checks PID 1 control flow and buffer validation, not XNU or the eMMC host.
"""
import argparse
import struct
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_INTR, UC_MODE_ARM
from unicorn.arm64_const import (
    UC_ARM64_REG_NZCV, UC_ARM64_REG_SP, UC_ARM64_REG_X0, UC_ARM64_REG_X1,
    UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X16,
)


BASE = 0x100000000
STACK = 0x200000000
TICK = b"A530N PID 1: heartbeat\n"


def check(image, page, case, expected, *, access=None):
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

    def syscall(mu, interrupt, _):
        assert interrupt == 2, interrupt
        nr = mu.reg_read(UC_ARM64_REG_X16)
        fd, buf, count = map(mu.reg_read, (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2))
        calls.append(nr)
        result, failed, errno = 0, False, 5
        if nr == 33:  # access(path, F_OK) never allocates a descriptor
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
    cpu.emu_start(BASE + 0x400, BASE + 0x4000, count=6000)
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
    assert calls.count(3) == int(case != "missing"), (case, calls)
    prefix = b"A8 VFS " if fixture else b"A8 eMMC "
    sequence = [TICK, *reports, prefix + expected + b"\n"]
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
