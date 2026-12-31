"""Exercise the v55 and v56 diagnostic's arm64 paths using simulated XNU services."""
import struct

from unicorn import UC_PROT_READ, UC_PROT_WRITE
from unicorn.arm64_const import UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X6, UC_ARM64_REG_X7
from check_jackpotlte_target import SPRING_PATH


FAULTS = ("page16", "shifts", "map", "protect", "scratch", "unmap", "task", "reply",
          "thread", "tls", "allocate", "guard", "release", "receive", "send", "pid",
          "open", "missing", "fcntl", "mismatch", "close")
PLATFORM = 0x80000000
PATH = b"/dev/a8hx/sbin/launchd\0"


class Services:
    scratch = 0x580000000
    heap = 0x600000000
    comm = 0xfffff4000
    original = 0x12340000

    def __init__(self, top, fault):
        assert fault is None or fault in FAULTS
        self.sp = top - 9232
        self.fault = fault
        self.tls = self.original
        self.active = self.mapped = self.heap_live = self.open = False
        self.task = self.reply = False
        self.calls = []

    def start(self, mu):
        assert not self.active
        self.active = True
        mu.mem_map(self.comm, 16384, UC_PROT_READ)
        mu.mem_write(self.comm + 0x37, bytes([14 if self.fault == "page16" else 12]))
        mu.mem_write(self.comm + 0x25, bytes([12 if self.fault == "shifts" else 14]))

    def call(self, mu, nr, a, b, c):
        nr = nr - (1 << 64) if nr >> 63 else nr
        d, e, g = (mu.reg_read(reg) for reg in (UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5))
        self.calls.append(nr)
        fault = self.fault
        value, failed = 0, False
        if nr == 197:
            assert (a, b, c, d, e, g) == (0, 16384, 3, 0x1002, 2**64-1, 0)
            failed = fault == "map"
            if not failed:
                self.mapped = True
                value = self.scratch
                mu.mem_map(value, b, UC_PROT_READ | UC_PROT_WRITE)
        elif nr == 74:
            assert self.mapped and (a, b, c) == (self.scratch, 16384, 1)
            assert mu.mem_read(a, 4) == struct.pack("<I", 0x55a8)
            failed = fault == "protect"
            if not failed:
                if fault == "scratch":
                    mu.mem_write(a, bytes(4))
                mu.mem_protect(a, b, UC_PROT_READ)
        elif nr == 73:
            assert self.mapped and (a, b) == (self.scratch, 16384)
            self.mapped = failed = fault == "unmap"
            if not failed:
                mu.mem_unmap(a, b)
        elif nr == -28:
            self.task = fault != "task"
            value = 0x103 if self.task else 0
        elif nr == -26:
            assert self.task
            self.reply = fault != "reply"
            value = 0x203 if self.reply else 0
        elif nr == 372:
            assert self.reply
            value = 0 if fault == "thread" else 0x301
        elif nr == PLATFORM:
            assert d in (2, 3)
            if d == 2:
                assert a == (self.sp + 1024 if self.tls == self.original else self.original)
                self.tls = a
            value = self.tls ^ (16 if fault == "tls" and self.tls != self.original else 0)
        elif nr == -10:
            assert self.task and self.reply and self.tls == self.original
            assert (a, b, c, d) == (0x103, self.sp + 2048, 0x44000, 0x3c000001)
            assert mu.mem_read(b, 8) == bytes(8)
            if fault == "allocate":
                value = 3
            else:
                self.heap_live = True
                mu.mem_map(self.heap, c, UC_PROT_READ | UC_PROT_WRITE)
                mu.mem_write(b, struct.pack("<Q", self.heap))
        elif nr == -14:
            assert self.heap_live and (a, b, c, d, e) == (0x103, self.heap + 0x40000, 0x4000, 1, 0)
            if fault == "guard":
                value = 2
            else:
                mu.mem_protect(b, c, 0)
        elif nr == -12:
            assert self.heap_live and (a, b, c) == (0x103, self.heap, 0x44000)
            if fault != "guard":
                assert mu.mem_read(b, 8) == struct.pack("<Q", b)
                assert mu.mem_read(b + 0x3fff8, 8) == struct.pack("<Q", b + 0x40000)
            if fault == "release":
                value = 4
            else:
                mu.mem_unmap(b, c)
                self.heap_live = False
        elif nr == -19:
            assert self.reply and self.task and (a, b, c, d) == (0x103, 0x203, 1, 0xffffffff)
            self.reply = fault == "receive"
            value = 15 if self.reply else 0
        elif nr == -18:
            assert self.task and (a, b) == (0x103, 0x103)
            self.task = fault == "send"
            value = 15 if self.task else 0
        elif nr == 20:
            value = 2 if fault == "pid" else 1
        elif nr == 5:
            assert not self.open and mu.mem_read(a, len(PATH)) == PATH and b == c == 0
            failed = fault == "open"
            self.open = not failed
            value = 9
        elif nr == 92:
            assert self.open and (a, b, c) == (9, 50, self.sp)
            failed = fault in ("missing", "fcntl")
            if not failed:
                mu.mem_write(c, PATH[:-1] + b"x\0" if fault == "mismatch" else PATH)
        elif nr == 6:
            assert self.open and a == 9
            self.open = False
            failed = fault == "close"
        else:
            raise AssertionError(f"unexpected service {nr}")
        return value, failed, 2 if fault == "missing" else 5

    def reports(self):
        f = self.fault
        assert self.active and not self.open and self.tls == self.original
        assert self.heap_live == (f == "release") and self.mapped == (f == "unmap")
        assert self.task == (f == "send") and self.reply == (f == "receive")
        result = [378, 382, {"page16": 384, "shifts": 385}.get(f, 383)]
        for stage, errors in (
            (386, {"map": 387, "protect": 388, "scratch": 388, "unmap": 389}),
            (390, {"task": 391, "reply": 391}),
            (392, {"thread": 393, "tls": 394}),
            (395, {"allocate": 396}),
            (397, {"guard": 398}),
            (445, {"release": 399, "receive": 446, "send": 446}),
            (447, {"open": 448, "missing": 449, "fcntl": 450, "mismatch": 451,
                   "close": 452, "pid": 454}),
        ):
            result.append(errors.get(f, stage))
            if f in errors:
                break
        else:
            assert self.calls == [197, 74, 73, -28, -26, 372, *([PLATFORM] * 5),
                                  -10, -14, -12, -19, -18, 20, 5, 92, 6]
            if f != "shifts":
                result.append(453)
        return [b"A8D %03d\n" % s for s in result]


