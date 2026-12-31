#!/usr/bin/env python3
"""Exercise the linked ARM64 root selector and its first block read.

Use synthetic GPT sectors, the packaged ADT and BOOT image, and simulated
kernel services. No physical storage or full XNU boot is involved.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import sys

from unicorn import UC_HOOK_CODE, UC_PROT_READ
from unicorn.arm64_const import (
    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
    UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_SP, UC_ARM64_REG_PC, UC_ARM64_REG_LR,
)

from a530n_boot import parse_boot
from check_jackpotlte_console import ARGS, SLIDE, TOP, machine, mount_version
from check_jackpotlte_emmc import USERDATA_START, fixture
from check_jackpotlte_recovery import DIGEST, SIZE, crc32c
from check_jackpotlte_target import CATALOG, CONTROL, valid_md0_command
from mkpayload_jackpotlte import parse_macho, reference_tools_path
from patch_v10_bootcpu_signal import parse_macho as read_symbols

DIRECTORY_CASES = ("namei-failed", "path-exists", "wrong-parent", "mkdir-denied", "mkdir-failed")
PAGING_CASES = ("dev-lookup-failed", "map-failed", "page-io", "bad-padding", "cache-short")
MOUNT_CASES = ("mount-refused", "open-failed", "bad-stream", "unmount-busy", *DIRECTORY_CASES, *PAGING_CASES)


def verify_map(outer, runs):
    """Stream every byte in order through the compiled reader's physical map."""
    digest = hashlib.sha256()
    blocks = 0
    for logical, physical, count in runs:
        assert logical == blocks and 0 < count <= 32768
        blocks += count
        assert blocks <= SIZE // 4096
        outer.seek(physical * 4096)
        left = count * 4096
        while left:
            chunk = outer.read(min(4 << 20, left))
            assert chunk, "unexpected end of host ext4 file"
            digest.update(chunk)
            left -= len(chunk)
    assert blocks == SIZE // 4096 and digest.hexdigest() == DIGEST, digest.hexdigest()
    print(f"Mapped image SHA-256 {digest.hexdigest()}")


def fault_sectors(outer, case):
    """Overlay valid checksums so rejection tests the intended condition."""
    if case not in ("dirty", "recovery", "missing"):
        return {}

    def read_at(offset, size):
        outer.seek(offset)
        data = bytearray(outer.read(size))
        assert len(data) == size
        return data

    offset = 1024
    sb = read_at(offset, 1024)
    flags, ro = struct.unpack_from("<II", sb, 96)
    if case == "missing":
        table, = struct.unpack("<I", read_at(4096 + 8, 4))
        size, = struct.unpack_from("<H", sb, 88)
        root = read_at(table * 4096 + size, size)
        block, = struct.unpack_from("<I", root, 60)
        offset = block * 4096
        data = read_at(offset, 4096)
        # Give the image a different name of the same length in memory.
        end = 4084 if ro & 0x400 else 4096
        pos = 0
        while pos < end:
            ino, length, n = struct.unpack_from("<IHB", data, pos)
            assert 8 <= length <= end - pos and n <= length - 8
            if ino and data[pos + 8:pos + 8 + n] == b"a8ios16.img":
                data[pos + 8] = ord("x")
                break
            pos += length
        else:
            raise AssertionError("expected a8ios16.img in test volume")
        if ro & 0x400:
            seed = struct.unpack_from("<I", sb, 624)[0] if flags & 0x2000 else crc32c(sb[104:120])
            crc = crc32c(struct.pack("<I", 2) + root[100:104] + data[:end], seed)
            struct.pack_into("<I", data, 4092, crc)
    else:
        data = sb
        if case == "dirty":
            struct.pack_into("<H", data, 58, 0)
        else:
            struct.pack_into("<I", data, 96, flags | 4)
        if ro & 0x400:
            struct.pack_into("<I", data, 1020, crc32c(data[:1020]))
    return {USERDATA_START + (offset + p) // 512: bytes(data[p:p + 512])
            for p in range(0, len(data), 512)}


