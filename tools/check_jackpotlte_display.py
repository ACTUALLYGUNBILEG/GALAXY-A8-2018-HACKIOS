"""Check the A8 BOOT display handoff and run the linked renderer in memory.

Only the PC emulator's RAM stands in for scanout and DECON. No interaction
with a live controller, and no claim of user interface or service startup.
"""
import argparse
from pathlib import Path
import struct
import sys

from unicorn.arm64_const import (UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP,
                                 UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                                 UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X6)
from check_jackpotlte_target import display_driver
from a530n_boot import parse_boot
from check_jackpotlte_console import ARGS, SLIDE, TOP, machine, read_symbols
from mkpayload_jackpotlte import parse_macho, reference_tools_path
from mkadt_jackpotlte import FB_BASE, FB_SIZE, FB_WIDTH, FB_HEIGHT


def check(kernel, tree):
    io, = (node for node in tree.children if node.name == "arm-io")
    display, = (node for node in io.children if node.name == "disp0")
    fb, = (node for node in tree.children if node.name == "a5xelte-fbcon")
    base, capacity = struct.unpack("<QQ", fb.prop("reg"))
    width, height, stride = (int.from_bytes(fb.prop(name), "little")
                             for name in ("width", "height", "stride"))
    assert (base, capacity, width, height, stride) == (FB_BASE, FB_SIZE, FB_WIDTH, FB_HEIGHT, FB_WIDTH * 4)
    assert display.prop("compatible").split(b"\0")[0] == b"samsung,jackpotlte-display"
    assert display.prop("canvas-width") == fb.prop("width")
    assert display.prop("canvas-height") == fb.prop("height")
    visible = height * stride
    assert 0 < visible <= capacity and not base % 4096 and not capacity % 4096
    symbols = {k: v - SLIDE for k, v in read_symbols(kernel)[1].items()}
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    cpu.mem_map(base, capacity)
    sentinel = b"\xa5" * capacity
    cpu.mem_write(base, sentinel)
    decon, stop = ARGS + 2048, ARGS + 1024
    cpu.mem_write(symbols["_a5_fb"], struct.pack("<Q", base))
    cpu.mem_write(symbols["_a5_decon"], struct.pack("<Q", decon))
    cpu.mem_write(decon + 0x70, struct.pack("<I", 0x1290))
    cpu.mem_write(decon + 0x60, struct.pack("<I", 0x40))

    def invoke(fn, *args):
        regs = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
                UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X6)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        for reg, value in zip(regs, args):
            cpu.reg_write(reg, value)
        cpu.emu_start(symbols[fn], stop, count=900000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        return cpu.reg_read(UC_ARM64_REG_X0)

    row, col = height // 32 - 1, width // 16 - 1
    cpu.mem_write(symbols["_a5_row"], struct.pack("<I", row))
    cpu.mem_write(symbols["_a5_col"], struct.pack("<I", col))
    invoke("_sweet_early_putc", ord("A"))
    glyph = cpu.mem_read(symbols["_iso_font"] + ord("A") * 16, 16)
    assert any(glyph)
    expected = bytearray(sentinel)
    for y in range(32):
        pos = (row * 32 + y) * stride + col * 64
        for x in range(16):
            pixel = 0xffffffff if glyph[y // 2] & (1 << (x // 2)) else 0xff000000
            struct.pack_into("<I", expected, pos + 4 * x, pixel)
    assert cpu.mem_read(base, capacity) == expected
    invoke("_sweet_early_putc", 10)
    assert cpu.mem_read(symbols["_a5_row"], 4) == bytes(4)
    assert cpu.mem_read(symbols["_a5_col"], 4) == bytes(4)
    assert cpu.mem_read(base, 32 * stride) == b"\0\0\0\xff" * (32 * width)
    cpu.mem_write(ARGS, b"display handoff\0")
    invoke("_sweet_early_mark", 455, ARGS)
    assert cpu.mem_read(decon + 0x70, 4) == struct.pack("<I", 0x1281)
    assert cpu.mem_read(decon + 0x60, 4) == struct.pack("<I", 0x8000004f)
    assert cpu.mem_read(base + 64 * stride, capacity - 64 * stride) == expected[64 * stride:]
    print(f"Linked scanout {width}x{height}, stride {stride}, {visible} of {capacity} bytes at {base:#x}")
    print("Last glyph, wrap, reserved memory and simulated DECON update OK")
    if display_driver(kernel):
        assert any("A8Display" in sym and "present" in sym for sym in symbols)
        assert invoke("_a8_display_status") == 475
        alias, source = 0x60000000, 0x62000000
        cpu.mem_map(alias, capacity)
        cpu.mem_map(source, 0x2000)
        cpu.mem_write(alias, sentinel)
        cpu.mem_write(source, bytes(range(40)))
        cpu.mem_write(decon + 0x60, bytes(4))
        present, last = "_a8_scanout_present", "_a8_scanout_last_row"
        # No IOKit transfers until the bootstrap identity mapping is gone.
        assert invoke(present, source, 40, 20, 0, 0, 3, 2) == 0
        cpu.mem_write(symbols["_a5_fb"], struct.pack("<Q", alias))
        for args in ((source, 31, 20, 0, 0, 3, 2), (source, 40, 20, 1078, 0, 3, 2),
                     (source, 40, 20, 0, 2219, 3, 2), (source, 40, 4, 0, 0, 3, 2),
                     (source, 40, 0xfffffffc, 0, 0, 1, 2), (source, 40, 20, 0, 0, 0, 2),
                     (source + 1, 40, 20, 0, 0, 3, 2), (0, 40, 20, 0, 0, 3, 2)):
            assert invoke(present, *args) == 0, args
        assert invoke(last, source, stride - 4, 0) == 0
        assert cpu.mem_read(decon + 0x60, 4) == bytes(4)
        assert cpu.mem_read(alias, capacity) == sentinel
        assert invoke(present, source, 32, 20, width - 3, height - 2, 3, 2) == 1
        expected = bytearray(sentinel)
        expected[visible - stride - 12:visible - stride] = bytes(range(12))
        expected[visible - 12:visible] = bytes(range(20, 32))
        assert cpu.mem_read(alias, capacity) == expected
        assert cpu.mem_read(decon + 0x60, 4) == struct.pack("<I", 0x8000000f)
        assert invoke(last, source, stride, 0) == 1
        assert cpu.mem_read(source, stride) == expected[visible - stride:visible]
        assert invoke(present, source, stride, stride, 0, height - 1, width, 1) == 1
        assert invoke(last, source, stride, 1) == 1
        cpu.mem_write(source + stride - 1, b"\xff")
        assert invoke(last, source, stride, 1) == 0
        assert cpu.mem_read(alias, capacity) == expected
        print("Linked A8Display transfer, clipping rejection, DECON request and row comparison OK")
    for name in ("IOCoreSurfaceRoot", "AppleCLCD", "IOMobileFramebufferUserClient"):
        present = any(name in sym for sym in symbols)
        print(f"{name} class name in symbol table: {present}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("boot", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    sys.path.insert(0, str(reference_tools_path(None)))
    import adt

    payload = parse_boot(args.boot.read_bytes())["ramdisk"]
    offset, length = struct.unpack_from("<QQ", payload, 32)
    assert 0 < offset < offset + length <= len(payload)
    tree, _ = adt.parse(payload[offset:offset + length])
    check(args.kernel.read_bytes(), tree)


if __name__ == "__main__":
    main()