IPC_FAULTS = ("spring_open", "spring_short", "spring_crc", "spring_eof", "spring_close",
              "task_again", "pinned", "transport", "complex", "size", "id", "retcode",
              "count", "audit_pid", "invalid_right", "double_release")
SPRING_INFO = (112960, "ea835980610a95591fb349bca077840fab7bdd663efaa11ef054d91bc2125475")


class IPCServices(Services):
    """Run the v56 caller. Emulate the MIG reply, never invoke host IPC."""

    def __init__(self, top, fault, spring):
        super().__init__(top, None if fault in IPC_FAULTS else fault)
        self.fault, self.spring = fault, spring
        self.sb_fd = False
        self.offset = self.extra = 0

    def call(self, mu, nr, a, b, c):
        n = nr - (1 << 64) if nr >> 63 else nr
        f = self.fault
        if n == 5 and not self.calls:
            assert b == c == 0 and mu.mem_read(a, len(SPRING_PATH)) == SPRING_PATH
            self.sb_fd = f != "spring_open"
            return 10, not self.sb_fd, 2
        if self.sb_fd:
            assert a == 10
            if n == 6:
                self.sb_fd = False
                return 0, f == "spring_close", 5
            assert n == 3 and (b, c) == (self.sp + 5120, 4096)
            block = self.spring[self.offset:self.offset + c]
            if not block and f == "spring_eof":
                block = b"x"
            if not self.offset:
                if f == "spring_short":
                    block = block[:-1]
                if f == "spring_crc":
                    block = bytes([block[0] ^ 1]) + block[1:]
            self.offset += len(block)
            if block:
                mu.mem_write(b, block)
            return len(block), False, 0
        if n == -28 and self.task:
            self.calls.append(n)
            self.extra = int(f != "task_again")
            return 0x103 if self.extra else 0, False, 0
        if n == -18:
            assert self.task and self.extra == 1 and (a, b) == (0x103, 0x103)
            self.calls.append(n)
            self.extra = int(f in ("send", "pinned"))
            return {"send": 15, "pinned": 20}.get(f, 0), False, 0
        if n == -47:
            self.calls.append(n)
            assert self.task and self.reply and not self.extra and a == self.sp
            args = tuple(mu.reg_read(r) for r in (UC_ARM64_REG_X3, UC_ARM64_REG_X4,
                         UC_ARM64_REG_X5, UC_ARM64_REG_X6, UC_ARM64_REG_X7))
            assert (b, c, *args) == (0x200000113, 40 << 32 | 0x1513, 0x203 << 32 | 0x103,
                                    3405 << 32, 0x203 << 32, 256, 1000)
            assert mu.mem_read(a, 40) == struct.pack("<6IQII", 0x1513, 40, 0x103, 0x203,
                                                    0, 3405, 1 << 32, 15, 8)
            if f == "transport":
                return 0x10004003, False, 0
            msg = [0, 72, 0, 0x203, 0, 3505, 0, 1, 0, 8, *([0] * 5), 1, 0, 0]
            bad = {"complex": (0, 1 << 31), "size": (1, 36), "id": (5, 3504),
                   "retcode": (8, 4), "count": (9, 7), "audit_pid": (15, 2)}
            if f in bad:
                index, value = bad[f]
                msg[index] = value
            mu.mem_write(a, struct.pack("<18I", *msg))
            return 0, False, 0
        if f == "double_release":
            self.fault = {-12: "release", -19: "receive"}.get(n)
        if f == "invalid_right" and n == -19:
            self.fault = "receive"
        ret = super().call(mu, nr, a, b, c)
        self.fault = f
        return (17, False, 0) if f == "invalid_right" and n == -19 else ret

    def reports(self):
        f = self.fault
        assert self.active and not self.open and not self.sb_fd and self.tls == self.original
        assert self.heap_live == (f in ("release", "double_release")) and self.mapped == (f == "unmap")
        assert self.task == (-28 in self.calls and f != "task")
        assert self.extra == int(f in ("send", "pinned"))
        assert self.reply == (f in ("receive", "invalid_right", "double_release"))
        if f not in ("spring_open", "spring_short", "spring_eof"):
            assert self.offset == SPRING_INFO[0]
        result = [378, 382, {"page16": 384, "shifts": 385}.get(f, 383),
                  {"spring_open": 456, "spring_short": 457, "spring_eof": 457,
                   "spring_crc": 457, "spring_close": 458}.get(f, 455)]
        for stage, errors in (
            (386, {"map": 387, "protect": 388, "scratch": 388, "unmap": 389}),
            (390, {"task": 391, "reply": 391}),
            (392, {"thread": 393, "tls": 394}),
            (459, {"task_again": 460, "send": 461, "pinned": 469}),
            (468, {}),
            (462, {"transport": 463, "complex": 464, "size": 464, "id": 464,
                   "retcode": 464, "count": 464, "audit_pid": 465}),
            (395, {"allocate": 396}),
            (397, {"guard": 398}),
        ):
            result.append(errors.get(f, stage))
            if f in errors:
                break
        if 395 in result:
            result.append(399 if f in ("release", "double_release") else 466)
            if f == "guard":
                result[-2:] = [466, 398]
        if 390 in result:
            result.append({"receive": 446, "double_release": 446, "invalid_right": 470}.get(f, 467))
        paths = {"open": 448, "missing": 449, "fcntl": 450, "mismatch": 451, "close": 452, "pid": 454}
        ok = f in (None, "page16")
        if ok or f in paths:
            result.append(445)
        if 390 in result or f == "reply":
            result.append(paths.get(f, 447))
        if ok:
            assert self.calls == [197, 74, 73, -28, -26, 372, *([PLATFORM] * 5),
                                  -28, -18, -47, -10, -14, -12, -19, 20, 5, 92, 6]
            result.append(453)
        return [b"A8D %03d\n" % s for s in result]


