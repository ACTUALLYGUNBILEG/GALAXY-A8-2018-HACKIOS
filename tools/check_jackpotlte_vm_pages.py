#!/usr/bin/env python3
"""Run the A8 kernel's unmodified CodeDirectory format check on 20H392.

Compare XNU VM geometries using the original on-disk metadata. No signature
is changed or attached. This tests only format compatibility, not a chain
of trust, page authentication or successful shared-region registration.
"""
import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X0,
                                 UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_LR)

from check_jackpotlte_cache_reads import Catalog, cache_members
from check_jackpotlte_console import ARGS, TOP
from check_jackpotlte_libraries import image_table, require
from mkpayload_jackpotlte import parse_macho

EBADEXEC = 85
LIMIT = 655360


def primary_directory(reader, fork, header, size):
    pos, length = struct.unpack_from("<QQ", header, 40)
    require(12 <= length <= LIMIT and pos + length == size, "bad signature extent")
    raw = b"".join(reader.read(fork, pos + off, min(length - off, 0x60000))
                   for off in range(0, length, 0x60000))
    magic, used, count = struct.unpack_from(">III", raw)
    require(magic == 0xfade0cc0 and 12 + count * 8 <= used <= length, "bad SuperBlob")
    entries = [struct.unpack_from(">II", raw, 12 + i * 8) for i in range(count)]
    primary = [off for slot, off in entries if slot == 0]
    require(len(primary) == 1, "expected one primary CodeDirectory")
    off = primary[0]
    require(12 + count * 8 <= off <= used - 40, "bad CodeDirectory offset")
    kind, n = struct.unpack_from(">II", raw, off)
    require(kind == 0xfade0c02 and 40 <= n <= used - off, "bad CodeDirectory size")
    require(raw[off + 39] == 14, "unexpected 20H392 signing page size")
    return raw[off:off + n]


def check_boot_geometry(reader):
    """Exercise build 102's linked page-size decision in isolation."""
    cpu, sym = reader.cpu, reader.sym
    base = sym["_arm_init"]
    code = bytes(cpu.mem_read(base, 0x1000))

    def branch(target, offset):
        return struct.pack("<I", 0x94000000 | (((sym[target] - base - offset) // 4) & 0x3ffffff))

    # Bound the window by unique references and verify the argument setup.
    end, = (i for i in range(0, len(code), 4)
            if code[i:i+4] == branch("_ml_parse_cpu_topology", i))
    call, = (i for i in range(end - 128, end, 4)
             if code[i:i+4] == branch("_PE_parse_boot_argn", i))
    require(code[call-20:call-12] == bytes.fromhex("e1a3009182008052"), "unexpected arm_init ABI")
    log = []

    def hook(mu, addr, size, name):
        a, b = mu.reg_read(UC_ARM64_REG_X0), mu.reg_read(UC_ARM64_REG_X1)
        if name == "_PE_parse_boot_argn":
            require(mu.mem_read(a, 7) == b"a8pair\0" and mu.reg_read(UC_ARM64_REG_X2) == 4
                    and b == TOP - 0x100 + 0x28, "wrong option or destination")
            if pair is not None:
                mu.mem_write(b, struct.pack("<I", pair))
            mu.reg_write(UC_ARM64_REG_X0, int(pair is not None))
        else:
            require(a == 539 and mu.mem_read(b, 22) == b"v67 VM 16K hardware 4K", "wrong geometry label")
            log.append(a)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    handles = [cpu.hook_add(UC_HOOK_CODE, hook, name, begin=sym[name], end=sym[name])
               for name in ("_PE_parse_boot_argn", "_sweet_early_mark")]
    try:
        for pair, mib, shift in ((None, 512, 12), (0, 512, 12), (2, 512, 12),
                                 (1, 512, 14), (None, 1024, 12), (None, 2048, 14)):
            log.clear()
            cpu.mem_write(sym["_const_boot_args"] + 24, struct.pack("<Q", mib << 20))
            cpu.mem_write(sym["_PAGE_SHIFT_CONST"], bytes(4))
            cpu.reg_write(UC_ARM64_REG_SP, TOP - 0x100)
            cpu.emu_start(base + call - 28, base + end, count=100)
            require(cpu.reg_read(UC_ARM64_REG_PC) == base + end and
                    cpu.mem_read(sym["_PAGE_SHIFT_CONST"], 4) == struct.pack("<I", shift) and
                    log == ([539] if pair == 1 else []), "unexpected page selection")
    finally:
        for handle in handles:
            cpu.hook_del(handle)
    print("Linked arm_init selected 16 KiB on the paired 512 MiB bank and preserved default behavior")


def check(kernel, image):
    reader = Catalog(kernel, image)
    cpu, sym = reader.cpu, reader.sym
    if b"v67 VM 16K hardware 4K\0" in kernel:
        check_boot_geometry(reader)
    main, members, forks = cache_members(reader)
    names = image_table(main)
    require(len(names) == 2710 and "/usr/lib/libSystem.B.dylib" in names,
            "expected libSystem in the 20H392 cache")
    require(len(members) == len(forks) == 43, "incomplete cache")

    # The linked function accesses absolute pointers in read-only tables.
    for seg in parse_macho(kernel)["segments"]:
        if seg["name"] in ("__TEXT", "__DATA_CONST"):
            cpu.mem_map(seg["vmaddr"], seg["vmsize"])
            cpu.mem_write(seg["vmaddr"], kernel[seg["fileoff"]:seg["fileoff"] + seg["filesize"]])

    def quiet(mu, addr, size, data):
        mu.reg_write(UC_ARM64_REG_X0, 0)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, quiet, begin=sym["_printf"], end=sym["_printf"])
    start, stop = ARGS + 0x61000, ARGS + 1024
    cpu.mem_map(start, LIMIT)
    for i, ((_, header, size), fork) in enumerate(zip(members, forks)):
        cd = primary_directory(reader, fork, header, size)
        cpu.mem_write(start, cd)
        for shift, expected in ((12, EBADEXEC), (14, 0)):
            cpu.mem_write(sym["_PAGE_SHIFT_CONST"], struct.pack("<I", shift))
            cpu.reg_write(UC_ARM64_REG_X0, start)
            cpu.reg_write(UC_ARM64_REG_X1, len(cd))
            cpu.reg_write(UC_ARM64_REG_LR, stop)
            cpu.reg_write(UC_ARM64_REG_SP, TOP)
            cpu.emu_start(sym["_cs_validate_codedirectory"], stop, count=60000)
            require(cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP,
                    "validator did not return")
            result = cpu.reg_read(UC_ARM64_REG_X0)
            require(result == expected, f"cache {i} VM shift {shift} returned {result}")
            require(cpu.mem_read(start, len(cd)) == cd, "metadata changed")
    print("libSystem present. All 43 original CodeDirectories returned EBADEXEC at 4 KiB and 0 at 16 KiB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    with args.image.open("rb") as image:
        check(args.kernel.read_bytes(), image)
