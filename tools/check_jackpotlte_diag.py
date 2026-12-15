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
    UC_ARM64_REG_X2, UC_ARM64_REG_X4, UC_ARM64_REG_X16,
)


BASE = 0x100000000
STACK = 0x200000000
TICK = b"A530N PID 1: heartbeat\n"


def check(image, page, case, expected):
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(BASE, 0x8000)
    cpu.mem_write(BASE, image)
    cpu.mem_map(STACK, 0x10000)
    top = STACK + 0x10000
    cpu.reg_write(UC_ARM64_REG_SP, top)
    calls, writes, paths, closed = [], [], [], []
    lookup = b"/sbin/Launchd\0" in image
    fixture = b"A8 VFS TEXT 4K PASS\n" in image
    target = b"/sbin/launchd" if fixture else b"/dev/emmcroot0"

    def syscall(mu, interrupt, _):
        assert interrupt == 2, interrupt
        nr = mu.reg_read(UC_ARM64_REG_X16)
        fd, buf, count = map(mu.reg_read, (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2))
        calls.append(nr)
        result, failed, errno = 0, False, 5
        if nr == 5:
            path = bytes(mu.mem_read(fd, 16)).split(b"\0")[0]
            paths.append(path)
            if len(calls) == 1:
                assert path == b"/dev/console" and buf == 2
                result = 3
            elif lookup and writes[-1] == TICK and path in (b"/sbin/launchd", b"/sbin/Launchd"):
                assert buf == count == 0
                if path == b"/sbin/launchd":
                    result, failed = 5, case == "exact"
                else:
                    result, failed = 6, case != "folded"
                    errno = 13 if case == "denied" else 2
            else:
                assert path == target and buf == count == 0
                assert writes[-1].startswith(b"A8 HFSX ") if lookup else writes[-1] == TICK
                result, failed = 4, case == "missing"
        elif nr == 20:
            result = 1
        elif nr == 93:
            assert mu.reg_read(UC_ARM64_REG_SP) == top
            assert mu.mem_read(mu.reg_read(UC_ARM64_REG_X4), 16) == struct.pack("<QQ", 5, 0)
        elif nr == 4:
            assert fd == 3 and 0 < count < 128
            writes.append(bytes(mu.mem_read(buf, count)))
            result = count
            if writes.count(TICK) == 3:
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
        if case != "exact":
            fds.append(5)
        if case == "folded":
            fds.append(6)
        label = {"exact": b"EXACT FAIL", "folded": b"CASE FOLDED",
                 "denied": b"LOOKUP ERROR", "close": b"LOOKUP ERROR"}.get(case, b"CASE PASS")
        reports.append(b"A8 HFSX " + label + b"\n")
    assert paths == [b"/dev/console", *probes, target]
    assert closed == fds + ([] if case == "missing" else [4])
    assert calls.count(93) == 3 and calls.count(3) == int(case != "missing"), (case, calls)
    prefix = b"A8 VFS " if fixture else b"A8 eMMC "
    assert writes[3:] == [TICK, *reports, prefix + expected + b"\n", TICK, TICK], (case, writes)
    print(f"{case}: {expected.decode()}, two subsequent heartbeats")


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
    if b"/sbin/Launchd\0" in image:
        for case in ("exact", "folded", "denied", "close"):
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
