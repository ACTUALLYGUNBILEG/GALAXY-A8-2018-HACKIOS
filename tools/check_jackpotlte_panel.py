"""Rehearse the three read-only SM-A530N panel queries in two ARM64 emulators.

Load only pinned, unmodified local 20H392 code. Stop at IOKit scalar calls.
The harness supplies the mutex, connection, IPC and task identity. Use the
linked built-in entitlement provider for denials. Test positive replies with
a separate synthetic authorization fixture, never on the device. No host
system calls or phone I/O are performed on behalf of either guest.
"""
import argparse
import hashlib
from pathlib import Path
import plistlib
import struct

from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE, UC_PROT_READ, UC_PROT_EXEC
from unicorn.arm64_const import (UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP,
                                 UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                                 UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5)

from check_jackpotlte_cache_reads import Catalog, cache_members, image_table
from check_jackpotlte_launch import arm64
from check_jackpotlte_launch_reads import DISPLAY_JOBS, paths
from check_jackpotlte_console import ARGS, SLIDE, TOP, machine, parse_macho, read_symbols
from check_jackpotlte_target import DISPLAY_ENTITLEMENT, display_client

FB = "/System/Library/PrivateFrameworks/IOMobileFramebuffer.framework/IOMobileFramebuffer"
IOKIT = "/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit"
BASE = 0x1af222000
SCALAR_CALL = 0x1afb974c8
SCALAR_ENTRY = 0x18e551b74
LOCK, UNLOCK = BASE + 0xb730, BASE + 0xb73c
RAM, STACK, RESULT, STOP = 0x30000000, 0x30010000, 0x30002000, 0x30003000
REGS = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
        UC_ARM64_REG_X4, UC_ARM64_REG_X5)
EXPECTED = {7: (1,), 8: (1080, 2220), 18: (1,)}
BAD_ARGUMENT, UNSUPPORTED = 0xe00002c2, 0xe00002c7


def check_backboardd(reader):
    """Check declared metadata only. Actual task authorization requires the OS."""
    _, program = paths(reader)
    blob = arm64(program(DISPLAY_JOBS["com.apple.backboardd"])[3])
    assert hashlib.sha256(blob).hexdigest() == "7aa6f8bf5ea2c3634fb8c8916a4e9c3c84508de78eccf57ca65c1ae4f676267c"
    ncmds, total = struct.unpack_from("<II", blob, 16)
    cursor = 32
    flags = []
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", blob, cursor)
        assert size >= 8 and cursor + size <= 32 + total <= len(blob)
        if cmd == 0x1d:  # LC_CODE_SIGNATURE
            assert size == 16
            offset, length = struct.unpack_from("<II", blob, cursor + 8)
            sig = blob[offset:offset + length]
            magic, end, entries = struct.unpack_from(">III", sig)
            assert magic == 0xfade0cc0 and 12 + entries * 8 <= end <= len(sig) == length
            for i in range(entries):
                slot, pos = struct.unpack_from(">II", sig, 12 + i * 8)
                if slot == 5:  # XML entitlements
                    assert 12 + entries * 8 <= pos <= end - 8
                    tag, span = struct.unpack_from(">II", sig, pos)
                    assert tag == 0xfade7171 and 8 <= span <= end - pos
                    flags.append(plistlib.loads(sig[pos + 8:pos + span])[DISPLAY_ENTITLEMENT.decode()])
        cursor += size
    assert cursor == 32 + total and len(flags) == 1 and flags[0] is True
    print("20H392 backboardd declares the display entitlement in its XML metadata")


def cache_bytes(reader, members, forks, addr, length, protection):
    """Read one range from a unique cache mapping with the requested permissions."""
    matches = []
    for i, (_, header, _) in enumerate(members):
        off, count = struct.unpack_from("<II", header, 16)
        assert count and off + 32 * count <= len(header)
        for n in range(count):
            va, span, pos, _, prot = struct.unpack_from("<QQQII", header, off + 32 * n)
            if va <= addr < addr + length <= va + span and prot & protection == protection:
                matches.append((forks[i], pos + addr - va))
    (fork, offset), = matches
    data = reader.read(fork, offset, length)
    assert len(data) == length
    return data


def framework(reader):
    main, members, forks = cache_members(reader)
    images = image_table(main)
    assert images[FB] == BASE and images[IOKIT] + 0x1b74 == SCALAR_ENTRY

    def executable(addr, length, digest):
        data = cache_bytes(reader, members, forks, addr, length, 5)
        assert hashlib.sha256(data).hexdigest() == digest
        return data

    # Pinned 20H392 routines for the hardware backend, plus the branch
    # island targeting IOKit's _IOConnectCallScalarMethod export.
    code = executable(BASE, 0xd000, "f017ff1f03fc8437a670b3c8472a7e1938ac64d4c4af7e3c500a44ff9f575056")
    jump = executable(SCALAR_CALL, 12, "c8550121bd5cdbde6078bb2a5d5748351c3d4000f023e5c501a73c172a6856ce")
    assert b"IOMobileFramebuffer\0" in code and b"display-subsystem\0" in code
    return code, jump