def linked_task_info(kernel):
    """Check #47 and run XNU's task_info MIG server with a synthetic task.

    The IPC layer expands 24-byte user headers to 32 bytes in the kernel.
    Exercise the actual request decoder and reply encoder, not port transport.
    """
    from unicorn import UC_HOOK_CODE
    from unicorn.arm64_const import (UC_ARM64_REG_LR, UC_ARM64_REG_SP, UC_ARM64_REG_PC,
                                    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2)
    from check_jackpotlte_console import ARGS, TOP, SLIDE, machine, parse_macho, read_symbols

    sym = {key: value - SLIDE for key, value in read_symbols(kernel)[1].items()}
    mu = machine(kernel, parse_macho(kernel)["segments"])
    argc, fn = struct.unpack("<B7xQ", mu.mem_read(sym["_mach_trap_table"] + 32 * 47, 16))
    assert argc == 8 and fn == sym["_mach_msg2_trap"] + SLIDE
    table = sym["_task_subsystem"]
    first, last = struct.unpack("<II", mu.mem_read(table + 8, 8))
    assert first <= 3405 < last
    fn, = struct.unpack("<Q", mu.mem_read(table + 32 + 40 * (3405 - first) + 8, 8))
    assert fn == sym["__Xtask_info_from_user"] + SLIDE
    reply, stop = ARGS + 512, ARGS + 2048
    calls = []

    def task_info(cpu, address, size, _):
        port, flavor, token, count = (cpu.reg_read(r) for r in (
            UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3))
        assert (port, flavor, token, count) == (0x103, 15, reply + 48, reply + 44)
        assert cpu.mem_read(count, 4) == struct.pack("<I", 8)
        cpu.mem_write(token, struct.pack("<8I", 0, 0, 0, 0, 0, 1, 0, 0))
        calls.append(flavor)
        cpu.reg_write(UC_ARM64_REG_X0, 0)
        cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_LR))

    target = sym["_task_info_from_user"]
    mu.hook_add(UC_HOOK_CODE, task_info, begin=target, end=target)
    for bits, size in ((0x1513, 40), (0x80001513, 48), (0x1513, 48)):
        calls.clear()
        mu.mem_write(ARGS, struct.pack("<IIQQIIQII", bits, size, 0x103, 0x203, 0, 3405, 1 << 32, 15, 8))
        mu.mem_write(reply, bytes(512))
        for reg, arg in ((UC_ARM64_REG_X0, ARGS), (UC_ARM64_REG_X1, reply),
                         (UC_ARM64_REG_LR, stop), (UC_ARM64_REG_SP, TOP)):
            mu.reg_write(reg, arg)
        mu.emu_start(fn - SLIDE, stop, count=500)
        assert mu.reg_read(UC_ARM64_REG_PC) == stop and mu.reg_read(UC_ARM64_REG_SP) == TOP
        ret, = struct.unpack("<i", mu.mem_read(reply + 40, 4))
        if size != 48 or bits >> 31:
            assert not calls and ret == -304
        else:
            assert calls == [15] and ret == 0
            length, = struct.unpack("<I", mu.mem_read(reply + 4, 4))
            assert length - 8 == 72 and struct.unpack("<I20xI", mu.mem_read(reply + 44, 28)) == (8, 1)
    print("Linked Mach #47, task_info 3405, request shape, reply size and PID field OK")


