#!/usr/bin/env python3
"""Run the linked ARM64 PID 1 console trace.

Unicorn executes open_nocancel, copyinstr and _bcopyinstr from a development
kernel with a simulated VFS. Exercise the compiled write markers with
simulated writes. Stub process identity, boot arguments, VM validation and the screen.
No phone, real filesystem or kernel boot is involved.
"""
import argparse
from pathlib import Path
import struct

from unicorn import Uc, UcError, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE, UC_ERR_WRITE_UNMAPPED
from unicorn.arm64_const import (
    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
    UC_ARM64_REG_SP, UC_ARM64_REG_PC, UC_ARM64_REG_LR, UC_ARM64_REG_X5,
)

from check_jackpotlte_target import PRIVATE_LABELS, SERVICE_LABELS, IPC_LABELS, DISPLAY_LABELS, MATCH_LABELS, FRAME_LABELS
from mkpayload_jackpotlte import parse_macho
from patch_v10_bootcpu_signal import parse_macho as read_symbols


# Slide kernel addresses into low memory for Unicorn. Leave address 0 unmapped.
SLIDE = 0xfffffff000000000
STACK = 0x30000000
TOP = STACK + 0x10000
ARGS = 0x40000000
PATH = 0x1000005c4
CONSOLE = b"/dev/console\0"


def machine(data, segments):
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    for s in segments:
        if s["name"] not in ("__TEXT", "__TEXT_EXEC", "__DATA", "__DATA_CONST"):
            continue
        addr, off = s["vmaddr"] - SLIDE, s["fileoff"]
        cpu.mem_map(addr, s["vmsize"])
        cpu.mem_write(addr, data[off:off + s["filesize"]])
    cpu.mem_map(STACK, TOP - STACK)
    cpu.mem_map(ARGS, 4096)
    cpu.mem_map(PATH & ~4095, 4096)
    return cpu


def fixture_version(data):
    return b"v41" if b"v41 eMMC PID 1 console open entered\0" in data else b"v40"


def check_renderer(data, symbols, segments):
    """Exercise the linked range check and digit formatting before framebuffer I/O."""
    cpu = machine(data, segments)
    # The compiler inlines the newline, clears the next row and touches DECON.
    fb = 0x50000000
    cpu.mem_map(fb, 10 << 20)
    cpu.mem_write(symbols["_a5_fb"], struct.pack("<Q", fb))
    cpu.mem_write(symbols["_a5_decon"], struct.pack("<Q", ARGS + 2048))
    cpu.mem_write(ARGS, b"test\0")
    stop = ARGS + 1024
    line = bytearray()

    def putc(mu, addr, size, _):
        line.append(mu.reg_read(UC_ARM64_REG_X0) & 255)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    output = symbols["_sweet_early_putc"]
    cpu.hook_add(UC_HOOK_CODE, putc, begin=output, end=output)
    limit = 999 if fixture_version(data) == b"v41" else 271
    for stage in (*range(270, 503), 999, 1000):
        line.clear()
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.reg_write(UC_ARM64_REG_X0, stage)
        cpu.reg_write(UC_ARM64_REG_X1, ARGS)
        cpu.mem_write(symbols["_a5_row"], bytes(4))
        cpu.emu_start(symbols["_sweet_early_mark"], stop, count=60000)
        expected = f"A5 XNU STAGE {stage}: test".encode() if stage <= limit else b""
        assert line.rstrip(b"\n") == expected, (stage, line, expected)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop
        assert cpu.mem_read(symbols["_a5_row"], 4) == struct.pack("<I", int(bool(expected)))
    print(f"Linked renderer OK at 270-502, 999 and 1000, limit {limit}")


