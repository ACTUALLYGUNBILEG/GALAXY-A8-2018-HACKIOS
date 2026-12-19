#!/usr/bin/env python3
"""Exercise the linked MockFS probe and lookup with simulated XNU services.

Stops after device recognition, before allocating the mount. Tests component
lookup separately against the A8 DEVELOPMENT arm64 vnode layout.
"""
import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
    UC_ARM64_REG_X4, UC_ARM64_REG_SP, UC_ARM64_REG_LR, UC_ARM64_REG_PC,
)

from check_jackpotlte_console import ARGS, PATH, SLIDE, TOP, machine, read_symbols
from check_jackpotlte_target import CONTROL, check_control
from mkpayload_jackpotlte import parse_macho


def exercise(kernel, diag):
    check_control(diag)
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    symbols = {name: addr - SLIDE for name, addr in read_symbols(kernel)[1].items()}
    stop, dev, buf = ARGS + 2048, ARGS + 64, ARGS + 384
    parent, component, output = ARGS + 768, ARGS + 1024, ARGS + 1152
    directory, devdir, program = ARGS + 1280, ARGS + 1344, ARGS + 1408
    calls = []

    def hook(mu, address, size, name):
        a, b, c, d, e = (mu.reg_read(reg) for reg in (UC_ARM64_REG_X0, UC_ARM64_REG_X1,
                         UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4))
        calls.append(name)
        result = 0
        if name == "_buf_meta_bread":
            assert (a, b, c, d) == (dev, 0, 512, 0)
            mu.mem_write(e, struct.pack("<Q", buf))
            result = io_error
        elif name == "_buf_dataptr":
            assert a == buf
            result = PATH
        elif name in ("_buf_markinvalid", "_buf_brelse"):
            assert a == buf
        elif name == "_kalloc_type_impl_internal":
            mu.emu_stop()
            return
        elif name == "_mockfs_fsnode_vnode":
            assert a in (directory, devdir, program) and b == output
            mu.mem_write(b, struct.pack("<Q", a))
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_buf_meta_bread", "_buf_dataptr", "_buf_markinvalid", "_buf_brelse",
                 "_kalloc_type_impl_internal", "_mockfs_fsnode_vnode"):
        cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])

    def run(symbol):
        calls.clear()
        cpu.reg_write(UC_ARM64_REG_X0, ARGS)
        cpu.reg_write(UC_ARM64_REG_X1, dev)
        cpu.reg_write(UC_ARM64_REG_X2, 0)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.emu_start(symbols[symbol], stop, count=1500)
        return cpu.reg_read(UC_ARM64_REG_PC), cpu.reg_read(UC_ARM64_REG_X0)

    for data, io_error, expected in ((diag[:512], 0, 0), (bytes(512), 0, 22),
                                     (b"ANDROID!" + bytes(504), 0, 22), (diag[:512], 5, 5)):
        cpu.mem_write(PATH, data)
        pc, result = run("_mockfs_mountroot")
        sequence = ["_buf_meta_bread"] + ([] if io_error else ["_buf_dataptr"])
        sequence.extend(["_buf_markinvalid", "_buf_brelse"])
        if expected:
            assert (pc, result) == (stop, expected)
        else:
            sequence.append("_kalloc_type_impl_internal")
            assert pc == symbols[sequence[-1]]
        assert calls == sequence, calls
    print("MockFS sector probe accepted PID 1 and rejected blank, BOOT and I/O error")

    cpu.mem_write(ARGS, struct.pack("<4Q", 0, parent, output, component))
    cpu.mem_write(parent + 0xe0, struct.pack("<Q", directory))  # v_data
    cpu.mem_write(directory + 40, struct.pack("<QQ", devdir, program))
    cpu.mem_write(devdir + 8, b"\x01")
    cpu.mem_write(program + 8, b"\x02")
    for name, target in ((b"sbin", directory), (b"dev", devdir), (b"launchd", program),
                         (b"Launchd", 0), (b"launchd.extra", 0), (b"launch", 0), (b"bin", 0)):
        cpu.mem_write(component + 40, struct.pack("<QI", PATH, len(name)))
        cpu.mem_write(output, bytes(8))
        cpu.mem_write(PATH, name + b"/rest\0")
        pc, result = run("_mockfs_lookup")
        assert (pc, result) == (stop, 0 if target else 2), (name, pc, result)
        assert cpu.mem_read(output, 8) == struct.pack("<Q", target)
        assert cpu.mem_read(PATH, len(name) + 6) == name + b"/rest\0"
        assert calls == (["_mockfs_fsnode_vnode"] if target else [])
    print("Linked MockFS lookup passed seven component and case checks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("diagnostic", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    kernel = args.kernel.read_bytes()
    if CONTROL not in kernel:
        parser.error("expected the iPhoneOS md0 kernel")
    exercise(kernel, args.diagnostic.read_bytes())