def check(data, symbols, segments, boot, reg, case, outer=None, reference=None, full_hash=False,
          *, gpt=None, probe=False):
    cpu = machine(data, segments)
    cpu.mem_map(ARGS + 4096, 12288)
    cpu.mem_write(ARGS + 32, reg)
    sectors = outer.seek(0, 2) // 512 if outer else 0
    if gpt is None:
        gpt = bytes(fixture(case, sectors, start_lba=USERDATA_START if outer else 2048))
    else:
        assert outer and case in ("valid", "mounted", "bad-launchd", "bad-range", *MOUNT_CASES)
        assert len(gpt) == 33 * 512
    overlay = fault_sectors(outer, case) if outer else {}
    command = parse_boot(boot)["ramdisk"][72:680].rstrip(b"\0")
    args = command.split()
    catalog = probe and CATALOG in data
    vnode = catalog and b"v47 private vnode test\0" in data
    mount = vnode and mount_version(data)
    if case in DIRECTORY_CASES:
        assert mount in (b"v49", b"v50", b"v51", b"v52", b"v53", b"v54", b"v55", b"v56")
    if case in PAGING_CASES:
        assert mount in (b"v50", b"v51", b"v52", b"v53", b"v54", b"v55", b"v56")
    if case in MOUNT_CASES:
        assert mount and outer is not None
    retained = vnode and outer is not None and case in ("valid", "bad-range", *MOUNT_CASES)
    if catalog:
        # PC-relative code runs at the low Unicorn slide. The constant
        # catalog table still points to strings at their linked kernel VAs.
        text = next(seg for seg in segments if seg["name"] == "__TEXT")
        off = text["fileoff"]
        cpu.mem_map(text["vmaddr"], text["vmsize"], UC_PROT_READ)
        cpu.mem_write(text["vmaddr"], data[off:off + text["filesize"]])
    if probe:
        assert (not outer or catalog) and valid_md0_command(data, command)
        options = dict(arg.split(b"=", 1) for arg in args)
        if case == "wrong-part":
            options[b"emmcpart"] = b"USERDATA"
        elif case == "wrong-root":
            options[b"rd"] = b"a8file"
    ram = bool(outer and b"a8ram=1" in args and case != "readonly")
    ram_addr = 0x50000000
    ram_bytes = (16 << 20) + (8 * 32768) + 4
    allocations, frees, errors, residuals = [], [], [], []
    page, request, flags = 0, 4096, 1
    headers = []
    corrupted = []
    start = 2048 if probe else 2048 + 32768
    if probe and outer:
        assert gpt and struct.unpack_from("<QQ", gpt, 512 + 11 * 128 + 32) == (145408, 210943)
        start = 145408
    stop = ARGS + 1024
    marks, reads, nodes, completions = [], [], [], []
    registers = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                 UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5)

    def string(addr):
        return bytes(cpu.mem_read(addr, 64)).split(b"\0")[0]

    def hook(mu, addr, size, name):
        a, b, c, d, e, f = (mu.reg_read(r) for r in registers)
        result = 0
        if name == "_SecureDTLookupEntry":
            assert string(b) == b"/jackpotlte-emmc"
            mu.mem_write(c, struct.pack("<Q", ARGS + 16))
            result = 1
        elif name == "_SecureDTGetProperty":
            assert a == ARGS + 16 and string(b) == b"reg"
            mu.mem_write(c, struct.pack("<Q", ARGS + 32))
            mu.mem_write(d, struct.pack("<I", len(reg)))
            result = 1
        elif name == "_ml_io_map":
            assert (a, b) == (0x13500000, 0x2000)
            result = ARGS + 8192
        elif name == "_sweet_early_mark":
            marks.append((a, string(b)))
        elif name == "_emmc_read_sector":
            reads.append(a)
            if 1 <= a <= 33:
                sector = gpt[(a - 1) * 512:a * 512]
            elif probe and outer and start <= a < start + 8:
                assert nodes == [42 << 24]
                sector = boot[(a - start) * 512:(a - start + 1) * 512]
            elif outer:
                assert USERDATA_START <= a < USERDATA_START + sectors
                outer.seek((a - USERDATA_START) * 512)
                sector = overlay.get(a, outer.read(512))
                if case == "page-io" and marks[-1][0] == 345 and not corrupted:
                    corrupted.append(a)
                    result = 5
                if case == "bad-stream" and marks[-1][0] == 334 and not corrupted:
                    # Corrupt the mounted stream only, after the private samples passed.
                    assert sector.startswith(b"\xcf\xfa\xed\xfe\x0c\0\0\x01")
                    corrupted.append(a)
                    sector = bytes([sector[0] ^ 1]) + sector[1:]
                if case == "bad-range" and marks[-1][0] == 324 and not corrupted:
                    assert sector.startswith(b"\xcf\xfa\xed\xfe\x0c\0\0\x01")
                    # First 64-byte sample and the second sample share this sector.
                    # Alter only the second sample, after the complete CRC passed.
                    if len(reads) > 1 and reads[-2] == a:
                        corrupted.append(a)
                        sector = sector[:509] + bytes([sector[509] ^ 1]) + sector[510:]
                if case == "bad-launchd" and marks[-1][0] == 315 and not corrupted:
                    # Perturb one returned sector only, never the cached device page.
                    if sector.startswith(b"\xcf\xfa\xed\xfe\x0c\0\0\x01"):
                        corrupted.append(a)
                        sector = bytes([sector[0] ^ 1]) + sector[1:]
                if case == "alternate" and sector.startswith(b"HX\0\5\200\0\1\0"):
                    if marks[-1][0] == 294:
                        headers.append(a)
                        if len(headers) == 2:
                            sector = bytes(512)
            else:
                assert start <= a < start + (8 if probe else 16384)
                offset = (a - 2048) * 512
                sector = boot[offset:offset + 512]
                if a == start + 16382 and case == "alternate":
                    sector = bytes(512)
            assert len(sector) == 512
            mu.mem_write(b, sector)
        elif name == "_bdevsw_add":
            assert b == symbols["_jackpotlte_emmc_bdevsw"]
            result = 42
        elif name == "_devfs_make_node":
            mode = 0o600 if ram else 0o400
            assert (a, b, c, e, string(f)) == (42 << 24, 1, 0, mode, b"emmcroot0")
            nodes.append(a)
            result = 0 if case == "no-node" else ARGS + 64
        elif name == "_devfs_make_link":
            # The legacy stub missed the zero-plane event-log panic on v48.
            assert mount == b"v48", "devfs_make_link before devfs mount"
            assert retained and nodes == [42 << 24] and a == ARGS + 64 and string(b) == b"a8hx/boot"
        elif name == "_bdevsw_remove":
            assert case == "no-node" and a == 42
        elif name == "_PE_parse_boot_argn" and probe:
            key = string(a)
            value = (struct.pack("<I", int(options[key])) if key in (b"emmcprobe", b"a8catalog")
                     else options[key] + b"\0")
            assert len(value) <= c
            mu.mem_write(b, value)
            result = 1
        elif name == "_PE_parse_boot_argn":
            assert outer and string(a) == b"a8ram" and c == 4
            if ram:
                mu.mem_write(b, struct.pack("<I", 1))
                result = 1
        elif name == "_kalloc_ext":
            assert ram and b == ram_bytes and c & 6 == 6 and not allocations, (b, c)
            allocations.append(b)
            if case != "no-memory":
                mu.mem_map(ram_addr, (b + 4095) & ~4095)
                result = ram_addr
                mu.reg_write(UC_ARM64_REG_X1, b)
        elif name == "_kfree_ext":
            assert case == "no-node" and ram and b == ram_addr and c == ram_bytes
            frees.append(b)
        elif name == "_buf_seterror":
            errors.append(b)
        elif name == "_buf_setresid":
            residuals.append(b)
        elif name == "_cdevsw_add_with_bdev":
            raise AssertionError(f"unexpected {name}")
        elif name == "_buf_count":
            result = request
        elif name == "_buf_flags":
            result = flags
        elif name == "_buf_blkno":
            result = page * 8
        elif name == "_buf_map":
            mu.mem_write(b, struct.pack("<Q", ARGS + 4096))
        elif name == "_buf_biodone":
            completions.append(a)
        elif name in ("_lck_mtx_lock", "_lck_mtx_unlock"):
            assert a == symbols["_jackpotlte_emmc_lock"]
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    if mount:
        addr = symbols["_devfs_make_link"]
        cpu.hook_add(UC_HOOK_CODE, hook, "_devfs_make_link", begin=addr, end=addr)
    for name in ("_SecureDTLookupEntry", "_SecureDTGetProperty", "_ml_io_map",
                 "_sweet_early_mark", "_emmc_read_sector", "_printf", "_bdevsw_add",
                 "_devfs_make_node", "_bdevsw_remove", "_cdevsw_add_with_bdev",
                 "_PE_parse_boot_argn", "_kalloc_ext", "_kfree_ext", "_buf_count", "_buf_flags", "_buf_blkno",
                 "_buf_setresid", "_buf_map", "_buf_unmap", "_buf_seterror",
                 "_buf_biodone", "_lck_mtx_lock", "_lck_mtx_unlock"):
        cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])

    def call(name):
        cpu.reg_write(UC_ARM64_REG_X0, ARGS)
        cpu.reg_write(UC_ARM64_REG_X1, 2 if outer else 1)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        budget = 250000000 if outer and catalog else 15000000 if outer else 1500000
        cpu.emu_start(symbols[name], stop, count=budget)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        return cpu.reg_read(UC_ARM64_REG_X0)

    if probe:
        call("_jackpotlte_emmc_probe")
        prefix = [261]
        if catalog and case not in ("wrong-part", "wrong-root", "bad-reg"):
            assert not cpu.mem_read(symbols["_a8_file_active"], 1)[0]
            assert any(cpu.mem_read(symbols["_a8_nruns"], 4)) == retained
            if outer and case in ("valid", "bad-range", *MOUNT_CASES):
                prefix += [314, 292, 293, 294, 295, 315, 316, 317, 318, 319, 320]
                assert (320, b"v46 HFSX four files PASS") in marks, marks
                print(f"v46 catalog passed, {len(reads)-33} reads before BOOT scan")
            elif case == "bad-launchd":
                prefix += [314, 292, 293, 294, 295, 315, 316, 321]
                assert len(corrupted) == 1 and (316, b"launchd read failed") in marks, marks
                assert (321, b"v46 HFSX probe FAILED") in marks, marks
                print("v46 rejected an altered launchd sector at 316")
            else:
                prefix += [314] + ([292] if outer else []) + [321]
                assert (321, b"v46 HFSX probe FAILED") in marks, marks
                if outer:
                    assert (292, b"unsupported or dirty ext4") in marks
        if case not in ("valid", "mounted", "bad-launchd", "bad-range", *MOUNT_CASES):
            assert marks[-1][0] == 266 and not cpu.mem_read(symbols["_emmc_ready"], 1)[0], marks
            assert len(nodes) == int(case == "no-node") and all(1 <= n <= 33 for n in reads)
            if case in ("wrong-part", "wrong-root", "bad-reg"):
                assert not reads
            print(f"md0 {case} rejected at 266: {marks[-1][1].decode()}")
            return
        assert nodes == [42 << 24] and reads[-33:] == list(range(1, 34))
        # The node registration report repeats the catalog result too.
        replay = [prefix[-1]] if catalog else []
        assert [n for n, _ in marks] == prefix + [262, 263, 264] + replay + [265], marks
        if vnode:
            from check_jackpotlte_vnode import check_vnodes
            cache_pages = None
            if mount in (b"v52", b"v53", b"v54", b"v55", b"v56") and retained and case == "valid":
                from check_jackpotlte_diag import cache_fixture
                position = reference.tell()
                try:
                    cache_pages = cache_fixture(data, reference, libraries=mount in (b"v53", b"v54", b"v55", b"v56"))
                finally:
                    reference.seek(position)
            check_vnodes(cpu, symbols, call, marks, case if retained else "skip",
                         mount=mount, cache_pages=cache_pages,
                         page_bytes=16384 if b"v67 VM 16K hardware 4K\0" in data
                         and b"a8pair=1" in command.split() else 4096)
            if case in ("bad-range", "bad-stream", "page-io"):
                assert len(corrupted) == 1
        before = len(reads)
        call("_jackpotlte_emmc_strategy")
        assert reads[before:] == list(range(start, start + 8))
        assert cpu.mem_read(ARGS + 4096, 4096) == boot[:4096]
        assert completions == [ARGS] and not errors and residuals[-1] == 0
        assert marks[-2:] == [(267, b"eMMC BOOT strategy read entered"),
                             (268, b"BOOT block read returned")]
        for page, flags, expected_error in ((1, 1, 22), (0, 0, 30)):
            errors.clear()
            completions.clear()
            call("_jackpotlte_emmc_strategy")
            assert errors == [expected_error] and residuals[-1] == 4096 and completions == [ARGS]
            assert len(reads) == before + 8 and marks[-1] == (268, b"BOOT block read failed")
        if outer and case == "valid" and b"a8pair=1" in args and "_jackpotlte_cache_read" in symbols:
            # Use the real ext4 runs and device flags retained after the catalog
            # walk. Read both ends of each external extent through the same
            # linked sector stack used by the new primary mount.
            from jackpotlte_pair import STARTUP_SIZE, PAGE, check_disk
            payload = parse_boot(boot)["ramdisk"]
            count, = struct.unpack_from("<I", payload, 12)
            _, size, off, used = struct.unpack_from("<4Q", payload, 680 + (count-1)*32)
            if size == STARTUP_SIZE:
                assert used == size
                disk = payload[off:off+size]
                check_disk(disk, data)
                fork, dst = 0x54000000, 0x54004000
                cpu.mem_map(fork, 2*PAGE)
                for i in range(43):
                    _, descriptor, first, length = struct.unpack_from("<80s80sII", disk, 8896512+168*i)
                    cpu.mem_write(fork, descriptor)
                    for pos in (0, length-PAGE, length, 1):
                        previous = len(reads)
                        for reg_id, value in zip(registers, (fork, pos, dst)):
                            cpu.reg_write(reg_id, value)
                        cpu.reg_write(UC_ARM64_REG_SP, TOP)
                        cpu.reg_write(UC_ARM64_REG_LR, stop)
                        cpu.emu_start(symbols["_jackpotlte_cache_read"], stop, count=2000000)
                        assert cpu.reg_read(UC_ARM64_REG_PC) == stop
                        status = cpu.reg_read(UC_ARM64_REG_X0)
                        if pos == length or pos % PAGE:
                            assert status == 5 and len(reads) == previous
                            continue
                        assert status == 0 and len(reads) == previous+32
                        at = 8912896 + (first + pos//PAGE)*32
                        assert hashlib.sha256(cpu.mem_read(dst, PAGE)).digest() == disk[at:at+32], i
                print("Indexed primary storage matched 86 cache pages via p25, rejected EOF and misalignment")
        print("md0 BOOT 4 KiB matched, next page and write refused")
        return
    result = call("_jackpotlte_emmc_rootdev")
    assert len(frees) == int(ram and case == "no-node")
    if case == "mounted":
        assert result and not nodes and marks[-1] == (292, b"unsupported or dirty ext4"), marks
        assert [i for i, _ in marks] == [291, 292]
        print("Mounted snapshot rejected at 292 as expected")
        return
    if outer and case in ("valid", "readonly"):
        assert result == 0, marks
        assert result == 0 and nodes == [42 << 24]
        assert struct.unpack("<I", cpu.mem_read(ARGS, 4))[0] == nodes[0]
        assert reads[:33] == list(range(1, 34))
        assert marks[-1] == (296, b"v43 volatile iOS root selected" if ram else
                             b"v42 read-only iOS image selected")
        assert bool(allocations) == ram
        count, = struct.unpack("<I", cpu.mem_read(symbols["_a8_nruns"], 4))
        assert 0 < count <= 2048
        pages = {0, 1, 4194303}
        runs = list(struct.iter_unpack("<III", cpu.mem_read(symbols["_a8_runs"], 12 * count)))
        for logical, physical, blocks in runs:
            assert 0 < physical and (physical + blocks) * 8 <= sectors
            pages.update((logical, logical + blocks - 1))
        for page in sorted(pages):
            assert 0 <= page < 4194304
            before = len(reads)
            call("_jackpotlte_emmc_strategy")
            assert len(reads) == before + 8
            reference.seek(page * 4096)
            assert cpu.mem_read(ARGS + 4096, 4096) == reference.read(4096), page
        assert completions == [ARGS] * len(pages)
        print(f"{len(pages)} linked reads across {count} extents OK")
        if full_hash and case == "valid":
            verify_map(outer, runs)
        expected = [291, 292, 293, 294, 295]
        if ram:
            expected.append(305)
        expected += [296, 277, 278]
        assert not errors
        if ram or case == "readonly":
            page, flags = 4194303, 0
            original = bytes(cpu.mem_read(ARGS + 4096, 4096))
            modified = bytes(v ^ 0x55 for v in original)
            cpu.mem_write(ARGS + 4096, modified)
            request = 513
            before = len(reads)
            call("_jackpotlte_emmc_strategy")
            if ram:
                assert len(reads) == before + 1 and not errors and residuals[-1] == 0
                assert marks[-1] == (306, b"first iOS root write held in RAM")
                expected.append(306)
            else:
                assert len(reads) == before and errors == [30] and residuals[-1] == 513
                expected.append(279)
            request, flags = 4096, 1
            cpu.mem_write(ARGS + 4096, bytes(4096))
            call("_jackpotlte_emmc_strategy")
            assert len(reads) == before + (7 if ram else 8)
            assert cpu.mem_read(ARGS + 4096, 4096) == (modified[:513] + original[513:] if ram else original)
            assert len(completions) == len(pages) + 2 and residuals[-1] == 0
            if ram:
                page, flags = 4194304, 0
                call("_jackpotlte_emmc_strategy")
                assert errors == [22] and residuals[-1] == 4096
                assert marks[-1] == (307, b"invalid RAM write range")
                expected.append(307)
    elif case == "valid":
        assert result == 0 and nodes == [42 << 24]
        assert struct.unpack("<I", cpu.mem_read(ARGS, 4))[0] == nodes[0]
        assert reads == list(range(1, 34)) + [start + 2, start + 16382]
        version = b"v41" if b"v41 eMMC PID 1 console open entered" in data else b"v40"
        assert marks[-1] == (275, version + b" eMMC HFSX 8 MiB root selected")
        call("_jackpotlte_emmc_strategy")
        assert completions == [ARGS] and reads[35:] == list(range(start, start + 8))
        assert cpu.mem_read(ARGS + 4096, 4096) == boot[16 << 20:(16 << 20) + 4096]
        assert marks[-1] == (278, b"first root read OK")
        expected = [272, 273, 274, 275, 277, 278]
    else:
        assert result and cpu.mem_read(ARGS, 4) == bytes(4)
        assert len(nodes) == int(case == "no-node")
        assert not cpu.mem_read(symbols["_emmc_ready"], 1)[0]
        expected = [272, 273, 274] if case in ("alternate", "no-node") else [272]
        if outer:
            last = {"dirty": 292, "recovery": 292, "missing": 293,
                    "alternate": 295, "no-node": 295, "no-memory": 295}.get(case, 291)
            if case == "missing":
                assert marks[-1] == (293, b"a8ios16.img missing")
            expected = list(range(291, last + 1))
            if ram and case in ("no-node", "no-memory"):
                assert allocations == [ram_bytes]
                expected.append(305)
    assert [i for i, _ in marks] == expected, marks
    print(f"{case} OK, stages {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("boot", type=Path)
    parser.add_argument("--reference-tools", type=Path)
    parser.add_argument("--outer", type=Path, help="ext4 image for the file-backed path")
    parser.add_argument("--root", type=Path, help="reference HFSX image")
    parser.add_argument("--full-hash", action="store_true", help="hash all 16 GiB via the ARM64 extent map")
    args = parser.parse_args()
    if args.full_hash and not args.outer:
        parser.error("--full-hash needs --outer and --root")
    if not __debug__:
        parser.error("run without -O to enable assertions")
    sys.path.insert(0, str(reference_tools_path(args.reference_tools)))
    import adt
    if args.outer or args.root:
        if (not args.outer or not args.root or not args.outer.is_file() or not args.root.is_file()
                or args.root.stat().st_size != 16 << 30 or args.outer.stat().st_size % 512):
            parser.error("need --outer and --root regular files (16 GiB reference)")
    data = args.kernel.read_bytes()
    probe = CONTROL in data
    if probe and args.outer:
        parser.error("v45 MockFS does not use the USERDATA image")
    minimum = 4096 if args.outer or probe else 24 << 20
    if not args.boot.is_file() or not minimum <= args.boot.stat().st_size <= (32 << 20):
        parser.error("expected a regular Android BOOT image")
    boot = args.boot.read_bytes()
    payload = parse_boot(boot)["ramdisk"]
    offset, length = struct.unpack_from("<QQ", payload, 32)
    root, _ = adt.parse(payload[offset:offset + length])
    reg = next(node for node in root.children if node.name == "jackpotlte-emmc").prop("reg")
    symbols = {k: v - SLIDE for k, v in read_symbols(data)[1].items()}
    segments = parse_macho(data)["segments"]
    cases = ("valid", "wrong-slot", "entries-crc", "alternate", "no-node", "bad-reg")
    if probe:
        assert valid_md0_command(data, payload[72:680].rstrip(b"\0"))
        for case in ("valid", "bad-reg", "wrong-part", "wrong-root", "header-crc",
                     "entries-crc", "deleted", "duplicate", "size", "no-node"):
            check(data, symbols, segments, boot, bytes(16) if case == "bad-reg" else reg,
                  case, probe=True)
    elif args.outer:
        command = payload[72:680].rstrip(b"\0")
        base = b"debug=0x14 cpus=1 keepsyms=1 rd=a8file"
        assert command in (base, base + b" a8ram=1")
        if command != base:
            assert b"v43 volatile iOS root selected" in data
            cases += ("no-memory", "readonly")
        assert b"v42 read-only iOS image selected" in data
        with args.outer.open("rb") as outer, args.root.open("rb") as reference:
            for case in (*cases, "dirty", "recovery", "missing"):
                check(data, symbols, segments, boot, bytes(16) if case == "bad-reg" else reg,
                      case, outer, reference, full_hash=args.full_hash)
    else:
        for case in cases:
            check(data, symbols, segments, boot, bytes(16) if case == "bad-reg" else reg, case)


if __name__ == "__main__":
    main()
