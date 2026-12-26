#!/usr/bin/env python3
"""Exercise the linked root dispatch, loader and syscall markers from CI #71–73.

Instruction indices and live registers are specific to these exact kernels.
Only the named fragments run. No actual loader, syscall or device I/O.
"""
import argparse
import hashlib
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm

from check_jackpotlte_console import ARGS, TOP, SLIDE, machine, read_symbols, parse_macho

KERNEL71 = "94ff1eedd0a4f2d7b5136da5eb98daa95723dcc0fdd7c149d65b588fbbc4c9c5"
KERNEL72 = "585689e2859bb470c39f82891fc1c57dbec2511a348f9f35315e84e8725432fc"
KERNEL73 = "55f96e0f7498268c5dca728686d7fd6143a9b37fc3e4408af833c094282b6907"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    data = args.kernel.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest not in (KERNEL71, KERNEL72, KERNEL73):
        parser.error("requires the exact CI #71, #72 or #73 kernel")
    symbols = {k: v - SLIDE for k, v in read_symbols(data)[1].items()}
    segments = parse_macho(data)["segments"]
    marks = []
    pid, ppid = 1, 0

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
            result = pid
        elif name == "_proc_ppid":
            result = ppid
        elif name == "_VFS_MOUNT":
            assert (a, b) == (ARGS, ARGS + 512)
            assert cpu.reg_read(arm.UC_ARM64_REG_X2) == ARGS + 768
            assert cpu.reg_read(arm.UC_ARM64_REG_X3) == ARGS + 1024
            mounts.append(len(marks))
            result = error
        elif name == "_load_dylinker":
            assert marks == [(297, b"iOS PID 1 load_dylinker entered")]
            result = error
        cpu.reg_write(arm.UC_ARM64_REG_X0, result)
        cpu.reg_write(arm.UC_ARM64_REG_PC, cpu.reg_read(arm.UC_ARM64_REG_LR))

    def fresh():
        cpu = machine(data, segments)
        for name in ("_sweet_early_mark", "_PE_parse_boot_argn", "_proc_pid", "_load_dylinker", "_VFS_MOUNT"):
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

    if digest in (KERNEL72, KERNEL73):
        # Enter after the compiler reduced !(flags & MNT_UPDATE) to bit 0.
        mu = fresh()
        for rd, update, root, want in (
                (b"a8file", True, True, True), (b"a8hfsx", True, True, True),
                (b"a8file", False, True, True), (b"a8file", True, False, True),
                (b"a8file", True, True, False)):
            traced = rd == b"a8file" and update and root and want
            for error, label in ((0, b"returned OK"), (16, b"EBUSY"), (22, b"EINVAL"),
                                 (28, b"ENOSPC"), (30, b"EROFS"), (5, b"other error")):
                marks.clear()
                mounts = []
                mu.reg_write(arm.UC_ARM64_REG_X19, ARGS)
                mu.reg_write(arm.UC_ARM64_REG_X24, ARGS + 512)
                mu.reg_write(arm.UC_ARM64_REG_X21, ARGS + 1024)
                mu.reg_write(arm.UC_ARM64_REG_X28, int(not update))
                mu.mem_write(TOP - 1024 + 0x40, struct.pack("<Q", ARGS + 768))
                mu.mem_write(ARGS + 0x70, struct.pack("<II", root * 0x4000, want * 0x4000000))
                run("_mount_common", 812, 1125 if traced else 415)
                assert mounts == [int(traced)]
                assert mu.reg_read(arm.UC_ARM64_REG_X27) == error
                assert marks == ([(308, b"root read-write remount entered"),
                                  (309, b"root remount " + label)] if traced else [])
        print("308/309 remount filters, VFS arguments and results OK")

    if digest == KERNEL73:
        mu = fresh()
        ppid_fn = symbols["_proc_ppid"]
        mu.hook_add(UC_HOOK_CODE, hook, "_proc_ppid", begin=ppid_fn, end=ppid_fn)
        # End each fragment at its call or immediately after its trace.
        # Inject return codes at the caller, without invoking the services.
        for rd, pid, ppid, start, traced in (
                (b"a8file", 1, 0, 377, True), (b"a8hfsx", 2, 1, 124, True),
                (b"md0", 1, 0, 137, False), (b"a8file", 2, 1, 124, False),
                (b"a8hfsx", 2, 3, 137, False), (b"a8hfsx", 1, 0, 137, False)):
            for error in (0, 2, 13, 5):
                marks.clear()
                mu.reg_write(arm.UC_ARM64_REG_X19, ARGS)
                mu.reg_write(arm.UC_ARM64_REG_X20, ARGS + 2048)
                run("___mac_execve", 94, start)
                assert mu.reg_read(arm.UC_ARM64_REG_X0) == ARGS
                for stage, first, stop, prefix in (
                        (310, start + 1, 144, b"v44 activation"),
                        (311, 287, 301, b"process_signature"),
                        (312, 176, 190, b"proc_transstart")):
                    marks.clear()
                    mu.reg_write(arm.UC_ARM64_REG_X0, error)
                    run("___mac_execve", first, stop)
                    assert mu.reg_read(arm.UC_ARM64_REG_X24) == error
                    assert mu.reg_read(arm.UC_ARM64_REG_X26) == int(traced)
                    label = {0: b"returned zero", 13: b"EACCES"}.get(error, b"other error")
                    if stage == 310 and error == 2:
                        label = b"ENOENT"
                    assert marks == ([(stage, prefix + b" " + label)] if traced else [])
        print("310-312 exec trace filters and preserved errno OK")


if __name__ == "__main__":
    main()