def replies(kernel):
    """Exercise the compiled query handler, including argument rejection."""
    assert display_client(kernel)
    symbols = read_symbols(kernel)[1]
    query, = (addr - SLIDE for name, addr in symbols.items()
              if "IOMobileFramebufferUserClient5queryE" in name and name.startswith("__ZN"))
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    output, stop = ARGS + 512, ARGS + 1024

    # Relocate the static dispatch table in the emulated copy, as the
    # kernel is mapped at a reduced VA here. Keep checks and handler intact.
    def address(part):
        value, = (addr - SLIDE for name, addr in symbols.items() if part in name)
        return value

    state = address("16a8_display_state")
    external = address("__ZN29IOMobileFramebufferUserClient14externalMethod")
    table = address("IOMobileFramebufferUserClient14externalMethodEjP31IOExternalMethodArgumentsOpaqueE7methods")
    for idx in range(2):
        entry = table + 40 * idx
        fn, ni, bi, no, bo, async_ok, key = struct.unpack("<Q4IB7xQ", cpu.mem_read(entry, 40))
        assert fn - SLIDE == query and (ni, bi, no, bo, async_ok) == (0, 0, idx + 1, 0, 0)
        assert cpu.mem_read(key - SLIDE, len(DISPLAY_ENTITLEMENT) + 1) == DISPLAY_ENTITLEMENT + b"\0"
        cpu.mem_write(entry, struct.pack("<Q", fn - SLIDE))
        cpu.mem_write(entry + 32, struct.pack("<Q", key - SLIDE))

    client = ARGS + 1536
    # Model early registration using the linked OSEntitlements callback.
    # Only the emulated address space has a reduced VA.
    provider = symbols["_sweet_amfi"] - SLIDE
    boolean = symbols["_sweet_amfi_query_boolean_with_proc"] - SLIDE
    fn, = struct.unpack("<Q", cpu.mem_read(provider + 0x1b0, 8))
    assert fn == boolean + SLIDE
    cpu.mem_write(provider + 0x1b0, struct.pack("<Q", boolean))
    cpu.mem_write(symbols["_amfi"] - SLIDE, struct.pack("<Q", provider))
    task, process = ARGS + 2400, ARGS + 3000
    checks = []
    authorized = False

    def stub(mu, addr, size, key):
        if key == "inactive":
            assert mu.reg_read(REGS[0]) == client
            result = 0
        elif key == "task":
            result = task
        elif key == "process":
            assert mu.reg_read(REGS[0]) == task
            result = process
        elif key == "provider":
            assert not authorized and mu.reg_read(REGS[0]) == process
            assert mu.mem_read(mu.reg_read(REGS[1]), len(DISPLAY_ENTITLEMENT) + 1) == DISPLAY_ENTITLEMENT + b"\0"
            checks.append(False)
            return  # Run the real KERN_DENIED path.
        else:
            assert key == "authorization"
            assert mu.mem_read(mu.reg_read(REGS[0]), len(DISPLAY_ENTITLEMENT) + 1) == DISPLAY_ENTITLEMENT + b"\0"
            if not authorized:
                return
            checks.append(True)
            result = 1  # Positive protocol fixture only.
        mu.reg_write(REGS[0], result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name, label in (("__ZNK9IOService10isInactiveEv", "inactive"),
                        ("_current_task", "task"), ("_get_bsdtask_info", "process"),
                        ("_sweet_amfi_query_boolean_with_proc", "provider"),
                        ("_IOCurrentTaskHasEntitlement", "authorization")):
        addr = symbols[name] - SLIDE
        cpu.hook_add(UC_HOOK_CODE, stub, label, begin=addr, end=addr)

    def call(selector, count, *, invalid=0, null=False, error=0, direct=False, allow=True, ready=True):
        nonlocal authorized
        authorized = allow
        checks.clear()
        cpu.mem_write(state, struct.pack("<I", 471 if ready else 475))
        # XNU 8796 IOExternalMethodArguments, arm64.
        args = bytearray(256)
        struct.pack_into("<II", args, 0, 2, selector)
        struct.pack_into("<QI", args, 72, 0 if null else output, count)
        if invalid:
            args[invalid] = 1
        cpu.mem_write(ARGS, bytes(args))
        cpu.mem_write(output - 8, b"\xa5" * 40)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        for reg, val in zip(REGS, (0, 0, ARGS) if direct else (client, selector, ARGS)):
            cpu.reg_write(reg, val)
        cpu.emu_start(query if direct else external, stop, count=600)
        if not direct and error in (0, 0xe00002c1):
            assert checks == [allow]
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        status = cpu.reg_read(REGS[0]) & 0xffffffff
        assert status == error, (selector, count, invalid, hex(status))
        assert struct.unpack("<I", cpu.mem_read(ARGS + 80, 4))[0] == count
        expected = b"" if error else struct.pack(f"<{count}Q", *EXPECTED[selector])
        after = bytes(cpu.mem_read(output - 8, 40))
        assert after == b"\xa5" * 8 + expected + b"\xa5" * (32 - len(expected))
        return status, after[8:8 + len(expected)]

    for selector, values in EXPECTED.items():
        count = len(values)
        for n in (0, 1, 2, 3, 16):
            if n != count:
                call(selector, n, error=BAD_ARGUMENT)
        call(selector, count, null=True, error=BAD_ARGUMENT)
        for offset in (8, 40, 56, 64, 96, 104, 120):
            # Exercise descriptor rejection directly, avoiding artificial
            # descriptor objects in the generic IOKit length checks.
            call(selector, count, invalid=offset, direct=offset in (64, 104), error=BAD_ARGUMENT)
        call(selector, count, allow=False, error=0xe00002c1)
        call(selector, count, ready=False, error=0xe00002d8)
    for selector in (0, 3, 4, 5, 6, 28, 72, 0xffffffff):
        call(selector, 1, error=UNSUPPORTED)
    print("Linked dispatch rejected bad arguments, unsupported selectors, offline state and missing entitlement")
    return call


def run(code, jump, reply, *, denied=False):
    for selector, start in ((7, 0x6134), (8, 0x28a0), (18, 0x841c)):
        cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        for addr, data in ((BASE, code), (SCALAR_CALL, jump)):
            cpu.mem_map(addr & ~4095, (len(data) + 4095) & ~4095, UC_PROT_READ | UC_PROT_EXEC)
            cpu.mem_write(addr, data)
        cpu.mem_map(SCALAR_ENTRY & ~4095, 4096, UC_PROT_READ | UC_PROT_EXEC)
        cpu.mem_map(RAM, STACK - RAM)
        cpu.mem_map(0x1dac9a000, 4096, UC_PROT_READ)
        cpu.mem_write(0x1dac9a0d8, struct.pack("<Q", RAM + 0x1800))
        cpu.mem_write(RAM + 0x1800, b"canary!!")
        cpu.mem_write(RAM + 0x14, struct.pack("<I", 0x103))
        cpu.mem_write(RAM + 0x65c, b"\xff" * 4)
        cpu.reg_write(REGS[0], RAM)
        cpu.reg_write(REGS[1], RESULT)
        cpu.reg_write(UC_ARM64_REG_SP, STACK)
        cpu.reg_write(UC_ARM64_REG_LR, STOP)
        pc = BASE + start

        def until(target):
            nonlocal pc
            cpu.emu_start(pc, target, count=180)
            assert cpu.reg_read(UC_ARM64_REG_PC) == target
            pc = cpu.reg_read(UC_ARM64_REG_LR)

        until(LOCK)
        assert cpu.reg_read(REGS[0]) == RAM + 0x618
        cpu.reg_write(REGS[0], 0)
        until(SCALAR_ENTRY)
        conn, sel, inputs, n, output, count_ptr = (cpu.reg_read(reg) for reg in REGS)
        assert (conn, sel, inputs, n) == (0x103, selector, 0, 0)
        assert STACK - 0x60 <= count_ptr <= STACK - 4
        count, = struct.unpack("<I", cpu.mem_read(count_ptr, 4))
        assert count == len(EXPECTED[selector]) and STACK - 0x60 <= output <= STACK - count * 8
        error = 0xe00002c1 if denied else 0
        status, data = reply(selector, count, error=error, allow=not denied)
        if data:
            cpu.mem_write(output, data)
        cpu.reg_write(REGS[0], status)
        until(UNLOCK)
        assert cpu.reg_read(REGS[0]) == RAM + 0x618
        cpu.reg_write(REGS[0], 0)
        until(STOP)
        assert cpu.reg_read(UC_ARM64_REG_SP) == STACK and cpu.reg_read(REGS[0]) == error
        fmt = "<dd" if selector == 8 else "<I"
        result = struct.unpack(fmt, cpu.mem_read(RESULT, struct.calcsize(fmt)))
        if denied:
            assert result == (0,) * count
        else:
            assert result == EXPECTED[selector]
            print(f"20H392 panel query {selector}, {count} output scalars, framework received {result}")
    if denied:
        print("All three framework queries propagated the denial with empty caches")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    if not __debug__ or not args.reference.is_file() or args.reference.stat().st_size != 16 << 30:
        parser.error("enable assertions and supply the local 16 GiB 20H392 HFSX image")
    kernel = args.kernel.read_bytes()
    with args.reference.open("rb") as image:
        reader = Catalog(kernel, image)
        check_backboardd(reader)
        code, jump = framework(reader)
    reply = replies(kernel)
    run(code, jump, reply, denied=True)
    print("Synthetic grant fixture only. This kernel has no provider that grants the entitlement.")
    run(code, jump, reply)
    print("Emulation only. Registry, client open, entitlements, IPC and panel refresh require separate evidence.")


if __name__ == "__main__":
    main()
