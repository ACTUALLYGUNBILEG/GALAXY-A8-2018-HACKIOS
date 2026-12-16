#!/usr/bin/env python3
"""Exercise the linked ARM64 root selector and its first block read.

Use synthetic GPT sectors, the packaged ADT and BOOT image, and simulated
kernel services. No physical storage or full XNU boot is involved.
"""
import argparse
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
from check_jackpotlte_emmc import fixture
from mkpayload_jackpotlte import parse_macho, reference_tools_path
from patch_v10_bootcpu_signal import parse_macho as read_symbols


def check(data, symbols, segments, boot, reg, case):
    cpu = machine(data, segments)
    cpu.mem_map(ARGS + 4096, 12288)
    cpu.mem_write(ARGS + 32, reg)
    gpt = bytes(fixture(case))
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
            result = 0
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
        cpu.reg_write(UC_ARM64_REG_X1, 1)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.emu_start(symbols[name], stop, count=1500000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        return cpu.reg_read(UC_ARM64_REG_X0)

    result = call("_jackpotlte_emmc_rootdev")
    if case == "valid":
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
    assert [i for i, _ in marks] == expected, marks
    print(f"{case} OK, stages {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("boot", type=Path)
    parser.add_argument("--reference-tools", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to enable assertions")
    sys.path.insert(0, str(reference_tools_path(args.reference_tools)))
    import adt
    if not args.boot.is_file() or not (24 << 20) <= args.boot.stat().st_size <= (32 << 20):
        parser.error("expected a regular Android BOOT image")
    boot = args.boot.read_bytes()
    payload = parse_boot(boot)["ramdisk"]
    offset, length = struct.unpack_from("<QQ", payload, 32)
    root, _ = adt.parse(payload[offset:offset + length])
    reg = next(node for node in root.children if node.name == "jackpotlte-emmc").prop("reg")
    data = args.kernel.read_bytes()
    symbols = {k: v - SLIDE for k, v in read_symbols(data)[1].items()}
    segments = parse_macho(data)["segments"]
    for case in ("valid", "wrong-slot", "entries-crc", "alternate", "no-node", "bad-reg"):
        check(data, symbols, segments, boot, bytes(16) if case == "bad-reg" else reg, case)


if __name__ == "__main__":
    main()
