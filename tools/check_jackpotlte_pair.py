#!/usr/bin/env python3
"""Run the linked A8 two-file mount, vnode creation, lookup, opens and I/O.

Mock the buffer cache, vnode allocator, cluster calls and caller credentials.
Check actual ARM64 memory-disk strategy against both original local files.
"""
import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
    UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X6, UC_ARM64_REG_SP,
    UC_ARM64_REG_LR, UC_ARM64_REG_PC,
)

from a530n_boot import parse_boot
from check_jackpotlte_console import ARGS, PATH, SLIDE, TOP, machine, read_symbols
from check_jackpotlte_mockfs import check_memdev
from check_jackpotlte_dyld import pair_stats
from check_jackpotlte_package import verify_control
from check_jackpotlte_target import PAIR_ARGS, build_version
from jackpotlte_pair import FILES, DYLD_OFFSET, PAGE, SIZE, check_payload, make_pair
from mkpayload_jackpotlte import parse_macho, reference_tools_path


def check_handoff(kernel, disk):
    """Run linked LC_MAIN and LC_UNIXTHREAD with synthetic thread and allocator.

    Exercise the A8 DEVELOPMENT ABI. This omits the VM map, exec copyout and
    exception return. Confirm the kernel's PC and stack adjustment against
    the local dyld entry at two different slide pairs.
    """
    from check_jackpotlte_dyld import check

    cpu = machine(kernel, parse_macho(kernel)["segments"])
    symbols = {k: v - SLIDE for k, v in read_symbols(kernel)[1].items()}
    main, dyld = disk[:FILES[0][1]], disk[DYLD_OFFSET:DYLD_OFFSET + FILES[1][1]]
    thread, state, result, buf, storage, stop = [ARGS + n for n in (0, 512, 1024, 1536, 2048, 3072)]

    def command(data, wanted):
        pos = 32
        for _ in range(struct.unpack_from("<I", data, 16)[0]):
            code, size = struct.unpack_from("<II", data, pos)
            if code == wanted:
                return data[pos:pos + size]
            pos += size
        raise ValueError(f"missing load command {wanted:#x}")

    lc_main, lc_thread = command(main, 0x80000028), command(dyld, 5)
    assert len(lc_main) == 24 and len(lc_thread) == 288
    shift = 14 if b"v67 VM 16K hardware 4K\0" in kernel else 12
    cpu.mem_write(symbols["_PAGE_SHIFT_CONST"], struct.pack("<I", shift))
    cpu.mem_write(thread + 0x110, struct.pack("<Q", state))
    cpu.mem_write(state, struct.pack("<I", 21))  # ARM_SAVED_STATE64

    def stub(mu, address, size, name):
        if name == "_kalloc_ext":
            assert mu.reg_read(UC_ARM64_REG_X1) == len(lc_thread) - 8
            mu.reg_write(UC_ARM64_REG_X0, storage)
            mu.reg_write(UC_ARM64_REG_X1, len(lc_thread) - 8)
        else:
            assert name == "_thread_state_initialize" and mu.reg_read(UC_ARM64_REG_X0) == thread
            mu.reg_write(UC_ARM64_REG_X0, 0)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_kalloc_ext", "_thread_state_initialize"):
        cpu.hook_add(UC_HOOK_CODE, stub, name, begin=symbols[name], end=symbols[name])

    def call(name, *values):
        for reg, val in zip((UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3), values):
            cpu.reg_write(reg, val)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.emu_start(symbols[name], stop, count=20000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        return cpu.reg_read(UC_ARM64_REG_X0)

    def load(name, instr, slide):
        cpu.mem_write(result, bytes(256))
        cpu.mem_write(result + 0x44, struct.pack("<I", 0x180))  # 64-bit address and data
        cpu.mem_write(buf, instr)
        assert call(name, buf, thread, slide, result) == 0
        assert struct.unpack("<I", cpu.mem_read(result + 0x40, 4))[0] == 1
        return struct.unpack("<QQ", cpu.mem_read(result + 8, 16))

    for slide, base in ((0x4000, 0x100090000), (0x1238000, 0x105ed0000)):
        initial, top = load("_load_main", lc_main, slide)
        assert initial == 0 and top == 0x16fe00000 - slide
        pc, _ = load("_load_unixthread", lc_thread, base)
        assert pc == base + 0x151b0
        assert cpu.mem_read(storage, len(lc_thread)-8) == lc_thread[8:]
        call("_thread_setentrypoint", thread, pc)
        call("_thread_setuserstack", thread, top - 0x2000)
        sp = call("_thread_adjuserstack", thread, -8)
        assert sp == top - 0x2008
        assert struct.unpack("<QQ", cpu.mem_read(state + 0x100, 16)) == (sp, pc)

        def compare(mu, entry, const, stack):
            assert (entry, stack) == (pc, sp)

        check({"/sbin/a8launchd": main, "/usr/lib/dyld": dyld}, base, b"/sbin/launchd",
              before_start=compare, main_slide=slide, stack_top=top)
    print("Linked launchd LC_MAIN, dyld LC_UNIXTHREAD and saved PC/SP matched both synthetic stacks")


def check_fault_trace(kernel):
    """Exercise the linked v64 formatter and latch, without generating a real abort."""
    symbols = {k: v - SLIDE for k, v in read_symbols(kernel)[1].items()}
    if b"v64 dyld entry\0" not in kernel and "_a8_pid1_entry" not in symbols:
        return
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    seen = []
    stop = ARGS + 1024

    def capture(mu, addr, size, data):
        ptr = mu.reg_read(UC_ARM64_REG_X1)
        label, sep, _ = bytes(mu.mem_read(ptr, 44)).partition(b"\0")
        assert sep and len(label) <= 42
        seen.append((mu.reg_read(UC_ARM64_REG_X0), label.decode("ascii")))
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    mark = symbols["_sweet_early_mark"]
    cpu.hook_add(UC_HOOK_CODE, capture, begin=mark, end=mark)

    def call(name, values):
        for reg, val in zip((UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                             UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5), values):
            cpu.reg_write(reg, val)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.emu_start(symbols[name], stop, count=10000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP

    launch = (0x1400151b0, 0x100000000)
    fault = (0x1400022b8, 0xfffffc100, 0x92000007, 1, 0x165ffdff8, 0)
    labels = ("dyld entry", "main header", "EL0 PC", "FAR", "ESR", "EXC code", "SP", "LR")
    expected = [(i, f"v64 {key} {val:016x}") for i, (key, val) in
                enumerate(zip(labels, launch + fault), 503)]
    call("_a8_pid1_fault", fault)
    assert not seen
    for n in (1, 2):
        call("_a8_pid1_entry", launch)
        call("_a8_pid1_fault", fault)
        call("_a8_pid1_fault", fault)
        assert seen == expected * n
    print("Linked v64 stages 503-510 formatted exact values once per arm")

    # Exercise the actual EL0 abort path. VM replies are synthetic. Successful
    # faults, abort retries and other tasks must leave PID 1's trace armed.
    thread, state, task, vm = ARGS + 1152, ARGS + 2560, ARGS + 3200, ARGS + 3456
    cpu.mem_write(thread + 0x490, struct.pack("<Q", vm))
    cpu.mem_write(state, struct.pack("<I", 21))
    cpu.mem_write(state + 0xf8, struct.pack("<QQQ", fault[5], fault[4], fault[0]))
    delivered = []

    def service(mu, addr, size, name):
        a, b, c = (mu.reg_read(r) for r in (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2))
        if name == "_exception_triage":
            assert a == 1 and c == 2
            delivered.append(struct.unpack("<QQ", mu.mem_read(b, 16)))
            mu.emu_stop()
            return
        if name == "_task_pid":
            assert a == task
        if name == "_vm_fault$XNU_INTERNAL":
            assert (a, b, c) == (vm, fault[1], 1)
        mu.reg_write(UC_ARM64_REG_X0, replies[name])
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    replies = {"_current_thread": thread, "_current_task": task, "_ml_at_interrupt_context": 0,
               "_task_pid": 1, "_vm_fault$XNU_INTERNAL": 0}
    for name in (*replies, "_exception_triage"):
        cpu.hook_add(UC_HOOK_CODE, service, name, begin=symbols[name], end=symbols[name])

    seen.clear()
    call("_a8_pid1_entry", launch)
    for pid, result, marks in ((1, 0, 2), (1, 14, 2), (2, 1, 2), (1, 1, 8), (1, 1, 8)):
        replies["_task_pid"] = pid
        replies["_vm_fault$XNU_INTERNAL"] = result
        delivered.clear()
        regs = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4)
        for reg, val in zip(regs, (state, fault[2], fault[1], 7, 1)):
            cpu.reg_write(reg, val)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.emu_start(symbols["_handle_user_abort"], stop, count=30000)
        if result in (0, 14):
            assert not delivered and cpu.reg_read(UC_ARM64_REG_PC) == stop
        else:
            assert delivered == [(result, fault[1])]
        assert seen == expected[:marks], seen
    print("Linked EL0 handler preserved retry and exception delivery, traced PID 1 only")


def check_markers(kernel):
    """Run only the observer between the BSD call and the audit epilogue.

    Use synthetic return values, credentials and paths. The signature
    operation itself is outside this test. Fail on an unfamiliar compiler
    layout rather than guessing which registers carry the syscall result.
    """
    from unicorn.arm64_const import (UC_ARM64_REG_X19, UC_ARM64_REG_X21,
                                     UC_ARM64_REG_X24, UC_ARM64_REG_X25, UC_ARM64_REG_X26)
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    symbols = {k: v - SLIDE for k, v in read_symbols(kernel)[1].items()}
    if "_unix_syscall.stats_seen" not in symbols:
        return
    base = symbols["_unix_syscall"]
    code = bytes(cpu.mem_read(base, symbols["_arm_prepare_syscall_return"] - base))
    # blr x8 / mov saved_error,w0 / cmp w24,#1 and the audit check.
    # Clang uses w26 in build 97 and w25 in build 98.
    layouts = {bytes.fromhex("00013fd6fa03002a1f070071"): UC_ARM64_REG_X26,
               bytes.fromhex("00013fd6f903002a1f070071"): UC_ARM64_REG_X25}
    begin, = (key for key in layouts if key in code)
    saved_error = layouts[begin]
    end = bytes.fromhex("689640f9")
    assert code.count(begin) == code.count(end) == 1
    start = base + code.index(begin) + 4
    stop = base + code.index(end)
    assert start < stop
    marks = []
    root_device = b"md0"
    directory = b"/System/Library/Caches/com.apple.dyld/\0"

    def hook(mu, addr, size, name):
        a, b, c, d = (mu.reg_read(r) for r in (UC_ARM64_REG_X0, UC_ARM64_REG_X1,
                                               UC_ARM64_REG_X2, UC_ARM64_REG_X3))
        result = 0
        if name == "_PE_parse_boot_argn":
            if c == 16:
                assert mu.mem_read(a, 3) == b"rd\0"
                mu.mem_write(b, root_device + b"\0")
            else:
                assert mu.mem_read(a, 7) == b"a8pair\0" and c == 4
                mu.mem_write(b, struct.pack("<I", int(pair)))
            result = 1
        elif name == "_copyin":
            assert c == 16
            if a == PATH:
                mu.mem_write(b, bytes(mu.mem_read(a, c)))
            else:
                result = 14
        elif name == "_copyinstr":
            assert a == PATH and c == len(directory)
            raw = bytes(mu.mem_read(a, c))
            if b"\0" in raw:
                raw = raw[:raw.index(0)+1]
                mu.mem_write(b, raw)
                mu.mem_write(d, struct.pack("<Q", len(raw)))
            else:
                result = 63
        else:
            assert name == "_sweet_early_mark"
            marks.append((a, bytes(mu.mem_read(b, 64)).split(b"\0")[0]))
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_PE_parse_boot_argn", "_copyinstr", "_copyin", "_sweet_early_mark"):
        cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])

    detailed = b"v67 fcntl errno\0" in kernel

    def observe(number, error, label=None, *, arg=0, path=b"/\0", pid=1, extra=()):
        cpu.mem_write(PATH, path)
        args = struct.pack("<3Q", PATH if number == 5 else 1, arg, PATH)
        cpu.mem_write(ARGS, args)
        for reg, value in ((UC_ARM64_REG_X0, error), (UC_ARM64_REG_X19, ARGS),
                           (UC_ARM64_REG_X21, number), (UC_ARM64_REG_X24, pid),
                           (UC_ARM64_REG_SP, TOP - 0x100)):
            cpu.reg_write(reg, value)
        marks.clear()
        cpu.emu_start(start, stop, count=2000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop
        assert cpu.reg_read(saved_error) == error and cpu.mem_read(ARGS, len(args)) == args
        expected = list(extra)
        if detailed and label and label[0] == 303 and error:
            expected.append((543, f"v67 map errno {error:016x}".encode()))
        if label:
            expected.append(label)
        assert marks == expected, (number, error, marks, expected)

    # Stage 303 was originally restricted to the historical file root.
    pair = False
    observe(536, 12)
    root_device = b"a8file"
    observe(536, 12, (303, b"cache map ENOMEM"))
    root_device = b"md0"
    observe(381, 103)
    pair = True
    observe(381, 103, pid=2)
    observe(536, 12, pid=2)
    report_map = b"v63 large kernel cache tail read" in kernel
    for errno, text in ((0, b"iOS PID 1 cache map returned OK"), (22, b"cache map EINVAL"),
                        (12, b"cache map ENOMEM"), (1, b"cache map other error")):
        observe(536, errno, (303, text) if report_map else None)
    print("Linked md0 mapping results", "traced at 303" if report_map else "unlogged in this build")
    for stage in (492, 493):
        observe(381, 103, (stage, b"v60 MAC syscall ENOPOLICY"))
    observe(381, 103)
    observe(242, 25)
    observe(345, 0)
    observe(242, 25, (494, b"v61 root status ENOTTY"), arg=0x40084a6a)
    observe(345, 0, (495, b"v61 PID 1 statfs64 OK"))
    observe(5, 0, (496, b"v61 open after statfs64 OK"))
    observe(5, 0, path=directory[:-1] + b"x\0")
    observe(5, 0, path=directory.upper())
    observe(92, 5, arg=97)
    if "_unix_syscall.sig_seen" in symbols:
        observe(5, 0, (497, b"v61 dyld cache directory OK"), path=directory)
        if b"v69 cache st_dev\0" in kernel:
            observe(339, 0, arg=0)
            observe(339, 9, arg=PATH)
            observe(339, 0, pid=2, arg=PATH)
            observe(339, 0, arg=PATH, path=struct.pack("<IHHQ", 0x83000001, 0o100755, 1, 656),
                    extra=((555, b"v69 cache st_dev 0000000083000001"),
                           (556, b"v69 cache st_ino 0000000000000290")))
        observe(92, 0, arg=96)
        if detailed:
            # Scope counts to the paired PID 1 and cache operation, verify
            # first failure reporting after a successful main-cache call.
            observe(92, 85, arg=97, pid=2)
            observe(92, 0, (501, b"v62 cache signature call returned OK"), arg=97)
            observe(92, 85, arg=97, extra=((540, b"v67 cache call 0000000000000002"),
                                          (541, b"v67 fcntl errno 0000000000000055")))
            for _ in range(41):
                observe(92, 85, arg=97)
            for var in ("requests", "failed"):
                cpu.mem_write(symbols["_unix_syscall." + var], bytes(4))
            for _ in range(42):
                observe(92, 0, arg=97)
            observe(92, 0, (542, b"v67 43 cache calls returned OK"), arg=97)
            print("Linked 540-543 distinguished later failure, full count and map errors")
        for errno, label in ((13, b"EACCES"), (1, b"EPERM"), (22, b"EINVAL"), (45, b"ENOTSUP"),
                             (5, b"EIO"), (9, b"error"), (0, b"call returned OK")):
            cpu.mem_write(symbols["_unix_syscall.sig_seen"], bytes(4))
            extra = ()
            if detailed:
                for var in ("requests", "failed"):
                    cpu.mem_write(symbols["_unix_syscall." + var], bytes(4))
                if errno:
                    extra = ((540, b"v67 cache call 0000000000000001"),
                             (541, f"v67 fcntl errno {errno:016x}".encode()))
            observe(92, errno, (501, b"v62 cache signature " + label), arg=97, extra=extra)
            observe(92, errno, arg=97)
        print("Linked stage 501 reported seven simulated fcntl outcomes once each")
        if b"v69 cache st_dev\0" in kernel:
            observe(339, 0, arg=PATH)
            observe(294, 0, (557, b"v69 region check errno 0000000000000000"))
            observe(294, 22)
            observe(427, 0, pid=2)
            observe(427, 45, (558, b"v69 fsgetpath errno 000000000000002d"))
            observe(217, 0)
            print("Linked cache identity and shared-region observers preserved PID 1 results")
        if b"v68 cache mmap errno\0" in kernel:
            observe(197, 0, pid=2)
            for n, errno in ((1, 0), (2, 13)):
                observe(197, errno, extra=((546, f"v68 cache mmap call {n:016x}".encode()),
                                            (547, f"v68 cache mmap errno {errno:016x}".encode())))
            observe(197, 13)
            print("Linked mmap observers report first result and first error once for PID 1")
            if b"v68 cache I/O errno" in kernel:
                observe(463, 0)
                observe(153, 5, extra=((550, b"v68 cache I/O syscall 0000000000000099"),
                                       (551, b"v68 cache I/O errno 0000000000000005")))
                observe(463, 2)
                for n, stage, label in ((366, 552, "bsdthread_register"), (362, 553, "kqueue"),
                                        (244, 554, "first posix_spawn")):
                    # a8_pid1_value reserves 18 bytes in its 44-byte
                    # buffer for the space, 16 hex digits and terminator.
                    prefix = f"v68 {label} errno"[:26]
                    observe(n, 0, pid=2)
                    observe(n, 0, (stage, f"{prefix} 0000000000000000".encode()))
                    observe(n, 5)
                print("Linked first post-signature file error, thread, kqueue and spawn traces passed")
    else:
        observe(5, 2, (497, b"v61 dyld cache directory ENOENT"), path=directory)
    observe(5, 2, path=directory)
    print("Linked markers 492 through 497 preserved syscall arguments and error codes")


def check_region(kernel):
    """Run XNU's shared_region_check_np and vm_shared_region_start_address.

    Synthetic task, region and user address. Exercise the real distinction
    between an absent region, an empty one and a populated mapping. These
    field offsets are specific to the development A8 kernel.
    """
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    symbols = {k: v - SLIDE for k, v in read_symbols(kernel)[1].items()}
    region, task, user = ARGS + 0x100, ARGS + 0x200, PATH + 4
    base, empty = 0x180000000, (1 << 64) - 1
    # Silence trace formatting in this isolated emulator.
    cpu.mem_write(symbols["_shared_region_trace_level"], bytes(4))

    def hook(mu, pc, size, name):
        a, b, c = (mu.reg_read(r) for r in (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2))
        result = 0
        if name == "_current_task":
            result = task
        elif name == "_task_get_64bit_addr":
            assert a == task
            result = 1
        elif name == "_vm_shared_region_get":
            assert a == task
            result = region if present else 0
        elif name == "_lck_mtx_lock":
            assert not events
            events.append(a)
        elif name == "_lck_mtx_unlock":
            assert events == [a]
            events.append("unlock")
        elif name == "_copyout":
            assert events[1:] == ["unlock"] and (b, c) == (user, 8)
            assert bytes(mu.mem_read(a, c)) == struct.pack("<Q", base + first)
            events.append("copy")
            result = fault
            if not fault:
                mu.mem_write(b, bytes(mu.mem_read(a, c)))
        else:
            assert name == "_vm_shared_region_deallocate" and a == region
            events.append("put")
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_current_task", "_task_get_64bit_addr", "_vm_shared_region_get",
                 "_lck_mtx_lock", "_lck_mtx_unlock", "_copyout", "_vm_shared_region_deallocate"):
        cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])
    for present, first, fault, error in ((False, empty, 0, 22), (True, empty, 0, 12),
                                        (True, 0, 0, 0), (True, 0x4000, 0, 0), (True, 0x4000, 14, 14)):
        events = []
        cpu.mem_write(region, struct.pack("<I44xQQ", 1, first, base))
        cpu.mem_write(ARGS, struct.pack("<Q", user))
        cpu.mem_write(user, bytes(8))
        for reg, value in ((UC_ARM64_REG_X0, 0), (UC_ARM64_REG_X1, ARGS),
                           (UC_ARM64_REG_SP, TOP), (UC_ARM64_REG_LR, TOP - 4)):
            cpu.reg_write(reg, value)
        cpu.emu_start(symbols["_shared_region_check_np"], TOP - 4, count=2000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == TOP - 4 and cpu.reg_read(UC_ARM64_REG_X0) == error
        if present:
            assert events[1:] == (["unlock", "put"] if first == empty else ["unlock", "copy", "put"])
        else:
            assert not events
        assert cpu.mem_read(user, 8) == struct.pack("<Q", 0 if error else base + first)
    print("Linked shared region query passed for missing, empty, mapped and copyout fault cases")


def check_extents(disk):
    """Compare 20H392 file-backed Mach-O segments with the rounded md0 extents.

    This checks placement and preserves all original bytes. The kernel alone
    determines whether a file is accepted for execution.
    """
    for (name, size, _), start, stop, kind in zip(FILES, (0, DYLD_OFFSET), (DYLD_OFFSET, SIZE), (2, 7)):
        data = disk[start:start + size]
        assert build_version(data, kind) == (2, 0x100700, 0x100703)
        off, next_file = 32, 0
        loaders, signatures, linkedit = [], [], []
        for _ in range(struct.unpack_from("<I", data, 16)[0]):
            cmd, length = struct.unpack_from("<II", data, off)
            if cmd == 0x19:  # LC_SEGMENT_64
                assert length >= 72
                seg, va, vm, pos, count = struct.unpack_from("<16s4Q", data, off + 8)
                assert (va | vm | pos | start) % PAGE == 0
                if count:
                    assert pos == next_file and pos + count <= size
                    assert count <= vm and start + pos + vm <= stop
                    next_file = pos + count
                    if seg.rstrip(b"\0") == b"__LINKEDIT":
                        linkedit.append((pos, pos + count, start + pos + vm))
            elif cmd == 0xe:  # LC_LOAD_DYLINKER
                path, = struct.unpack_from("<I", data, off + 8)
                assert 12 <= path < length
                loaders.append(data[off + path:off + length].rstrip(b"\0"))
            elif cmd == 0x1d:  # LC_CODE_SIGNATURE extent only
                assert length == 16
                signatures.append(struct.unpack_from("<II", data, off + 8))
            off += length
        assert loaders == ([b"/usr/lib/dyld"] if name == "launchd" else [])
        (base, end, rounded), = linkedit
        (pos, count), = signatures
        assert base <= pos < pos + count == next_file == end == size
        assert rounded == stop and not any(disk[start + size:stop])
    print("20H392 iOS target, loader path, segment placement and both file tails passed")


def exercise(kernel, boot, directory):
    check_region(kernel)
    check_markers(kernel)
    check_fault_trace(kernel)
    disk = make_pair(directory)
    check_extents(disk)
    check_handoff(kernel, disk)
    payload = parse_boot(boot)["ramdisk"]
    check_payload(payload, kernel)
    assert verify_control(payload, disk, reference_tools_path(None), PAIR_ARGS) == SIZE
    segments = parse_macho(kernel)["segments"]
    cpu = machine(kernel, segments)
    symbols = {k: v - SLIDE for k, v in read_symbols(kernel)[1].items()}
    # Static name table uses linked pointers. Code and data use the low slide.
    text = next(s for s in segments if s["name"] == "__TEXT")
    cpu.mem_map(text["vmaddr"], text["vmsize"])
    cpu.mem_write(text["vmaddr"], kernel[text["fileoff"]:text["fileoff"] + text["filesize"]])
    cpu.mem_map(ARGS + 4096, 16384)
    mp, dev, spec, cache = ARGS, ARGS + 4096, ARGS + 4608, ARGS + 4864
    mount, stop, args = ARGS + 5120, ARGS + 2048, ARGS + 8704
    component, out, attrs = args + 128, args + 256, args + 512
    link = b"/dev/a8hx/System"
    has_link = "_a8_pair_readlink" in symbols
    nodes = [mount + 128 + 80 * i for i in range(7 + has_link)]
    root, devdir, launchd, sbin, usr, lib, dyld = nodes[:7]
    system = nodes[-1] if has_link else 0
    vnode = {node: ARGS + 10240 + i * 512 for i, node in enumerate(nodes)}
    regs = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
            UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X6)
    lengths = {launchd: FILES[0][1], dyld: FILES[1][1]}
    parents = {devdir: root, sbin: root, usr: root, launchd: sbin, lib: usr, dyld: lib}
    if has_link:
        lengths[system] = len(link)
        parents[system] = root
    marks, buffers, allocations, cluster = [], [], [], []

    def put(addr, fmt, *values):
        cpu.mem_write(addr, struct.pack("<" + fmt, *values))

    def word(addr):
        return struct.unpack("<Q", cpu.mem_read(addr, 8))[0]

    def call(name, *values):
        for reg, value in zip(regs, values):
            cpu.reg_write(reg, value)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.emu_start(symbols[name], stop, count=6000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop, name
        return cpu.reg_read(UC_ARM64_REG_X0)

    def hook(mu, addr, size, name):
        a, b, c, d, e, f, g = (mu.reg_read(r) for r in regs)
        result = 0
        if name == "_PE_parse_boot_argn":
            assert mu.mem_read(a, 7) == b"a8pair\0" and c == 4
            put(b, "I", 2 if case == "option" else 1)
            result = 1
        elif name == "_VNOP_IOCTL":
            assert (a, b, d, e) == (dev, 0x4018645a, 0, 0)
            if case == "not-md":
                put(c, "III4xQ", 0, 0, 0, 0)
            else:
                # Route the vnode request to the kernel's block-device driver.
                mu.reg_write(UC_ARM64_REG_X0, 0)
                mu.reg_write(UC_ARM64_REG_X4, args)
                mu.reg_write(UC_ARM64_REG_PC, symbols["_mdevbioctl"])
                return
        elif name == "_proc_suser":
            assert a == args
            result = int(case == "ioctl")  # EPERM
        elif name == "_buf_meta_bread":
            assert (a, c, d) == (dev, 512, 0) and b * sector in (0, DYLD_OFFSET)
            at = b * sector
            mu.mem_write(PATH, disk[at:at + 512])
            if (case == "bad-init" and not at) or (case == "bad-dyld" and at):
                put(PATH + 12, "I", 7 if not at else 2)
            if case == "bad-cpu" and at:
                put(PATH + 4, "I", 0)
            result = 5 if case == "io-error" and at else 0
            put(e, "Q", cache)
            buffers.append(at)
        elif name == "_buf_dataptr":
            assert a == cache
            result = PATH
        elif name in ("_buf_markinvalid", "_buf_brelse"):
            assert a == cache
            buffers.append(name)
        elif name == "_sweet_early_mark":
            marks.append(a)
        elif name == "_kalloc_type_impl_internal":
            # kalloc_type_view.kt_size in the linked DEVELOPMENT kernel.
            size, = struct.unpack("<I", mu.mem_read(a + 44, 4))
            assert size == (64 + 8 * has_link if allocations else 48)
            result = [mount, *nodes][len(allocations)]
            allocations.append(result)
            mu.mem_write(result, bytes(size))
        elif name in ("_lck_mtx_init", "_lck_mtx_lock", "_lck_mtx_unlock"):
            assert a == mount
        elif name in ("_vfs_context_ucred", "_proc_ucred"):
            # Distinct user and kernel credentials for the linked MAC dispatcher.
            result = ARGS + (18000 if name == "_vfs_context_ucred" else 18100)
        elif name == "_vnode_create":
            node = word(c + 32)
            assert (a, b, word(c), d) == (0, 88, mp, node + 24)
            kind = 5 if node == system else 1 if node in lengths else 2
            assert word(c + 8) & 0xffffffff == kind
            assert word(c + 64) == lengths.get(node, 0)
            assert word(c + 24) == (0 if node == root else vnode[parents[node]])
            put(d, "Q", vnode[node])
            put(vnode[node] + 0x70, "H", kind)
            put(vnode[node] + 0xd8, "QQ", mp, node)
        elif name == "_uiomove":
            assert has_link and (b, c) == (len(link), cache)
            assert mu.mem_read(a, b) == link
            result = move_error
        elif name == "_vnode_get":
            assert a in vnode.values()
        elif name in ("_cluster_read", "_cluster_pagein"):
            assert a == vnode[file_node] and b == cache
            if name == "_cluster_read":
                assert (c, d) == (lengths[file_node], 0)
            else:
                assert (c, d, e, f, g) == (0, offset, page_bytes, lengths[file_node], 0)
            cluster.append(name)
            result = cluster_error
        else:
            raise AssertionError(name)
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_PE_parse_boot_argn", "_VNOP_IOCTL", "_buf_meta_bread", "_buf_dataptr",
                 "_buf_markinvalid", "_buf_brelse", "_sweet_early_mark", "_kalloc_type_impl_internal",
                 "_lck_mtx_init", "_lck_mtx_lock", "_lck_mtx_unlock", "_vnode_create",
                 "_vnode_get", "_proc_suser", "_uiomove", "_cluster_read", "_cluster_pagein", "_vfs_context_ucred", "_proc_ucred"):
        cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])

    # Reproduce the read-only mount metadata from vfs_rootmountalloc_internal.
    # Relocate only the vfs_getattr pointer to the emulator's address space.
    ops = symbols["_mockfs_vfsops"]
    tab = symbols["_vfstbllist"]
    entry, = (tab + i * 96 for i in range(16) if word(tab + i * 96) == ops + SLIDE)
    getattr_fn = word(ops + 40)
    if getattr_fn:
        assert getattr_fn == symbols["_a8_pair_stats"] + SLIDE
        put(ops + 40, "Q", getattr_fn - SLIDE)
    put(mp + 0x28, "QQ", ops, entry)
    put(mp + 0x70, "I", 0x5001)
    cpu.mem_write(mp + 0xd4, b"mockfs\0")
    cpu.mem_write(mp + 0xe4, b"/\0")
    cpu.mem_write(mp + 0x4e4, b"root_device\0")
    stat = ARGS + 14600
    put(mp + 0x980, "Q", dev)
    put(dev + 0x78, "Q", spec)
    cases = ("option", "not-md", "physical", "pages", "ioctl", "size", "sector",
             "bad-init", "bad-dyld", "bad-cpu", "io-error", "valid")
    page_bytes = 16384 if b"v67 VM 16K hardware 4K\0" in kernel else 4096
    cpu.mem_write(symbols["_PAGE_SHIFT_CONST"], struct.pack("<I", page_bytes.bit_length() - 1))
    requests = {512: [], 4096: []}
    for sector, pages in requests.items():
        # Exercise the same block-size round trip as spec_open before mountroot.
        case = "valid"
        put(symbols["_mdev"], "QIII", 0x50000, SIZE >> 12, 1, sector)
        def ioctl(command, value=0):
            put(out, "Q", value)
            assert call("_mdevbioctl", 0, command, out, 2 if command == 0x80046418 else 0, args) == 0
            return word(out)

        original = ioctl(0x40046418)
        assert original == sector
        ioctl(0x80046418, 512)
        device_size = ioctl(0x40086419) * 512
        assert device_size == SIZE
        ioctl(0x80046418, original)
        assert ioctl(0x40046418) == original
        assert ioctl(0x40086419) * original == SIZE
        for case in cases:
            put(symbols["_mdev"], "QIII", 0x50000, (SIZE >> 12) - int(case == "pages"),
                5 if case == "physical" else 1, sector)
            put(mp + 0x8f8, "Q", 0)
            put(mp + 0x91c, "I", sector)
            put(spec + 32, "I", sector if case != "sector" else 1024)
            put(spec + 48, "Q", device_size - int(case == "size"))
            marks.clear()
            allocations.clear()
            buffers.clear()
            error = call("_mockfs_mountroot", mp, dev, 0)
            assert error == (0 if case == "valid" else 5 if case == "io-error" else 22), (case, error)
            assert marks == [490 if not error else 491], (case, marks)
            assert allocations == ([] if error else [mount, *nodes])
            assert word(mp + 0x8f8) == (0 if error else mount)
            expected = 2 if case in ("valid", "io-error", "bad-dyld", "bad-cpu") else int(case == "bad-init")
            assert buffers == [value for pos in (0, DYLD_OFFSET)[:expected]
                               for value in (pos, "_buf_markinvalid", "_buf_brelse")]
        assert word(mount + 16) == root and word(mount + 24) == 0
        assert call("_mockfs_root", mp, out, 0) == 0 and word(out) == vnode[root]
        assert call("_vfs_update_vfsstat", mp, args, 0) == (0 if getattr_fn else 45)
        if getattr_fn:
            call("_vfs_get_statfs64", mp, stat)
            assert cpu.mem_read(stat, 2168) == pair_stats(len(nodes))
            assert word(mp + 0xa8) == SIZE // 4096
            put(mp + 0x8f8, "Q", 0)
            assert call("_vfs_update_vfsstat", mp, args, 0) == 45
            put(mp + 0x8f8, "Q", mount)
            print("Linked statfs64 matched the read-only pair, including all 2168 bytes")
        for node in nodes:
            assert word(node) == lengths.get(node, 0) and word(node + 16) == mp
            assert word(node + 32) == parents.get(node, 0)

        def lookup(parent, name, target=0, operation=0):
            put(args, "5Q", 0, vnode[parent], out, component, 0)
            put(component, "I", operation)
            put(component + 40, "QI", PATH, len(name))
            put(out, "Q", 0xdead)
            cpu.mem_write(PATH, name + b"/rest\0")
            error = call("_mockfs_lookup", args)
            assert error == (30 if operation else 0 if target else 2), (parent, name, error)
            assert word(out) == vnode.get(target, 0)
            assert cpu.mem_read(PATH, len(name) + 6) == name + b"/rest\0"

        for parent, name, target in ((root, b"dev", devdir), (root, b"sbin", sbin), (root, b"usr", usr),
                                     (sbin, b"launchd", launchd), (usr, b"lib", lib), (lib, b"dyld", dyld)):
            lookup(parent, name, target)
            lookup(parent, name, target)  # use the cached vnode
            for bad in (name.upper(), name[:-1], name + b"x", name + b"\0"):
                lookup(parent, bad)
            lookup(parent, name, operation=1)
        for parent, name in ((root, b"launchd"), (root, b"dyld"), (sbin, b"dyld"), (usr, b"dyld"),
                             (lib, b"launchd"), (root, b"lib")):
            lookup(parent, name)
        lookup(root, b"System", system)
        lookup(root, b"system")
        lookup(usr, b"System")
        if has_link:
            put(args, "4Q", 0, vnode[system], cache, 0)
            for move_error in (0, 14):
                assert call("_a8_pair_readlink", args) == move_error
            put(args, "4Q", 0, vnode[launchd], cache, 0)
            assert call("_a8_pair_readlink", args) == 45
            print("Linked /System symlink and readlink error propagation passed")
        for node in nodes:
            for mode, error in ((1, 0), (2, 30), (3, 30), (0x401, 30)):
                put(args, "4Q", 0, vnode[node], mode, 0)
                assert call("_a8_pair_open", args) == error
            assert call("_a8_pair_close", args) == 0
            put(args, "4Q", 0, vnode[node], attrs, 0)
            assert call("_mockfs_getattr", args) == 0
            assert struct.unpack("<4Q", cpu.mem_read(attrs + 32, 32)) == (lengths.get(node, 0),) * 4
            assert word(attrs + 76) & 0xffff == 0o555
        for file_node, start, end in ((launchd, 0, DYLD_OFFSET), (dyld, DYLD_OFFSET, SIZE)):
            vp, size = vnode[file_node], lengths[file_node]
            for offset in range(0, size, 4096):
                put(args, "9Q", 0, vp, offset, SIZE, out, out + 8, 0, 1, 0)
                assert call("_mockfs_blockmap", args) == 0
                assert (word(out), word(out + 8)) == ((start + offset) // sector, end - start - offset)
                pages.append((start + offset, word(out)))
            for pos, flag in ((1, 1), (size, 1), (1 << 63, 1), (end - start, 1), (0, 2)):
                put(args, "9Q", 0, vp, pos, 4096, out, out + 8, 0, flag, 0)
                assert call("_mockfs_blockmap", args) == (30 if flag == 2 else 22)
            for cluster_error in (0, 5):
                cluster.clear()
                put(args, "4Q", 0, vp, cache, 0)
                assert call("_mockfs_read", args) == cluster_error
                for offset in range(0, size, page_bytes):
                    put(args, "7Q", 0, vp, cache, 0, offset, page_bytes, 0)
                    assert call("_mockfs_pagein", args) == cluster_error
                assert cluster == ["_cluster_read"] + ["_cluster_pagein"] * ((size + page_bytes - 1) // page_bytes)
        print(f"Linked md0 at {sector} bytes per sector: {len(cases)} mounts, exact paths, read-only "
              f"opens and {len(pages)} 4 KiB block maps and {page_bytes}-byte page-ins passed")
    check_memdev(cpu, symbols, disk, requests)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("boot", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    exercise(args.kernel.read_bytes(), args.boot.read_bytes(), args.directory)
