#!/usr/bin/env python3
"""Exercise the linked root dispatch, loader and syscall markers from CI #71.

Instruction indices and live registers are specific to this exact kernel.
Only the named fragments run. No actual loader, syscall or device I/O.
"""
import argparse
import hashlib
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm

from check_jackpotlte_console import ARGS, TOP, SLIDE, machine, read_symbols, parse_macho

KERNEL = "94ff1eedd0a4f2d7b5136da5eb98daa95723dcc0fdd7c149d65b588fbbc4c9c5"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    data = args.kernel.read_bytes()
    if hashlib.sha256(data).hexdigest() != KERNEL:
        parser.error("requires the exact CI #71 kernel")
    symbols = {k: v - SLIDE for k, v in read_symbols(data)[1].items()}
    segments = parse_macho(data)["segments"]
    marks = []

    def hook(cpu, addr, size, name):
        a, b = (cpu.reg_read(reg) for reg in (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1))
        result = 0
        if name == "_sweet_early_mark":
            marks.append((a, bytes(cpu.mem_read(b, 64)).split(b"\0")[0]))
        elif name == "_PE_parse_boot_argn":
            assert cpu.mem_read(a, 3) == b"rd\0"
            assert cpu.reg_read(arm.UC_ARM64_REG_X2) == 16
            cpu.mem_write(b, rd + b"\0")
            result = 1
        elif name == "_proc_pid":
            result = 1
        elif name == "_load_dylinker":
            assert marks == [(297, b"iOS PID 1 load_dylinker entered")]
            result = error
        cpu.reg_write(arm.UC_ARM64_REG_X0, result)
        cpu.reg_write(arm.UC_ARM64_REG_PC, cpu.reg_read(arm.UC_ARM64_REG_LR))

    def fresh():
        cpu = machine(data, segments)
        for name in ("_sweet_early_mark", "_PE_parse_boot_argn", "_proc_pid", "_load_dylinker"):
            cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])
        cpu.reg_write(arm.UC_ARM64_REG_SP, TOP - 1024)
        cpu.reg_write(arm.UC_ARM64_REG_X29, TOP - 256)
        return cpu

    def run(symbol, first, end):
        start = symbols[symbol]
        mu.emu_start(start + 4 * first, start + 4 * end, count=3000)
        assert mu.reg_read(arm.UC_ARM64_REG_PC) == start + 4 * end

    mu = fresh()
    for rd, mode in ((b"a8file", 2), (b"a8hfsx", 1), (b"emmcroot0", 0), (b"md0", None)):
        mu.mem_write(ARGS, rd + b"\0")
        mu.reg_write(arm.UC_ARM64_REG_X25, ARGS)
        mu.reg_write(arm.UC_ARM64_REG_X26, 0)
        run("_IOFindBSDRoot", 246, 263 if mode is None else 446)
        if mode is not None:
            assert mu.reg_read(arm.UC_ARM64_REG_X1) == mode
    print("IOFindBSDRoot mode dispatch OK")

    rd = b"a8file"
    for error in (0, 1, 9):
        marks.clear()
        mu.reg_write(arm.UC_ARM64_REG_X26, ARGS)
        run("_parse_machfile", 958, 1052)
        assert [s for s, _ in marks] == [297, 298]
        assert marks[1][1] == (b"iOS PID 1 dyld failed" if error else b"iOS PID 1 dyld mapped")
        assert mu.reg_read(arm.UC_ARM64_REG_X20) == error
    print("297/298 dyld trace and simulated load results OK")

    for rd, process, first in ((b"a8file", b"launchd", 74), (b"a8file", b"launchd", 20),
                               (b"a8file", b"other", 74), (b"a8hfsx", b"launchd", 74)):
        mu = fresh()
        marks.clear()
        mu.mem_write(ARGS + 0x5c0, process + b"\0")
        for code in (first, first, 294, 294, 536, 536, 521, 521):
            mu.reg_write(arm.UC_ARM64_REG_X21, code)
            mu.reg_write(arm.UC_ARM64_REG_X22, ARGS)
            run("_unix_syscall", 152, 298)
        if rd == b"a8file" and process == b"launchd":
            assert [s for s, _ in marks] == [300, 301, 302, 304], marks
            assert (b"mprotect" in marks[0][1]) == (first == 74)
        else:
            assert not marks
    print("300-302/304 process, command, syscall and duplicate handling OK")

    for rd, pid, code in ((b"a8file", 1, 536), (b"a8file", 2, 536),
                          (b"a8file", 1, 294), (b"md0", 1, 536)):
        for error, label in ((0, b"returned OK"), (22, b"EINVAL"), (12, b"ENOMEM"),
                             (5, b"other error")):
            marks.clear()
            mu.reg_write(arm.UC_ARM64_REG_X21, code)
            mu.reg_write(arm.UC_ARM64_REG_X24, pid)
            mu.reg_write(arm.UC_ARM64_REG_X26, error)
            run("_unix_syscall", 340, 374)
            assert mu.reg_read(arm.UC_ARM64_REG_X26) == error
            if rd == b"a8file" and pid == 1 and code == 536:
                assert len(marks) == 1 and marks[0][0] == 303 and marks[0][1].endswith(label)
            else:
                assert not marks
    print("303 simulated cache map return OK")


if __name__ == "__main__":
    main()