def check_exec(data, symbols, segments):
    """Run the compiled execve wrapper with a simulated __mac_execve result."""
    cpu = machine(data, segments)
    stop = ARGS + 1024
    args = struct.pack("<QQQ", PATH, ARGS + 80, ARGS + 96)
    cpu.mem_write(ARGS, args)
    marks, calls = [], []

    def hook(mu, addr, size, _):
        x0, x1, x2 = [mu.reg_read(reg) for reg in (
            UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2)]
        if addr == symbols["_memoryshot"]:
            result = 0
        elif addr == symbols["_proc_pid"]:
            result = pid
        elif addr == symbols["_proc_ppid"]:
            result = ppid
        elif addr == symbols["_PE_parse_boot_argn"]:
            assert mu.mem_read(x0, 3) == b"rd\0" and len(rd) < x2
            mu.mem_write(x1, rd + b"\0")
            result = 1
        elif addr == symbols["___mac_execve"]:
            # __mac_execve marks retval unused. The linked call omits x2.
            assert x0 == ARGS + 64
            assert mu.mem_read(x1, 32) == args + bytes(8)
            calls.append(len(marks))
            result = error
        elif addr == symbols["_sweet_early_mark"]:
            marks.append((x0, bytes(mu.mem_read(x1, 64)).split(b"\0")[0]))
            result = 0
        else:
            return
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, hook)
    outcomes = {0: "returned success", 1: "EPERM", 2: "ENOENT", 8: "ENOEXEC",
                12: "ENOMEM", 13: "EACCES", 85: "EBADEXEC", 86: "EBADARCH", 5: "other error"}
    cases = [(42, 1, b"a8hfsx"), (1, 0, b"a8hfsx"), (42, 3, b"a8hfsx"), (42, 1, b"md0")]
    if b"v42 read-only iOS image selected" in data:
        cases.extend([(1, 0, b"a8file"), (42, 1, b"a8file")])
    pair_kernel = b"v60 md0 launchd and dyld ready\0" in data
    if pair_kernel:
        cases.append((1, 0, b"md0"))
    for pid, ppid, rd in cases:
        cpu.mem_write(PATH, b"/sbin/launchd\0" if pid == 1 else b"/sbin/a8launchd\0")
        trace = pid > 1 and ppid == 1 and rd == b"a8hfsx"
        for error, label in outcomes.items():
            marks.clear()
            calls.clear()
            cpu.reg_write(UC_ARM64_REG_SP, TOP)
            cpu.reg_write(UC_ARM64_REG_X0, ARGS + 64)
            cpu.reg_write(UC_ARM64_REG_X1, ARGS)
            cpu.reg_write(UC_ARM64_REG_X2, ARGS + 128)
            cpu.reg_write(UC_ARM64_REG_LR, stop)
            cpu.emu_start(symbols["_execve"], stop, count=1000)
            assert cpu.reg_read(UC_ARM64_REG_PC) == stop
            assert cpu.reg_read(UC_ARM64_REG_X0) == error and calls == [int(trace)]
            expected = [(282, b"v41 child execve entered"),
                        (285, b"child execve " + label.encode())] if trace else []
            if (rd == b"a8file" or (pair_kernel and rd == b"md0")) and pid == 1:
                detailed = b"v44 activation returned zero\0" in data
                text = label if detailed or error in (0, 2, 8, 12) else "other error"
                expected = [(299, b"iOS PID 1 exec " + text.encode())]
            assert marks == expected, (marks, expected)
    print(f"execve trace OK for {len(outcomes)} outcomes and {len(cases)} process/root combinations")


