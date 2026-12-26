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


CACHE_PATH = b"/dev/a8hx/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"


def cache_fixture(kernel, image):
    """Collect only the pages the diagnostic needs, via the linked HFSX reader."""
    from check_jackpotlte_cache_reads import Catalog, cache_members
    reader = Catalog(kernel, image)
    main, members, forks = cache_members(reader)
    cache = []
    table, count = struct.unpack_from("<II", main, 392)
    assert (table, count) == (0x2a7f0, 42)
    for i, ((_, header, size), fork) in enumerate(zip(members, forks)):
        suffix = main[table + (i-1)*56 + 24:table + i*56].split(b"\0")[0] if i else b""
        base, n = struct.unpack_from("<II", header, 16)
        samples = {}
        for j in range(n):
            length, start = struct.unpack_from("<QQ", header, base + 32*j + 8)
            for pos in (start, start + length - 4096):
                assert 0 <= pos <= size - 4096
                samples[pos] = reader.read(fork, pos, 4096)
        if i == 0:
            samples[table] = main[table:table+56*count]
        cache.append((CACHE_PATH + suffix, size, samples))
    return cache


def check(image, page, case, expected, *, access=None, files=None, fault=None,
          cache=None, cache_error=None):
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

    cache_fd, cache_number, mapped_off = False, -1, None
    page_checks, reads = [], []

    def syscall(mu, interrupt, _):
        nonlocal cache_fd, cache_number, mapped_off
        nonlocal opened, mapped, pos, unmaps, boot_reads
        assert interrupt == 2, interrupt
        nr = mu.reg_read(UC_ARM64_REG_X16)
        fd, buf, count = map(mu.reg_read, (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2))
        calls.append(nr)
        result, failed, errno = 0, False, 5
        if nr == 5 and cache is not None and bytes(mu.mem_read(fd, 17)) == b"/dev/a8hx/System/":
            assert not opened and not mapped and not cache_fd and buf == count == 0
            cache_number += 1
            path = bytes(mu.mem_read(fd, 112)).split(b"\0")[0]
            assert cache[cache_number][0] == path, (cache_number, path)
            failed = cache_error == "open" and cache_number == 27
            cache_fd, result = not failed, 8
        elif nr == 153:
            assert fd == 8 and cache_fd and not mapped
            pos_in_file = mu.reg_read(UC_ARM64_REG_X3)
            block = cache[cache_number][2][pos_in_file]
            assert count == len(block)
            if count == 2352:
                assert not cache_number and buf == top - 9232
                if cache_error == "table":
                    block = bytes([block[0] ^ 1]) + block[1:]
            else:
                assert buf == top - 4112
                if cache_error == "uuid" and cache_number == 2:
                    block = block[:88] + bytes([block[88] ^ 1]) + block[89:]
                if cache_error == "size" and cache_number == 1:
                    block = block[:520] + bytes(8) + block[528:]
                if cache_error == "short" and cache_number == 3 and pos_in_file:
                    block = block[:-1]
                if cache_error == "crc" and cache_number == 42 and pos_in_file:
                    block = block[:-1] + bytes([block[-1] ^ 1])
            reads.append((cache_number, pos_in_file))
            mu.mem_write(buf, block)
            result = len(block)
        elif nr == 197 and cache_fd:
            assert (fd, buf, count) == (0, 4096, 1) and not mapped
            assert (mu.reg_read(UC_ARM64_REG_X3), mu.reg_read(UC_ARM64_REG_X4)) == (2, 8)
            offset = mu.reg_read(UC_ARM64_REG_X5)
            assert reads[-1] == (cache_number, offset)
            block = cache[cache_number][2][offset]
            assert len(block) == 4096 and offset % 4096 == 0
            failed = cache_error == "map" and cache_number == 1
            if not failed:
                mapped, result, mapped_off = True, mapping, offset
                mu.mem_map(mapping, 4096)
                if ((cache_error == "diff" and cache_number == 41 and offset) or
                        (cache_error == "crc" and cache_number == 42 and offset)):
                    block = block[:-1] + bytes([block[-1] ^ 1])
                mu.mem_write(mapping, block)
        elif nr == 73 and cache_fd:
            assert mapped and (fd, buf) == (mapping, 4096)
            page_checks.append((cache_number, mapped_off))
            mapped, mapped_off = False, None
            failed = cache_error == "unmap" and cache_number == 1
            mu.mem_unmap(mapping, 4096)
        elif nr == 6 and fd == 8:
            assert not mapped and cache_fd
            cache_fd = False
            failed = cache_error == "close" and cache_number == 28
        elif nr == 5 and hx and bytes(mu.mem_read(fd, 10)) == b"/dev/a8hx/":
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
    cpu.emu_start(BASE + 0x400, BASE + 0x4000, count=40000000 if files else 20000)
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
        assert not cache_fd
        if cache is not None and files and not fault:
            sequence.append(b"A8HX 05\n")
            if cache_error != "table":
                sequence.append(b"A8HX 06\n")
            if cache_error in (None, "diff", "crc"):
                sequence.append(b"A8HX 07\n")
            if cache_error:
                expected_code = {"open": 271, "table": 2, "uuid": 22, "size": 12,
                                 "short": 33, "map": 14, "diff": 415, "unmap": 16,
                                 "close": 287, "crc": 438}[cache_error]
                sequence.append(b"A8C %03d\n" % expected_code)
            else:
                sequence.append(b"A8HX 08\n")
                wanted = [(i, offset) for i, (_, _, samples) in enumerate(cache)
                          for offset in samples if offset % 4096 == 0]
                assert page_checks == wanted and len(wanted) == 102
                assert len(reads) == 146 and cache_number == 42
            print("PID 1 cache", cache_error or "complete", sequence[-1], len(page_checks))
        else:
            assert cache_number == -1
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
    parser.add_argument("--kernel", type=Path, help="linked kernel for cache test with --root")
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
            cache = None
            if CACHE_PATH in image:
                if not args.kernel:
                    parser.error("v52 --root also requires --kernel")
                cache = cache_fixture(args.kernel.read_bytes(), stream)
        for fault in (None, "E1", "E2", "E3", "E4", "E5", "E7", "E8", "crc", "mismatch", "eof", "tail"):
            check(image, page, "valid", success, files=files, fault=fault, cache=cache)
        if cache:
            for failure in ("open", "table", "uuid", "size", "short", "map", "diff",
                            "unmap", "close", "crc"):
                check(image, page, "valid", success, files=files, cache=cache, cache_error=failure)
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
