"""Check packed BGRA metadata with the PC copy of 20H392 and linked A8 scanout.

Use the output of test_jackpotlte_surface.c. Exercise the original IOSurface
client constructor and exported accessors on a synthetic object. No live
client, IOSurfaceRoot, task mapping, compositor or physical display is used.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE, UC_PROT_READ, UC_PROT_EXEC
from unicorn.arm64_const import UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X6

from check_jackpotlte_cache_reads import Catalog, image_table, cache_members
from check_jackpotlte_console import ARGS, SLIDE, TOP, machine, parse_macho, read_symbols
from check_jackpotlte_panel import REGS, cache_bytes
from mkadt_jackpotlte import FB_WIDTH, FB_HEIGHT, FB_SIZE

BASE = 0x1a397f000
IVAR = 0x1dd6a68a8
ADDRESS = 0x500000000
PITCH = 4352
LENGTH = (PITCH * FB_HEIGHT + 16383) & ~16383
BGRA = 0x42475241
REPLY, OBJ, CLIENT, STOP = (0x30000000 + i * 4096 for i in range(4))
GETTERS = {
    "id": (0x1658, 0x103), "width": (0x273c, FB_WIDTH), "height": (0x1b48, FB_HEIGHT),
    "stride": (0x3c98, PITCH), "base": (0x43fc, ADDRESS), "planes": (0x1b64, 0),
    "format": (0x2044, BGRA), "bytes": (0x4f80, 4), "length": (0x2060, LENGTH),
    "element_width": (0x5de4, 1), "element_height": (0x1bac, 1),
}


def framework(reader):
    main, members, forks = cache_members(reader)
    path = "/System/Library/Frameworks/IOSurface.framework/IOSurface"
    assert image_table(main)[path] == BASE

    code = cache_bytes(reader, members, forks, BASE, 0x17000, 5)
    assert hashlib.sha256(code).hexdigest() == "d303c0d45bc28e907afb00c9e7f5456aa6279155b481051a2415266e3868604a"
    offset = cache_bytes(reader, members, forks, IVAR, 4, 1)
    assert offset == struct.pack("<I", 8)
    return code, offset


def metadata(code, offset, reply):
    # Validate the complete fixture before presenting it to the framework.
    expected = bytearray(0xa68)
    struct.pack_into("<Q", expected, 0, ADDRESS)
    struct.pack_into("<7I", expected, 0x18, 0x103, LENGTH, FB_WIDTH, FB_HEIGHT, PITCH, 0, BGRA)
    struct.pack_into("<HBB", expected, 0x40, 4, 1, 1)
    assert reply == expected
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(BASE, len(code), UC_PROT_READ | UC_PROT_EXEC)
    cpu.mem_write(BASE, code)
    cpu.mem_map(IVAR & ~4095, 4096, UC_PROT_READ)
    cpu.mem_write(IVAR, offset)
    cpu.mem_map(REPLY, 0x10000)
    cpu.mem_write(REPLY, reply)
    cpu.mem_write(OBJ + 8, struct.pack("<Q", CLIENT))
    cpu.mem_map(0x1a9436000, 4096, UC_PROT_READ | UC_PROT_EXEC)
    calls = []

    def stub(mu, pc, size, label):
        x, y, n = (mu.reg_read(r) for r in REGS[:3])
        if label == "allocate":
            assert x == 0x150
            result = CLIENT
        elif label == "mutex":
            assert (x, y) == (CLIENT + 0x20, 0)
            result = 0
        else:
            assert (x, y, n) == (CLIENT + 0x68, REPLY, 0xe8)
            mu.mem_write(x, bytes(mu.mem_read(y, n)))
            result = x
        calls.append(label)
        mu.reg_write(REGS[0], result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for entry, label in ((0x1a39904b4, "allocate"), (0x1a9436e54, "mutex"), (0x1a39904c0, "copy")):
        cpu.hook_add(UC_HOOK_CODE, stub, label, begin=entry, end=entry)

    def call(entry, arg):
        cpu.reg_write(REGS[0], arg)
        cpu.reg_write(UC_ARM64_REG_SP, REPLY + 0x10000)
        cpu.reg_write(UC_ARM64_REG_LR, STOP)
        cpu.emu_start(BASE + entry, STOP, count=160)
        assert cpu.reg_read(UC_ARM64_REG_PC) == STOP and cpu.reg_read(UC_ARM64_REG_SP) == REPLY + 0x10000
        return cpu.reg_read(REGS[0])

    assert call(0x1bc8, REPLY) == CLIENT
    assert calls == ["allocate", "mutex", "copy"]
    values = {}
    for key, (entry, expected) in GETTERS.items():
        values[key] = call(entry, OBJ)
        assert values[key] == expected, (key, values[key], expected)
    assert bytes(cpu.mem_read(REPLY, len(reply))) == reply
    print("20H392 client setup and 11 IOSurface accessors agree with the packed A8 layout")
    return values


def transfer(kernel, values):
    """Use the values returned by Apple's getters as input to linked ARM64 code."""
    sym = {name: addr - SLIDE for name, addr in read_symbols(kernel)[1].items()}
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    alias, decon, stop = 0x60000000, ARGS + 2048, ARGS + 1024
    source, length = values["base"], values["length"]
    w, h, pitch = values["width"], values["height"], values["stride"]
    cpu.mem_map(source, length, UC_PROT_READ)
    cpu.mem_map(alias, FB_SIZE)
    cpu.mem_write(sym["_a5_fb"], struct.pack("<Q", alias))
    cpu.mem_write(sym["_a5_decon"], struct.pack("<Q", decon))
    cpu.mem_write(alias, b"\xa5" * FB_SIZE)
    # Each input row is distinct. Check against a separately packed output.
    row = bytes(range(256)) * ((pitch + 255) // 256)
    data = bytearray(b"\x5a" * length)
    expected = bytearray(b"\xa5" * FB_SIZE)
    visible = w * values["bytes"]
    for y in range(h):
        pattern = struct.pack("<I", y) + row[:visible - 8] + struct.pack("<I", ~y & 0xffffffff)
        data[y * pitch:y * pitch + visible] = pattern
        expected[y * visible:(y + 1) * visible] = pattern
    cpu.mem_write(source, bytes(data))

    def present(size):
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        for r, v in zip(REGS + (UC_ARM64_REG_X6,), (source, size, pitch, 0, 0, w, h)):
            cpu.reg_write(r, v)
        cpu.emu_start(sym["_a8_scanout_present"], stop, count=25_000_000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        return cpu.reg_read(REGS[0])

    assert present((h - 1) * pitch + visible - 1) == 0
    assert cpu.mem_read(alias, FB_SIZE) == b"\xa5" * FB_SIZE
    assert cpu.mem_read(decon + 0x60, 4) == bytes(4)
    assert present(length) == 1
    assert cpu.mem_read(alias, FB_SIZE) == expected
    assert cpu.mem_read(decon + 0x60, 4) == struct.pack("<I", 0x8000000f)
    print(f"Emulated A8 scanout matched {w*h:,} pixels, {pitch} to {visible} bytes per row, tail intact")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("record", type=Path)
    args = parser.parse_args()
    if not __debug__ or not args.reference.is_file() or args.reference.stat().st_size != 16 << 30:
        parser.error("enable assertions and supply the local 16 GiB 20H392 HFSX image")
    if not args.record.is_file() or args.record.stat().st_size != 0xa68:
        parser.error("expected one 2664-byte layout from test_jackpotlte_surface.c")
    kernel = args.kernel.read_bytes()
    with args.reference.open("rb") as image:
        code, offset = framework(Catalog(kernel, image))
    transfer(kernel, metadata(code, offset, args.record.read_bytes()))


if __name__ == "__main__":
    main()
