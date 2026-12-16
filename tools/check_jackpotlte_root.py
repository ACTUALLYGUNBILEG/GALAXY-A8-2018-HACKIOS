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

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
    UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_SP, UC_ARM64_REG_PC, UC_ARM64_REG_LR,
)

from a530n_boot import parse_boot
from check_jackpotlte_console import ARGS, SLIDE, TOP, machine
from check_jackpotlte_emmc import USERDATA_START, fixture
from check_jackpotlte_recovery import DIGEST, SIZE, crc32c
from mkpayload_jackpotlte import parse_macho, reference_tools_path
from patch_v10_bootcpu_signal import parse_macho as read_symbols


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


def check(data, symbols, segments, boot, reg, case, outer=None, reference=None, full_hash=False):
    cpu = machine(data, segments)
    cpu.mem_map(ARGS + 4096, 12288)
    cpu.mem_write(ARGS + 32, reg)
    sectors = outer.seek(0, 2) // 512 if outer else 0
    gpt = bytes(fixture(case, sectors, start_lba=USERDATA_START if outer else 2048))
    overlay = fault_sectors(outer, case) if outer else {}
    page = 0
    headers = []
    start = 2048 + 32768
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
            elif outer:
                assert USERDATA_START <= a < USERDATA_START + sectors
                outer.seek((a - USERDATA_START) * 512)
                sector = overlay.get(a, outer.read(512))
                if case == "alternate" and sector.startswith(b"HX\0\5\200\0\1\0"):
                    if marks[-1][0] == 294:
                        headers.append(a)
                        if len(headers) == 2:
                            sector = bytes(512)
            else:
                assert start <= a < start + 16384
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
            assert (a, b, c, e, string(f)) == (42 << 24, 1, 0, 0o400, b"emmcroot0")
            nodes.append(a)
            result = 0 if case == "no-node" else ARGS + 64
        elif name == "_bdevsw_remove":
            assert case == "no-node" and a == 42
        elif name in ("_cdevsw_add_with_bdev", "_PE_parse_boot_argn", "_buf_seterror"):
            raise AssertionError(f"unexpected {name}")
        elif name == "_buf_count":
            result = 4096
        elif name == "_buf_flags":
            result = 1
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

    for name in ("_SecureDTLookupEntry", "_SecureDTGetProperty", "_ml_io_map",
                 "_sweet_early_mark", "_emmc_read_sector", "_printf", "_bdevsw_add",
                 "_devfs_make_node", "_bdevsw_remove", "_cdevsw_add_with_bdev",
                 "_PE_parse_boot_argn", "_buf_count", "_buf_flags", "_buf_blkno",
                 "_buf_setresid", "_buf_map", "_buf_unmap", "_buf_seterror",
                 "_buf_biodone", "_lck_mtx_lock", "_lck_mtx_unlock"):
        cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])

    def call(name):
        cpu.reg_write(UC_ARM64_REG_X0, ARGS)
        cpu.reg_write(UC_ARM64_REG_X1, 2 if outer else 1)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.emu_start(symbols[name], stop, count=15000000 if outer else 1500000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        return cpu.reg_read(UC_ARM64_REG_X0)

    result = call("_jackpotlte_emmc_rootdev")
    if outer and case == "valid":
        assert result == 0 and nodes == [42 << 24]
        assert struct.unpack("<I", cpu.mem_read(ARGS, 4))[0] == nodes[0]
        assert reads[:33] == list(range(1, 34))
        assert marks[-1] == (296, b"v42 read-only iOS image selected")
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
        if full_hash:
            verify_map(outer, runs)
        expected = [291, 292, 293, 294, 295, 296, 277, 278]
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
                    "alternate": 295, "no-node": 295}.get(case, 291)
            if case == "missing":
                assert marks[-1] == (293, b"a8ios16.img missing")
            expected = list(range(291, last + 1))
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
    minimum = 4096 if args.outer else 24 << 20
    if not args.boot.is_file() or not minimum <= args.boot.stat().st_size <= (32 << 20):
        parser.error("expected a regular Android BOOT image")
    boot = args.boot.read_bytes()
    payload = parse_boot(boot)["ramdisk"]
    offset, length = struct.unpack_from("<QQ", payload, 32)
    root, _ = adt.parse(payload[offset:offset + length])
    reg = next(node for node in root.children if node.name == "jackpotlte-emmc").prop("reg")
    data = args.kernel.read_bytes()
    symbols = {k: v - SLIDE for k, v in read_symbols(data)[1].items()}
    segments = parse_macho(data)["segments"]
    cases = ("valid", "wrong-slot", "entries-crc", "alternate", "no-node", "bad-reg")
    if args.outer:
        assert payload[0x48:].split(b"\0", 1)[0].split()[-1] == b"rd=a8file"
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
