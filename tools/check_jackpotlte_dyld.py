#!/usr/bin/env python3
"""Run local 20H392 dyld through its first BSD syscall under Unicorn.

Use pinned files and a synthetic exec stack, slide and zero-filled commpage.
Stop at the trap. No syscall, shared cache, XNU or phone is involved.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_INTR, UC_MODE_ARM, UC_PROT_READ
from unicorn.arm64_const import (
    UC_ARM64_REG_SP, UC_ARM64_REG_PC, UC_ARM64_REG_X0, UC_ARM64_REG_X1,
    UC_ARM64_REG_X2, UC_ARM64_REG_X16,
)

from inspect_jackpotlte_hfsx import IOS16_FILES, require


def map_image(cpu, data, slide):
    commands, length = struct.unpack_from("<II", data, 16)
    pos, entry, const = 32, None, None
    for _ in range(commands):
        cmd, size = struct.unpack_from("<II", data, pos)
        if cmd == 0x19:  # LC_SEGMENT_64
            addr, n, off, count, _, prot = struct.unpack_from("<4QII", data, pos + 24)
            if prot:
                cpu.mem_map(addr + slide, n, prot)
                cpu.mem_write(addr + slide, data[off:off + count])
            if data[pos+8:pos+24].rstrip(b"\0") == b"__DATA_CONST":
                const = addr + slide, n
        elif cmd == 5:  # LC_UNIXTHREAD, ARM_THREAD_STATE64
            require(struct.unpack_from("<II", data, pos + 8) == (6, 68), "bad thread state")
            pc, = struct.unpack_from("<Q", data, pos + 16 + 32 * 8)
            entry = pc + slide
        pos += size
    require(pos == 32 + length and const, "invalid load commands")
    return entry, const


def check(images, slide, executable):
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    map_image(cpu, images["/sbin/a8launchd"], 0)
    start, const = map_image(cpu, images["/usr/lib/dyld"], slide)
    require(start is not None, "missing dyld entry")
    top = 0x166000000
    cpu.mem_map(top - 0x100000, 0x100000, 3)
    cpu.mem_map(0xfffffc000, 16384, UC_PROT_READ)
    at = top - 4096

    def string(value):
        nonlocal at
        ptr = at
        cpu.mem_write(ptr, value + b"\0")
        at += len(value) + 1
        return ptr

    # Main image header, argc, argv, empty environment and sample Apple strings.
    stack = [0x100000000, 1, string(executable), 0, 0,
             string(b"executable_path=" + executable), string(b"stack_guard=0x12345678"),
             string(b"malloc_entropy=0x3456,0x1234"), 0]
    sp = top - 0x2008
    cpu.mem_write(sp, struct.pack(f"<{len(stack)}Q", *stack))
    cpu.reg_write(UC_ARM64_REG_SP, sp)
    traps = []

    def trap(mu, interrupt, _):
        args = tuple(mu.reg_read(r) for r in (UC_ARM64_REG_X16, UC_ARM64_REG_X0,
                                              UC_ARM64_REG_X1, UC_ARM64_REG_X2))
        traps.append((interrupt, *args))
        mu.emu_stop()

    cpu.hook_add(UC_HOOK_INTR, trap)
    cpu.emu_start(start, 0, count=1000000)
    require(traps == [(2, 74, *const, UC_PROT_READ)], f"unexpected trap {traps}")
    print(f"{executable.decode()} dyld slide {slide:#x}, entry +{start-slide:#x}, "
          f"mprotect(__DATA_CONST, read) at +{cpu.reg_read(UC_ARM64_REG_PC)-slide-4:#x}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ios_bin", type=Path, help="directory containing launchd and dyld")
    args = parser.parse_args()
    images = {}
    for path, (size, sha) in IOS16_FILES.items():
        source = args.ios_bin / ("dyld" if path == "/usr/lib/dyld" else "launchd")
        require(source.is_file() and source.stat().st_size == size, f"bad size for {path}")
        data = source.read_bytes()
        require(hashlib.sha256(data).hexdigest() == sha, f"wrong 20H392 binary for {path}")
        images[path] = data
    for slide in (0x140000000, 0x151238000):
        for executable in (b"/sbin/a8launchd", b"/sbin/launchd"):
            check(images, slide, executable)


if __name__ == "__main__":
    main()