def check(data, symbols, segments, name, *, path=CONSOLE, rd=b"md0", pid=1,
          fault=False, seen=False, reproduce=False, open_error=0):
    cpu = machine(data, segments)
    cpu.mem_write(PATH, path)
    cpu.mem_write(ARGS, struct.pack("<QQQ", PATH, 2, 0))
    cpu.mem_write(symbols["_open_nocancel.console_seen"], bytes([seen]))
    cpu.reg_write(UC_ARM64_REG_SP, TOP)
    cpu.reg_write(UC_ARM64_REG_X0, ARGS + 64)
    cpu.reg_write(UC_ARM64_REG_X1, ARGS)
    cpu.reg_write(UC_ARM64_REG_X2, ARGS + 128)
    stop = ARGS + 1024
    cpu.reg_write(UC_ARM64_REG_LR, stop)
    copies, markers, opens = [], [], []

    def hook(mu, addr, size, _):
        x0, x1, x2, x3 = [mu.reg_read(reg) for reg in (
            UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3)]
        if addr == symbols["_proc_pid"]:
            result = pid
        elif addr == symbols["_PE_parse_boot_argn"]:
            assert mu.mem_read(x0, 3) == b"rd\0" and len(rd) < x2
            mu.mem_write(x1, rd + b"\0")
            result = 1
        elif addr == symbols["_copyinstr"]:
            assert x0 == PATH and x2 == len(CONSOLE)
            copies.append(x3)
            if not reproduce:
                assert mu.reg_read(UC_ARM64_REG_SP) <= x3 <= TOP - 8 and x3 % 8 == 0
                assert x3 + 8 <= x1 or x3 >= x1 + x2
                # A nonzero sentinel checks that XNU clears the slot even on error.
                mu.mem_write(x3, b"\xff" * 8)
            return
        elif addr == symbols["_copy_validate"]:
            result = 14 if fault else 0
        elif addr in (symbols["_vfs_context_current"], symbols["_vfs_context_proc"]):
            result = ARGS + 64
        elif addr == symbols["_vfs_context_is64bit"]:
            result = 1
        elif addr == symbols["_kalloc_type_impl_internal"]:
            result = ARGS + 2048
        elif addr == symbols["_kfree_type_impl_internal"]:
            assert x1 == ARGS + 2048
            result = 0
        elif addr == symbols["_open1"]:
            assert x2 == 2 and x3 == ARGS + 2048
            opens.append(x0)
            result = open_error
        elif addr == symbols["_sweet_early_mark"]:
            markers.append((x0, bytes(mu.mem_read(x1, 64)).split(b"\0")[0]))
            result = 0
        else:
            return
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, hook)
    try:
        cpu.emu_start(symbols["_open_nocancel"], stop, count=1500)
    except UcError as exc:
        if not reproduce or exc.errno != UC_ERR_WRITE_UNMAPPED:
            raise
        pc = cpu.reg_read(UC_ARM64_REG_PC) + SLIDE
        lr = cpu.reg_read(UC_ARM64_REG_LR) + SLIDE
        assert copies == [0] and not markers
        assert pc == 0xfffffff007a776d8 and lr == 0xfffffff0074a4060
        print(f"v37 reproduced PC={pc:#x} LR={lr:#x} x3=0")
        return
    assert not reproduce, "did not reproduce the photographed v37 abort"
    assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
    assert len(opens) == 1 and cpu.reg_read(UC_ARM64_REG_X0) == open_error
    trace = not seen and pid == 1 and rd in (b"md0", b"a8hfsx")
    assert len(copies) == int(trace)
    if trace:
        length, = struct.unpack("<Q", cpu.mem_read(copies[0], 8))
        assert length == (0 if fault else min(len(path), len(CONSOLE)))
    expected = []
    if trace and not fault and path == CONSOLE:
        version = b"v39" if b"v39 PID 1 console open entered\0" in data else b"v38"
        if rd == b"a8hfsx":
            version = fixture_version(data) + b" eMMC"
        expected = [(244, version + b" PID 1 console open entered"),
                    (245, b"PID 1 console open failed" if open_error else b"PID 1 console open succeeded")]
    assert markers == expected, markers
    print(f"{name} OK, marks={[s for s, _ in markers]}, simulated open returned {open_error}")