def linked_mach(kernel):
    """Run v55's five Mach RPC trap wrappers with a synthetic task and map."""
    from unicorn import UC_HOOK_CODE
    from unicorn.arm64_const import (UC_ARM64_REG_LR, UC_ARM64_REG_SP, UC_ARM64_REG_PC,
                                     UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2)
    from check_jackpotlte_console import ARGS, TOP, SLIDE, machine, parse_macho, read_symbols

    symbols = {name: value - SLIDE for name, value in read_symbols(kernel)[1].items()}
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    task, vm, space, output, stop = (ARGS + i for i in (256, 1280, 1536, 1792, 2048))
    cpu.mem_write(task + 0x50, struct.pack("<Q", vm))
    cpu.mem_write(task + 0x330, struct.pack("<Q", space))
    base = Services.heap
    seen = []

    def service(mu, address, size, name):
        a, b, c, d, e = (mu.reg_read(r) for r in (UC_ARM64_REG_X0, UC_ARM64_REG_X1,
                           UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4))
        seen.append(name)
        result = 0
        if name == "_port_name_to_current_task_noref":
            assert a == 0x103
            result = task
        elif name in ("_copyin", "_copyout"):
            assert c == 8 and (a if name == "_copyin" else b) == output
            mu.mem_write(b, bytes(mu.mem_read(a, c)))
        elif name == "_vm_map_kernel_flags_update_range_id":
            assert b == vm
        elif name == "_vm_map_enter":
            assert (a, c, d, e) == (vm, 0x44000, 0, 0x3c000000)
            assert mu.mem_read(b, 8) == bytes(8)
            assert struct.unpack("<I", mu.mem_read(mu.reg_read(UC_ARM64_REG_SP), 4))[0] == 3
            mu.mem_write(b, struct.pack("<Q", base))
        elif name == "_vm_map_protect":
            assert (a, b, c, d, e) == (vm, base + 0x40000, base + 0x44000, 0, 1)
        elif name == "_vm_map_remove_guard":
            assert (a, b, c) == (vm, base, base + 0x44000)
        elif name == "_mach_port_mod_refs":
            assert (a, b, c, d) == (space, 0x203, 1, 0xffffffff)
        elif name == "_mach_port_deallocate":
            assert (a, b) == (space, 0x103)
        else:
            raise AssertionError(name)
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_port_name_to_current_task_noref", "_copyin", "_copyout",
                 "_vm_map_kernel_flags_update_range_id", "_vm_map_enter", "_vm_map_protect",
                 "_vm_map_remove_guard", "_mach_port_mod_refs", "_mach_port_deallocate"):
        address = symbols[name]
        cpu.hook_add(UC_HOOK_CODE, service, name, begin=address, end=address)

    def trap(name, *args):
        seen.clear()
        cpu.mem_write(ARGS, struct.pack(f"<{len(args)+1}Q", 0x103, *args))
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.reg_write(UC_ARM64_REG_X0, ARGS)
        cpu.emu_start(symbols[f"__kernelrpc_mach_{name}_trap"], stop, count=1500)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        assert seen[0] == "_port_name_to_current_task_noref"
        return cpu.reg_read(UC_ARM64_REG_X0)

    for shift in (12, 14):
        cpu.mem_write(vm + 0x34, struct.pack("<H", shift))
        cpu.mem_write(output, bytes(8))
        assert trap("vm_allocate", output, 0x44000, 0x3c000001) == 0
        assert seen[1:] == ["_copyin", "_vm_map_kernel_flags_update_range_id", "_vm_map_enter", "_copyout"]
        assert cpu.mem_read(output, 8) == struct.pack("<Q", base)
        assert trap("vm_protect", base + 0x40000, 0x4000, 1, 0) == 0 and seen[-1] == "_vm_map_protect"
        assert trap("vm_deallocate", base, 0x44000) == 0 and seen[-1] == "_vm_map_remove_guard"
        assert trap("port_mod_refs", 0x203, 1, 0xffffffff) == 0 and seen[-1] == "_mach_port_mod_refs"
        assert trap("port_deallocate", 0x103) == 0 and seen[-1] == "_mach_port_deallocate"
    print("Linked Mach trap checks passed for 4 KiB and 16 KiB task maps")
