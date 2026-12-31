#!/usr/bin/env python3
"""Exercise the v65 A8 dyld page checks and bounded trap trace in the linked kernel.

Unicorn executes the compiled functions with synthetic VM, identity, stack
and console services. Only the private, verified pair supplies page bytes.
"""
import argparse
from pathlib import Path
import struct
import zlib

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_LR,
    UC_ARM64_REG_PC, UC_ARM64_REG_SP,
)

from check_jackpotlte_console import ARGS, SLIDE, TOP, machine, read_symbols
from jackpotlte_pair import DYLD_OFFSET, make_pair
from mkpayload_jackpotlte import parse_macho


def exercise(kernel, directory, shift=12):
    image = make_pair(directory)[DYLD_OFFSET:]
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    symbols = {k: v - SLIDE for k, v in read_symbols(kernel)[1].items()}
    cpu.mem_write(symbols["_PAGE_SHIFT_CONST"], struct.pack("<I", shift))
    page = 1 << shift
    base, sp = 0x140000000, 0x160000000
    thread, state, vm, task = ARGS, ARGS + 2048, ARGS + 3400, ARGS + 3600
    stop = ARGS + 4000
    cpu.mem_write(thread + 0x490, struct.pack("<Q", vm))
    events, pages, reads, frames = [], [], [], {}
    pid = 1
    fault = error = flip = -1

    def service(mu, addr, size, name):
        a, b, c = [mu.reg_read(r) for r in (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2)]
        result = 0
        if name == "_sweet_early_mark":
            label, end, _ = bytes(mu.mem_read(b, 44)).partition(b"\0")
            assert end and len(label) <= 42
            events.append((a, label.decode("ascii")))
        elif name == "_vm_fault$XNU_INTERNAL":
            assert a == vm
            pages.append((b - base, c))
            result = int(b - base == fault)
        elif name == "_copyin":
            reads.append(a)
            if a >= sp:
                assert sp <= a <= sp + 0x3ff0 and c == 16
                if a in frames:
                    mu.mem_write(b, struct.pack("<QQ", *frames[a]))
                else:
                    result = 14
            else:
                pos = a - base
                assert c == 256 and 0x80000 <= pos <= 0x94000 - c
                data = bytearray(image[pos:pos + c])
                if pos == flip:
                    data[0] ^= 1
                if pos == error:
                    result = 14
                else:
                    mu.mem_write(b, bytes(data))
        else:
            if name == "_task_pid":
                assert a == task
            result = {"_current_thread": thread, "_current_map": vm,
                      "_current_task": task, "_task_pid": pid}[name]
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_sweet_early_mark", "_vm_fault$XNU_INTERNAL", "_copyin", "_current_thread",
                 "_current_map", "_current_task", "_task_pid"):
        if name in symbols:
            cpu.hook_add(UC_HOOK_CODE, service, name, begin=symbols[name], end=symbols[name])

    def run(name, x0, x1=0):
        cpu.reg_write(UC_ARM64_REG_X0, x0)
        cpu.reg_write(UC_ARM64_REG_X1, x1 & 0xffffffff)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.emu_start(symbols[name], stop, count=8000000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP

    run("_a8_prefault_dyld", base)
    assert pages == [(i, 3 if i < 0x90000 else 1) for i in range(0x80000, 0x94000, page)], pages
    assert reads == list(range(base + 0x80000, base + 0x94000, 256))
    assert events == [(517, "v65 dyld fixup pages OK")], events
    events.clear()
    fault, error, flip = 0x81000 if shift == 12 else 0x80000, 0x8c200, 0x90000
    changed = bytearray(image[flip:flip + 0x4000])
    changed[0] ^= 1
    run("_a8_prefault_dyld", base)
    assert events == [(516, f"v65 page CRC {zlib.crc32(changed):016x}"),
                      (518, "v65 failed<<8 | mismatch 0000000000000910")], events
    print(f"Linked dyld check passed for {0x14000 // page} x {page} bytes, permissions, CRC, VM and copyin errors")

    cpu.mem_write(state, struct.pack("<IIQQQ", 21, 68, 0x103, sp, 0x44000))
    cpu.mem_write(state + 0xf0, struct.pack("<QQQQ", sp + 112, 0, sp, base + 0x11990))
    original = cpu.mem_read(state, 304)
    events.clear()
    reads.clear()
    run("_a8_pid1_call", state, -10)
    assert not events and not reads
    run("_a8_pid1_entry", base + 0x151b0, 0x100000000)
    events.clear()
    pid = 2
    run("_a8_pid1_call", state, -10)
    assert not events and not reads
    pid = 1
    frames[sp + 112] = (sp + 128, base + 0x62cf8)
    frames[sp + 128] = (sp + 128, base + 0x5bdc4)
    run("_a8_pid1_call", state, -10)
    assert events == [
        (519, "v65 x16 00000000fffffff6"), (527, "v65 task name 0000000000000103"),
        (528, "v65 alloc size 0000000000044000"), (529, "v65 TLS base 0000000000000000"),
        (530, "v65 caller offset 0000000000062cf8"), (531, "v65 caller offset 000000000005bdc4")
    ], events
    assert reads == [sp + 112, sp + 128] and cpu.mem_read(state, 304) == original
    events.clear()
    for _ in range(9):
        run("_a8_pid1_call", state, 74)
    assert events == [(i, "v65 x16 000000000000004a") for i in range(520, 527)]
    for fp, pc, expected in ((sp + 1, 0x11990, []), (sp + 0x4000, 0x11990, []),
                             (sp + 112, 0x1234, []), (sp, 0x11990, [sp])):
        cpu.mem_write(state + 0xf0, struct.pack("<QQQQ", fp, 0, sp, base + pc))
        run("_a8_pid1_entry", base + 0x151b0, 0x100000000)
        events.clear()
        reads.clear()
        run("_a8_pid1_call", state, -10)
        assert [i for i, _ in events] == [519, 527, 528, 529] and reads == expected
    print("Linked v65 gated PID 1, bounded eight traps, checked frame bounds and preserved user state")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    kernel = args.kernel.read_bytes()
    exercise(kernel, args.directory)
    if b"v67 VM 16K hardware 4K\0" in kernel:
        exercise(kernel, args.directory, 14)