def mount_version(data):
    for version, labels in ((b"v56", IPC_LABELS), (b"v55", SERVICE_LABELS)):
        if version + b" a8hx ready for PID 1\0" in data:
            for label in PRIVATE_LABELS.values():
                assert version + label[3:] + b"\0" in data
            for label in labels.values():
                assert label + b"\0" in data
            return version
        assert version + b" creating devfs mountpoint\0" not in data, "incomplete startup probe"
    if b"v54 a8hx ready for PID 1\0" in data:
        for label in PRIVATE_LABELS.values():
            assert label + b"\0" in data
        return b"v54"
    assert b"v54 creating devfs mountpoint\0" not in data, "incomplete v54 probe"
    if b"v53 a8hx ready for PID 1\0" in data:
        for label in (b"dyld read and mmap PASS", b"43 files 51 ranges PASS",
                      b"main cache unmapped and closed", b"36 library headers 38 pages PASS",
                      b"cache munmap EINVAL", b"library count or CRC failed"):
            assert b"v53 " + label + b"\0" in data
        return b"v53"
    assert b"v53 creating devfs mountpoint\0" not in data, "incomplete v53 probe"
    if b"v52 a8hx ready for PID 1\0" in data:
        assert b"v52 dyld read and mmap PASS\0" in data and b"v52 43 files 51 ranges PASS\0" in data
        return b"v52"
    assert b"v52 creating devfs mountpoint\0" not in data, "incomplete v52 probe"
    if b"v51 a8hx ready for PID 1\0" in data:
        assert b"v51 dyld read and mmap PASS\0" in data
        return b"v51"
    assert b"v51 creating devfs mountpoint\0" not in data, "incomplete v51 probe"
    if b"v50 mounted read and UBC PASS\0" in data:
        return b"v50"
    assert b"v50 creating devfs mountpoint\0" not in data, "incomplete v50 probe"
    for version in (b"v49", b"v48"):
        if version + b" mounted file read PASS\0" in data:
            return version
    assert b"v49 creating devfs mountpoint\0" not in data, "incomplete v49 probe"
    return None


