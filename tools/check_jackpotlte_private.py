"""Check the PID 1 private cache layout against the linked HFSX reader.

Emulate only the VM windows that the diagnostic may read. Leave the space
unmapped until PID 1 closes all descriptors. The real XNU munmap argument
checks run against a simulated deallocator.
"""
import struct

from unicorn import UC_PROT_READ
from unicorn.arm64_const import UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5


FAULTS = ("absent", "present", "changed", "query", "zero", "reserve", "unaligned",
          "open", "close", "map", "range", "segment", "release")


def linked_region_query(data):
    """Exercise the linked region query and address lookup with synthetic VM state."""
    from unicorn import UC_HOOK_CODE
    from unicorn.arm64_const import (UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP,
                                     UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2)
    from check_jackpotlte_console import ARGS, SLIDE, TOP, machine, parse_macho, read_symbols

    cpu = machine(data, parse_macho(data)["segments"])
    sym = {k: v - SLIDE for k, v in read_symbols(data)[1].items()}
    task, region, output, stop = ARGS + 512, ARGS + 128, ARGS + 64, ARGS + 3072
    # Avoid the kernel's hardware console while testing the error paths.
    cpu.mem_write(sym['_shared_region_trace_level'], bytes(4))
    seen = []

    def service(mu, addr, size, name):
        seen.append(name)
        x0, x1, x2 = (mu.reg_read(r) for r in (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2))
        result = 0
        if name == "_current_task":
            result = task
        elif name == "_task_get_64bit_addr":
            assert x0 == task
            result = 1
        elif name == "_vm_shared_region_get":
            assert x0 == task
            result = 0 if case == "absent" else region
        elif name == "_vm_shared_region_deallocate":
            assert x0 == region
        elif name == "_copyout":
            assert x1 == output and x2 == 8
            if case == "bad-output":
                result = 14
            else:
                mu.mem_write(output, bytes(mu.mem_read(x0, 8)))
        else:
            assert name in ("_lck_mtx_lock", "_lck_mtx_unlock")
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_current_task", "_task_get_64bit_addr", "_vm_shared_region_get",
                 "_vm_shared_region_deallocate", "_lck_mtx_lock", "_lck_mtx_unlock", "_copyout"):
        cpu.hook_add(UC_HOOK_CODE, service, name, begin=sym[name], end=sym[name])
    for case, error in (("absent", 22), ("empty", 12), ("populated", 0), ("bad-output", 14)):
        seen.clear()
        cpu.mem_write(ARGS, struct.pack("<Q", output))
        cpu.mem_write(output, bytes(8))
        # DEVELOPMENT arm64 sr_ref_count, sr_first_mapping and sr_base_address.
        cpu.mem_write(region, struct.pack("<I", 1))
        first = -1 if case == "empty" else 0x4000
        cpu.mem_write(region + 0x30, struct.pack("<qQ", first, 0x180000000))
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.reg_write(UC_ARM64_REG_X0, 0)
        cpu.reg_write(UC_ARM64_REG_X1, ARGS)
        cpu.reg_write(UC_ARM64_REG_X2, 0)
        cpu.emu_start(sym["_shared_region_check_np"], stop, count=1000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        assert cpu.reg_read(UC_ARM64_REG_X0) == error, (case, seen)
        assert cpu.mem_read(output, 8) == struct.pack("<Q", 0 if error else 0x180004000)
        assert seen.count("_copyout") == int(case in ("populated", "bad-output"))
        for call in ("_lck_mtx_lock", "_lck_mtx_unlock", "_vm_shared_region_deallocate"):
            assert seen.count(call) == int(case != "absent")
    print("Linked region query passed absent, empty, populated and copyout failure cases")


class PrivateCache:
    SPAN = 0xaade4000

    def __init__(self, image, cache, fault, granule, top):
        self.cache, self.fault, self.granule = cache, fault, granule
        self.output = top - 9232 + 2800
        self.base = 0x400000000 + (4096 if fault == "unaligned" else 0)
        self.active = self.open = self.reserved = self.released = False
        self.member = self.index = self.queries = 0
        self.pages = {}
        assert len(cache.ranges) == 51 and len(cache.edges) == 119
        end = 0
        for member, relative, size, start in cache.ranges:
            assert 0 < size and not (relative | size | start) % 16384
            assert end <= relative and start + size <= cache[member][1]
            end = relative + size
            for delta in (0, size - 16384):
                self.pages[relative + delta] = cache.windows[member, start + delta]
        assert end == self.SPAN
        self.range_page = min(self.pages)
        self.segment_page = min(set(cache.edges.values()) - self.pages.keys())
        for key, relative in cache.edges.items():
            assert self.pages.setdefault(relative, cache.windows[key]) == cache.windows[key]
        rows = b"".join(struct.pack("<4I", *r) for r in cache.ranges)
        offsets = b"".join(struct.pack("<I", a) for a in cache.edges.values())
        assert image.count(rows + offsets) == 1

    def mark(self, cpu, report):
        if report == b"A8V 377\n":
            assert not self.active
            self.active = True
        if report != b"A8V 366\n":
            return
        assert self.reserved and not self.open and not self.released
        assert self.member == 43 and self.index == 51
        for offset, data in self.pages.items():
            if ((self.fault == "range" and offset == self.range_page) or
                    (self.fault == "segment" and offset == self.segment_page)):
                data = bytes([data[0] ^ 1]) + data[1:]
            cpu.mem_map(self.base + offset, 16384, UC_PROT_READ)
            cpu.mem_write(self.base + offset, data)

    def call(self, cpu, nr, x0, x1, x2):
        fault = self.fault
        if nr == 294:
            assert x0 == self.output and cpu.mem_read(x0, 8) == bytes(8)
            assert self.queries == int(self.released)
            self.queries += 1
            if fault in ("present", "changed", "zero"):
                addr = 0 if fault == "zero" else 0x180000000
                if fault == "changed" and self.released:
                    addr += 16384
                cpu.mem_write(x0, struct.pack("<Q", addr))
                return 0, False, 0
            return 0, True, {"absent": 22, "query": 14}.get(fault, 12)
        assert self.queries == 1 and not self.released
        if nr == 197:
            flags, fd, offset = (cpu.reg_read(r) for r in
                                 (UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5))
            if not self.reserved:
                assert (x0, x1, x2, flags, fd, offset) == (0, self.SPAN, 0, 0x1002, 2**64-1, 0)
                self.reserved = fault != "reserve"
                return self.base, not self.reserved, 12
            assert self.open and (x2, flags, fd) == (1, 0x12, 8)
            assert (self.member, x0 - self.base, x1, offset) == self.cache.ranges[self.index]
            self.index += 1
            return x0, fault == "map" and self.member == 41, 12
        assert self.reserved
        if nr == 5:
            assert not self.open and x1 == x2 == 0
            assert bytes(cpu.mem_read(x0, 112)).split(b"\0")[0] == self.cache[self.member][0]
            self.open = not (fault == "open" and self.member == 27)
            return 8, not self.open, 2
        if nr == 6:
            assert self.open and x0 == 8
            self.open = False
            self.member += 1
            return 0, fault == "close" and self.member == 29, 5
        assert nr == 73 and not self.open and (x0, x1) == (self.base, self.SPAN)
        errno = self.cache.munmap(x0, x1, self.granule)
        assert errno == (22 if fault == "unaligned" and self.granule == 16384 else 0)
        self.released = not errno and fault != "release"
        if self.released and self.index == 51 and self.member == 43:
            for offset in self.pages:
                cpu.mem_unmap(self.base + offset, 16384)
        return 0, not self.released, errno or 5

    def reports(self):
        assert self.active and not self.open
        f = self.fault
        status = {"absent": 362, "present": 363, "changed": 363, "query": 364, "zero": 364}
        stages = [377, status.get(f, 361)]
        member_errors = {"open": 271, "close": 287, "map": 414}
        if f == "reserve":
            stages.append(371)
        elif f == "unaligned":
            stages += [372, 375 if self.granule == 16384 else 369]
        elif f not in ("query", "zero"):
            stages.append(365)
            if f in member_errors:
                stages += [b"A8C %03d\n" % member_errors[f], 369]
            elif f == "range":
                stages += [366, 373, 369]
            elif f == "segment":
                stages += [366, 367, 374, 369]
            elif f == "release":
                stages += [366, 367, 368, 375]
            else:
                stages += [366, 367, 368, 369, 376 if f == "changed" else 370]
        assert self.queries == 1 + int(stages[-1] in (370, 376))
        assert self.released == (369 in stages)
        return [b"A8V %03d\n" % s if isinstance(s, int) else s for s in stages]