def check_writes(data, symbols, segments, outcome, *, short=False, lookup=None, short_lookup=False,
                 fixture=False, child=None, catalog=0, vnode=0, mount=0, policy=379, display=475, matched=False,
                 frame=480, amfi=487):
    """Check the actual on-screen labels, including a wrapped probe result."""
    cpu = machine(data, segments)
    failed = outcome == "OPEN FAIL"
    stage = 266 if failed else 265
    probe = b"eMMC busy" if failed else b"BOOT 4K read-only node ready"
    if fixture:
        stage, probe = 275, fixture_version(data) + b" eMMC HFSX 8 MiB root selected"
    rd = b"a8hfsx" if fixture else b"md0"
    cpu.mem_write(symbols["_emmc_probe_stage"], struct.pack("<I", stage))
    if catalog:
        cpu.mem_write(symbols["_emmc_catalog_stage"], struct.pack("<I", catalog))
    if vnode:
        cpu.mem_write(symbols["_emmc_vnode_stage"], struct.pack("<I", vnode))
    hx = {}
    if mount:
        version = mount_version(data)
        passed = b" mounted read and UBC PASS" if version == b"v50" else b" mounted file read PASS"
        label = version + (passed if mount == 338 else b" unmount failed")
        if version in (b"v51", b"v52", b"v53", b"v54", b"v55", b"v56"):
            if mount == 348:
                label = version + b" a8hx ready for PID 1"
                hx = {b"A8HX 01\n": (349, version + b" PID 1 launchd read PASS"),
                      b"A8HX 02\n": (350, version + b" PID 1 dyld open OK"),
                      b"A8HX 03\n": (351, version + b" PID 1 dyld mapped read-only"),
                      b"A8HX 04\n": (352, version + b" dyld read and mmap PASS")}
            else:
                reasons = ("launchd open failed", "launchd read or EOF failed", "dyld open failed",
                           "dyld mmap failed", "dyld read or EOF failed", "CRC, mapping or tail mismatch",
                           "dyld munmap failed", "file close failed")
                hx = {f"A8HX E{i}\n".encode(): (353, version + b" " + reason.encode())
                      for i, reason in enumerate(reasons, 1)}
        if version in (b"v52", b"v53", b"v54", b"v55", b"v56"):
            if mount == 348:
                hx.update({b"A8HX 05\n": (354, version + b" cache survey started"),
                           b"A8HX 06\n": (355, version + b" cache table 42 entries OK")})
                if version in (b"v53", b"v54", b"v55", b"v56"):
                    hx[b"A8HX 09\n"] = (358, version + b" main cache unmapped and closed")
                hx.update({b"A8HX 07\n": (356, version + b" cache through 28 OK"),
                           b"A8HX 08\n": (357, version + b" 43 files 51 ranges PASS")})
                if version in (b"v53", b"v54", b"v55", b"v56"):
                    hx[b"A8HX 10\n"] = (359, version + b" 36 library headers 38 pages PASS")
                if version in (b"v54", b"v55", b"v56"):
                    hx.update({b"A8V %03d\n" % number: (number, version + message[3:])
                               for number, message in PRIVATE_LABELS.items()})
                if version in (b"v55", b"v56"):
                    labels = IPC_LABELS if version == b"v56" else SERVICE_LABELS
                    # Read-only synthetic mac_policy_list with one entry. Never invoke a callback.
                    entries, conf, name, ops = (ARGS + n for n in (1104, 1120, 1248, 1280))
                    cpu.mem_write(symbols["_mac_policy_list"], struct.pack("<6IQ", 1, 1, 0, 1, 0, 1, entries))
                    cpu.mem_write(entries, struct.pack("<Q", conf))
                    cpu.mem_write(conf, struct.pack("<Q24xQ", name, ops))
                    if amfi != 487:
                        assert policy == 379
                        cpu.mem_write(name, b"AMFI\0")
                    else:
                        cpu.mem_write(name, b"Sandbox\0" if policy != 379 else b"SandboxTest\0")
                    # XNU 8796 mac_policy_ops.mpo_policy_syscall is pointer slot 117.
                    cpu.mem_write(ops + 117 * 8, struct.pack("<Q", 0 if policy == 380 or amfi == 488 else 1))
                    hx[b"A8D 378\n"] = (policy, labels[policy])
                    hx.update({b"A8D %03d\n" % n: (n, message)
                               for n, message in labels.items() if n >= 382})
            else:
                if version in (b"v53", b"v54", b"v55", b"v56"):
                    hx[b"A8HX 11\n"] = (360, version + b" cache munmap EINVAL")
                    hx[b"A8C 448\n"] = (444, version + b" library count or CRC failed")
                for i, (index, reason) in enumerate(zip((0, 1, 2, 27, 28, 41, 42, 43), (
                        "open failed", "header or table failed", "pread failed", "mmap failed",
                        "page mismatch", "munmap failed", "close failed", "count or CRC failed")), 1):
                    hx[b"A8C %02d%d\n" % (index, i)] = (400 + index, version + b" cache " + reason.encode())
        assert label + b"\0" in data
        if version in (b"v50", b"v51", b"v52", b"v53", b"v54", b"v55", b"v56") and mount == 339:
            label += b" (16)"
        cpu.mem_write(symbols["_emmc_mount_stage"], struct.pack("<I", mount))
        cpu.mem_write(symbols["_emmc_mount_detail"], struct.pack("<Q", ARGS + 384))
        cpu.mem_write(ARGS + 384, label + b"\0")
    cpu.mem_write(symbols["_emmc_probe_detail"], struct.pack("<Q", ARGS + 256))
    cpu.mem_write(ARGS + 256, probe + b"\0")
    marks = []

    def hook(mu, addr, size, _):
        x0, x1, x2 = [mu.reg_read(reg) for reg in (
            UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2)]
        if addr == symbols.get("_a8_display_status"):
            result = display
        elif addr == symbols.get("_a8_display_match"):
            assert display == 471
            result = int(matched)
        elif addr == symbols.get("_a8_surface_check"):
            assert display == 471 and matched
            result = frame
        elif addr == symbols.get("_mac_policy_list_conditional_busy"):
            result = 0
        elif addr in (symbols["_proc_pid"], symbols["_IS_64BIT_PROCESS"]):
            result = 1
        elif addr == symbols["_PE_parse_boot_argn"]:
            assert mu.mem_read(x0, 3) == b"rd\0" and x2 > len(rd)
            mu.mem_write(x1, rd + b"\0")
            result = 1
        elif addr == symbols["_copyin"]:
            assert x0 == PATH and x2 == len(message)
            mu.mem_write(x1, bytes(mu.mem_read(x0, x2)))
            result = 0
        elif addr == symbols["_uio_createwithbuffer"]:
            result = ARGS + 512
        elif addr == symbols["_uio_addiov"]:
            assert x1 == PATH and x2 == len(message)
            result = 0
        elif addr == symbols["_writev_internal"]:
            assert x1 == 3 and mu.reg_read(UC_ARM64_REG_X5) == ARGS + 128
            count = len(message) - int((short and message == report) or
                                       (short_lookup and message == lookup_msg))
            mu.mem_write(ARGS + 128, struct.pack("<Q", count))
            result = 0
        elif addr == symbols["_sweet_early_mark"]:
            marks.append((x0, bytes(mu.mem_read(x1, 64)).split(b"\0")[0]))
            result = 0
        else:
            return
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, hook)
    tick = b"A530N PID 1: heartbeat\n"
    report = (b"A8 VFS " if fixture else b"A8 eMMC ") + outcome.encode() + b"\n"
    lookup_msg = b"A8 HFSX " + lookup + b"\n" if lookup else None
    mock = not fixture and lookup in (b"MD0 CASE PASS", b"MD0 CASE FAIL")
    if mock:
        lookup_msg = b"A8 " + lookup + b"\n"
    fork = b"A8 CHILD FORK OK\n" if child else None
    result_msg = b"A8 CHILD " + child + b"\n" if child else None
    for message in (b"\n*** A530N XNU diagnostic PID 1 running (pid ", b"1", b") ***\n",
                    tick, lookup_msg, report, *hx, fork, tick, result_msg, tick):
        if message is None:
            continue
        cpu.mem_write(PATH, message)
        cpu.mem_write(ARGS, struct.pack("<QQQ", 3, PATH, len(message)))
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_X0, ARGS + 64)
        cpu.reg_write(UC_ARM64_REG_X1, ARGS)
        cpu.reg_write(UC_ARM64_REG_X2, ARGS + 128)
        cpu.reg_write(UC_ARM64_REG_LR, ARGS + 1024)
        # v56 adds more short message comparisons to the compiled write path.
        cpu.emu_start(symbols["_write_nocancel"], ARGS + 1024, count=12000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == ARGS + 1024, (message, hex(cpu.reg_read(UC_ARM64_REG_PC)))
        assert cpu.reg_read(UC_ARM64_REG_SP) == TOP
    expected = ({
        "TEXT 4K PASS": b"PID 1 root file 4K PASS",
        "OPEN FAIL": b"PID 1 root file open failed",
        "READ FAIL": b"PID 1 root file read failed",
        "DATA MISMATCH": b"PID 1 root file mismatch",
    } if fixture else {
        "BOOT 4K PASS": b"PID 1 BOOT 4K PASS",
        "OPEN FAIL": b"PID 1 eMMC OPEN FAIL",
        "READ FAIL": b"PID 1 eMMC READ FAIL",
        "DATA MISMATCH": b"PID 1 BOOT DATA MISMATCH",
    })[outcome]
    result_stage = 280 if fixture else 269
    if catalog:
        detail = b"v46 HFSX four files PASS" if catalog == 320 else b"v46 HFSX probe FAILED"
        assert marks.pop(0) == (catalog, detail), marks
        print(f"{catalog} {detail.decode()} repeated at first console write")
    if vnode:
        detail = b"v47 vnode reads PASS" if vnode == 328 else b"v47 vnode probe FAILED"
        assert marks.pop(0) == (vnode, detail), marks
        print(f"{vnode} {detail.decode()} repeated at first console write")
    if mount:
        assert marks.pop(0) == (mount, label), marks
        print(f"{mount} {label.decode()} repeated at first console write")
    if lookup and lookup != b"CASE PASS EXTRA":
        version = fixture_version(data) if fixture else b"v39"
        label = version + (b" lookup report write failed" if short_lookup else b" HFSX " + lookup)
        if mock and not short_lookup:
            label = b"v45 MockFS lookup " + (b"PASS" if lookup.endswith(b"PASS") else b"failed")
        assert marks[5] == (271, label), marks
        marks.pop(5)
        print("271 " + label.decode())
    for mark in hx.values():
        assert marks.pop(6) == mark, (mark, marks)
        print(mark[0], mark[1].decode())
        if mark[0] in (378, 379, 380) and "_a8_surface_check" in symbols:
            assert marks.pop(6) == (amfi, FRAME_LABELS[amfi]), marks
            print(amfi, FRAME_LABELS[amfi].decode())
    if "_a8_display_status" in symbols:
        index = -3 if child else -2
        if "_a8_display_match" in symbols and display == 471:
            if matched and "_a8_surface_check" in symbols:
                for number in (frame if frame in range(480, 487) else 485, 479):
                    assert marks.pop(index) == (number, FRAME_LABELS[number]), marks
                    print(number, FRAME_LABELS[number].decode())
            status = 477 if matched else 478
            assert marks.pop(index) == (status, MATCH_LABELS[status]), marks
            print(status, MATCH_LABELS[status].decode())
        assert marks.pop(index) == (display, DISPLAY_LABELS[display]), marks
        print(display, DISPLAY_LABELS[display].decode())
    if child:
        final = {b"EXITED": b"child exited and reaped", b"SIGNAL": b"child signaled and reaped",
                 b"WAIT FAIL": b"PID 1 wait4 failed"}[child]
        assert marks.pop(6) == (281, b"PID 1 fork succeeded"), marks
        assert marks.pop(7) == (290, final), marks
        print("281 / 290 " + final.decode())
    assert [s for s, _ in marks] == [stage, 246, 247, 250, 251, result_stage, 270], marks
    assert marks[0][1] == probe and marks[4][1] == b"PID 1 heartbeat write succeeded"
    assert marks[5][1] == (b"PID 1 result write failed" if short else expected), marks
    assert marks[6][1] == b"PID 1 heartbeat resumed"
    print(f"{stage} / {result_stage} {marks[5][1].decode()} / 270 OK")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("--reproduce-v37", action="store_true",
                        help="expect the exact photographed v37 PC and LR")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to enable assertions")
    data = args.kernel.read_bytes()
    symbols = {k: v - SLIDE for k, v in read_symbols(data)[1].items()}
    inputs = (data, symbols, parse_macho(data)["segments"])
    if args.reproduce_v37:
        check(*inputs, "v37", reproduce=True)
        return
    if fixture_version(data) + b" eMMC PID 1 console open entered\0" in data:
        check_renderer(*inputs)
        if fixture_version(data) == b"v41":
            check_exec(*inputs)
            for result in (b"EXITED", b"SIGNAL", b"WAIT FAIL"):
                check_writes(*inputs, "TEXT 4K PASS", lookup=b"CASE PASS", fixture=True, child=result)
        check(*inputs, "eMMC root console", rd=b"a8hfsx")
        check(*inputs, "eMMC root denied", rd=b"a8hfsx", open_error=13)
        for outcome in ("TEXT 4K PASS", "OPEN FAIL", "READ FAIL", "DATA MISMATCH"):
            check_writes(*inputs, outcome, lookup=b"CASE PASS", fixture=True)
        for lookup in (b"CASE FOLDED", b"EXACT FAIL", b"LOOKUP ERROR", b"CASE PASS EXTRA"):
            check_writes(*inputs, "TEXT 4K PASS", lookup=lookup, fixture=True)
        check_writes(*inputs, "TEXT 4K PASS", lookup=b"CASE PASS", short=True, fixture=True)
        check_writes(*inputs, "OPEN FAIL", lookup=b"CASE PASS", short_lookup=True, fixture=True)
    check(*inputs, "console")
    check(*inputs, "console open denied", open_error=13)
    check(*inputs, "short path", path=b"/dev/con\0")
    check(*inputs, "wrong path", path=b"/dev/consolX\0")
    check(*inputs, "long path", path=b"/dev/consoleX\0")
    check(*inputs, "bad pointer", fault=True, open_error=14)
    check(*inputs, "other PID", pid=2)
    check(*inputs, "other root", rd=b"emmcroot0")
    check(*inputs, "repeat console", seen=True)
    for outcome in ("BOOT 4K PASS", "OPEN FAIL", "READ FAIL", "DATA MISMATCH"):
        check_writes(*inputs, outcome)
    check_writes(*inputs, "BOOT 4K PASS", short=True)
    if "_a8_display_status" in symbols:
        for display in DISPLAY_LABELS:
            check_writes(*inputs, "BOOT 4K PASS", display=display)
        if "_a8_display_match" in symbols:
            check_writes(*inputs, "BOOT 4K PASS", display=471, matched=True)
            if "_a8_surface_check" in symbols:
                for frame in (*range(481, 487), 0):
                    check_writes(*inputs, "BOOT 4K PASS", display=471, matched=True, frame=frame)
                for amfi in (487, 488, 489):
                    check_writes(*inputs, "BOOT 4K PASS", lookup=b"MD0 CASE PASS",
                                 catalog=320, vnode=328, mount=348, amfi=amfi)
    if b"v39 PID 1 console open entered\0" in data:
        if b"v45 MockFS lookup PASS\0" in data:
            if b"v46 checking 20H392 via ext4\0" in data:
                for catalog in (320, 321):
                    check_writes(*inputs, "BOOT 4K PASS", lookup=b"MD0 CASE PASS", catalog=catalog)
                if b"v47 private vnode test\0" in data:
                    for vnode in (328, 329):
                        check_writes(*inputs, "BOOT 4K PASS", lookup=b"MD0 CASE PASS",
                                     catalog=320, vnode=vnode)
                    if mount_version(data):
                        for mount in (348 if mount_version(data) in (b"v51", b"v52", b"v53", b"v54", b"v55", b"v56") else 338, 339):
                            check_writes(*inputs, "BOOT 4K PASS", lookup=b"MD0 CASE PASS",
                                         catalog=320, vnode=328, mount=mount)
                        if mount_version(data) in (b"v55", b"v56"):
                            for policy in (378, 380):
                                check_writes(*inputs, "BOOT 4K PASS", lookup=b"MD0 CASE PASS",
                                             catalog=320, vnode=328, mount=348, policy=policy)
            for lookup in (b"MD0 CASE PASS", b"MD0 CASE FAIL"):
                check_writes(*inputs, "BOOT 4K PASS", lookup=lookup)
        for lookup in (b"CASE PASS", b"CASE FOLDED", b"EXACT FAIL", b"LOOKUP ERROR", b"CASE PASS EXTRA"):
            check_writes(*inputs, "BOOT 4K PASS", lookup=lookup)
        check_writes(*inputs, "OPEN FAIL", lookup=b"CASE PASS", short_lookup=True)


if __name__ == "__main__":
    main()
