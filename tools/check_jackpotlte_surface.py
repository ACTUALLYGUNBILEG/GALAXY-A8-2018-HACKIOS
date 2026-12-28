"""Check packed BGRA metadata with the PC copy of 20H392 and linked A8 scanout.

Use the output of test_jackpotlte_surface.c. Exercise the original IOSurface
client setup, constructor and accessors with synthetic IOKit replies. Run
the linked driver with simulated descriptor and registry methods. No live
client, IOSurfaceRoot, task mapping, compositor or physical display is used.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE, UC_PROT_READ, UC_PROT_EXEC
from unicorn.arm64_const import UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X6

from check_jackpotlte_cache_reads import Catalog, image_table, cache_members
from check_jackpotlte_console import ARGS, SLIDE, TOP, machine, parse_macho, read_symbols
from check_jackpotlte_panel import REGS, cache_bytes
from mkadt_jackpotlte import FB_WIDTH, FB_HEIGHT, FB_SIZE

BASE = 0x1a397f000
IVAR = 0x1dd6a68a8
ADDRESS = 0x500000000
PITCH = 4352
LENGTH = (PITCH * FB_HEIGHT + 16383) & ~16383
BGRA = 0x42475241
REPLY, OBJ, CLIENT, STOP = (0x30000000 + i * 4096 for i in range(4))
GETTERS = {
    "id": (0x1658, 0x103), "width": (0x273c, FB_WIDTH), "height": (0x1b48, FB_HEIGHT),
    "stride": (0x3c98, PITCH), "base": (0x43fc, ADDRESS), "planes": (0x1b64, 0),
    "format": (0x2044, BGRA), "bytes": (0x4f80, 4), "length": (0x2060, LENGTH),
    "element_width": (0x5de4, 1), "element_height": (0x1bac, 1),
}


def framework(reader):
    main, members, forks = cache_members(reader)
    path = "/System/Library/Frameworks/IOSurface.framework/IOSurface"
    assert image_table(main)[path] == BASE

    code = cache_bytes(reader, members, forks, BASE, 0x17000, 5)
    assert hashlib.sha256(code).hexdigest() == "d303c0d45bc28e907afb00c9e7f5456aa6279155b481051a2415266e3868604a"
    offset = cache_bytes(reader, members, forks, IVAR, 4, 1)
    assert offset == struct.pack("<I", 8)
    return code, offset


def requests(code, reply):
    """Run the framework's service lookup and first two IOKit calls on PC fixtures."""
    from unicorn.arm64_const import UC_ARM64_REG_X7
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    shared, island = 0x1e1ddd000, 0x1a9436000
    cpu.mem_map(BASE, len(code), UC_PROT_READ | UC_PROT_EXEC)
    cpu.mem_write(BASE, code)
    cpu.mem_map(island, 4096, UC_PROT_READ | UC_PROT_EXEC)
    cpu.mem_map(shared, 4096)
    cpu.mem_map(REPLY, 0x10000)
    for page, off, addr, value in ((0x1dacba000, 0xfa0, CLIENT, 0x100),
                                   (0x1dac9c000, 0xbe8, CLIENT + 8, 0x103),
                                   (0x1dac9a000, 0xd8, CLIENT + 16, 0x4242)):
        cpu.mem_map(page, 4096, UC_PROT_READ)
        cpu.mem_write(page + off, struct.pack("<Q", addr))
        cpu.mem_write(addr, struct.pack("<Q", value))
    top = REPLY + 0x10000
    regs = REGS + (UC_ARM64_REG_X6, UC_ARM64_REG_X7)

    def word(ptr):
        return struct.unpack("<Q", cpu.mem_read(ptr, 8))[0]

    def until(pc, target):
        cpu.emu_start(pc, target, count=300)
        assert cpu.reg_read(UC_ARM64_REG_PC) == target
        return tuple(cpu.reg_read(r) for r in regs)

    def resume(value, target):
        cpu.reg_write(REGS[0], value)
        return until(cpu.reg_read(UC_ARM64_REG_LR), target)

    # Start after the CF dictionary setup, before IOServiceNameMatching.
    cpu.reg_write(UC_ARM64_REG_SP, top - 0xa0)
    args = until(BASE + 0x4c8c, island + 0xa10)
    assert cpu.mem_read(args[0], 18) == b"IOCoreSurfaceRoot\0"
    assert resume(OBJ, island + 0xa04)[:2] == (0x100, OBJ)
    assert resume(0x203, island + 0xa1c)[:4] == (0x203, 0x103, 0, shared + 0x1c0)
    cpu.mem_write(shared + 0x1c0, struct.pack("<I", 0x303))
    assert resume(0, island + 0x95c) == (0x303, 13, 0, 0, 0, 0, 0, 0)
    sp = cpu.reg_read(UC_ARM64_REG_SP)
    out, n = word(sp), word(sp + 8)
    assert (out, word(n)) == (shared + 0x1cc, 24)
    cpu.mem_write(out + 22, struct.pack("<H", 1))
    resume(0, BASE + 0x4f28)

    # The dictionary and CFData objects are opaque stand-ins. No serializer
    # or driver executes here. Validate the byte count and pointer forwarding.
    cpu.reg_write(UC_ARM64_REG_SP, top)
    cpu.reg_write(REGS[0], 0)
    cpu.reg_write(REGS[1], OBJ)
    assert until(BASE + 0x207c, island + 0x92c)[:2] == (OBJ, 1)
    assert resume(OBJ + 16, island + 0xe78)[:2] == (shared + 0x138, BASE + 0x4648)
    assert resume(0, island + 0x728)[0] == OBJ + 16
    assert resume(REPLY, island + 0x734)[0] == OBJ + 16
    args = resume(0x84, island + 0x95c)
    assert args[:2] == (0x303, 0) and word(args[2]) == 0
    assert args[3:] == (1, REPLY, 0x84, 0, 0)
    sp = cpu.reg_read(UC_ARM64_REG_SP)
    out, n = word(sp), word(sp + 8)
    assert (out, n, word(n)) == (sp + 0x20, sp + 0x10, len(reply))
    cpu.mem_write(out, reply)
    assert resume(0, island + 0x848)[0] == OBJ + 16
    assert resume(0, BASE + 0x1bc8)[0] == out and cpu.mem_read(out, len(reply)) == reply
    print("20H392 requested IOCoreSurfaceRoot by name, type 0, selector 13 then 0, 24 and 2664 bytes")


def metadata(code, offset, reply):
    # Validate the complete fixture before presenting it to the framework.
    expected = bytearray(0xa68)
    struct.pack_into("<Q", expected, 0, ADDRESS)
    struct.pack_into("<7I", expected, 0x18, 0x103, LENGTH, FB_WIDTH, FB_HEIGHT, PITCH, 0, BGRA)
    struct.pack_into("<HBB", expected, 0x40, 4, 1, 1)
    assert reply == expected
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.mem_map(BASE, len(code), UC_PROT_READ | UC_PROT_EXEC)
    cpu.mem_write(BASE, code)
    cpu.mem_map(IVAR & ~4095, 4096, UC_PROT_READ)
    cpu.mem_write(IVAR, offset)
    cpu.mem_map(REPLY, 0x10000)
    cpu.mem_write(REPLY, reply)
    cpu.mem_write(OBJ + 8, struct.pack("<Q", CLIENT))
    cpu.mem_map(0x1a9436000, 4096, UC_PROT_READ | UC_PROT_EXEC)
    calls = []

    def stub(mu, pc, size, label):
        x, y, n = (mu.reg_read(r) for r in REGS[:3])
        if label == "allocate":
            assert x == 0x150
            result = CLIENT
        elif label == "mutex":
            assert (x, y) == (CLIENT + 0x20, 0)
            result = 0
        else:
            assert (x, y, n) == (CLIENT + 0x68, REPLY, 0xe8)
            mu.mem_write(x, bytes(mu.mem_read(y, n)))
            result = x
        calls.append(label)
        mu.reg_write(REGS[0], result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for entry, label in ((0x1a39904b4, "allocate"), (0x1a9436e54, "mutex"), (0x1a39904c0, "copy")):
        cpu.hook_add(UC_HOOK_CODE, stub, label, begin=entry, end=entry)

    def call(entry, arg):
        cpu.reg_write(REGS[0], arg)
        cpu.reg_write(UC_ARM64_REG_SP, REPLY + 0x10000)
        cpu.reg_write(UC_ARM64_REG_LR, STOP)
        cpu.emu_start(BASE + entry, STOP, count=160)
        assert cpu.reg_read(UC_ARM64_REG_PC) == STOP and cpu.reg_read(UC_ARM64_REG_SP) == REPLY + 0x10000
        return cpu.reg_read(REGS[0])

    assert call(0x1bc8, REPLY) == CLIENT
    assert calls == ["allocate", "mutex", "copy"]
    values = {}
    for key, (entry, expected) in GETTERS.items():
        values[key] = call(entry, OBJ)
        assert values[key] == expected, (key, values[key], expected)
    assert bytes(cpu.mem_read(REPLY, len(reply))) == reply
    print("20H392 client setup and 11 IOSurface accessors agree with the packed A8 layout")
    return values


def ownership(kernel):
    """Exercise the linked driver and descriptor lifetimes with simulated IOKit calls.

    Offsets are for the A8 DEVELOPMENT ABI. The actual pixel loops are
    tested separately in transfer(). No task, physical page or port is used.
    """
    sym = {name: addr - SLIDE for name, addr in read_symbols(kernel)[1].items()}
    if "_a8_surface_check" not in sym:
        return
    table = ARGS + 0x200
    service, buffer, mapping, dictionary, lock, pixels = (ARGS + n for n in
        (0x10, 0xb0, 0xc0, 0xd0, 0xe0, 0xf0))
    stop = ARGS + 0xff0
    cpu = machine(kernel, parse_macho(kernel)["segments"])

    def store(ptr, value):
        cpu.mem_write(ptr, struct.pack("<Q", value))

    for obj in (service, buffer, mapping, dictionary):
        store(obj, table)
    store(service + 0x88, lock)
    store(table + 0x540, sym["__ZN9A8Display7presentEP24IOBufferMemoryDescriptorjjjjj"])
    callbacks = {}
    for offset, name in ((0x28, "release"), (0xb0, "length"), (0x140, "capacity"), (0x150, "bytes"),
                         (0xe8, "map"), (0x88, "map_size"), (0x78, "address")):
        entry = ARGS + 0xa00 + offset
        store(table + offset, entry)
        callbacks[entry] = name
    for name, key in (("__ZN9IOService15serviceMatchingEPKcP12OSDictionary", "match"),
                      ("__ZN9IOService19copyMatchingServiceEP12OSDictionary", "copy"),
                      ("__ZN15OSMetaClassBase12safeMetaCastEPKS_PK11OSMetaClass", "cast"),
                      ("__ZNK9IOService10isInactiveEv", "inactive"),
                      ("__ZN24IOBufferMemoryDescriptor12withCapacityEmjb", "allocate")):
        callbacks[sym[name]] = key
    for key in ("_bzero", "_lck_mtx_lock", "_lck_mtx_unlock", "_a8_scanout_frame", "_a8_scanout_present"):
        callbacks[sym[key]] = key

    def handler(mu, pc, size, key):
        args = tuple(mu.reg_read(reg) for reg in REGS + (UC_ARM64_REG_X6,))
        x, y, n, compare = args[:4]
        value = 0
        calls.append(key)
        if key == "match":
            assert mu.mem_read(x, 20) == b"IOMobileFramebuffer\0" and not y
            value = dictionary
            live.add(value)
        elif key == "copy":
            assert x == dictionary
            value = 0 if case == "absent" else service
            if value:
                live.add(value)
        elif key == "cast":
            assert x == service
            value = service
        elif key == "inactive":
            assert x == service
            value = int(case == "inactive")
        elif key == "release":
            assert x in live and lock not in live
            live.remove(x)
        elif key == "allocate":
            assert (x, y, n) == (LENGTH, 2, 0) and live == {service}
            if case != "allocation":
                value = buffer
                live.add(value)
        elif key in ("length", "capacity"):
            assert x == buffer and x in live
            value = LENGTH - int(case == key)
        elif key == "bytes":
            assert (x, y, n) == (buffer, 0, LENGTH)
            value = 0 if case == key else pixels
        elif key == "_bzero":
            assert (x, y) == (pixels, LENGTH)
        elif key == "_a8_scanout_frame":
            phase = calls.count(key)
            assert (x, y, n, compare) == (pixels, LENGTH, PITCH, int(phase != 1))
            assert live == {service, buffer}
            value = int(case != ("capture", "race", "changed")[phase - 1])
        elif key == "map":
            assert (x, y) == (buffer, 0x1000) and calls.count("_a8_scanout_frame") == 2
            if case != key:
                value = mapping
                live.add(value)
        elif key == "_lck_mtx_lock":
            assert x == lock and lock not in live
            live.add(lock)
        elif key == "_lck_mtx_unlock":
            assert x == lock
            live.remove(lock)
        elif key in ("map_size", "address"):
            assert x == mapping and mapping in live and lock in live
            value = pixels if key == "address" else LENGTH - int(case == key)
        else:
            assert key == "_a8_scanout_present" and live == {service, buffer, lock, mapping}
            assert args == (pixels, LENGTH, PITCH, 0, 0, FB_WIDTH, FB_HEIGHT)
            value = int(case != "transfer")
        mu.reg_write(REGS[0], value)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for entry, key in callbacks.items():
        cpu.hook_add(UC_HOOK_CODE, handler, key, begin=entry, end=entry)
    for case, expected in (("ok", 480), ("allocation", 481), ("capacity", 481), ("length", 481),
                           ("bytes", 481), ("capture", 482), ("map", 483), ("map_size", 483),
                           ("offline", 483), ("transfer", 483), ("changed", 484), ("absent", 485),
                           ("inactive", 485), ("race", 486)):
        live, calls = set(), []
        cpu.mem_write(service + 0x90, bytes([int(case != "offline")]))
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.emu_start(sym["_a8_surface_check"], stop, count=2000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        assert not live and cpu.reg_read(REGS[0]) == expected, (case, live, calls)
        assert calls.count("_a8_scanout_present") == int(case in ("ok", "transfer", "changed"))
    print("Linked A8Display released all simulated resources in 14 success and failure cases")


def transfer(kernel, values):
    """Use the values returned by Apple's getters as input to linked ARM64 code."""
    sym = {name: addr - SLIDE for name, addr in read_symbols(kernel)[1].items()}
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    alias, decon, stop = 0x60000000, ARGS + 2048, ARGS + 1024
    source, length = values["base"], values["length"]
    w, h, pitch = values["width"], values["height"], values["stride"]
    cpu.mem_map(source, length, UC_PROT_READ)
    cpu.mem_map(alias, FB_SIZE)
    cpu.mem_write(sym["_a5_fb"], struct.pack("<Q", alias))
    cpu.mem_write(sym["_a5_decon"], struct.pack("<Q", decon))
    cpu.mem_write(alias, b"\xa5" * FB_SIZE)
    # Each input row is distinct. Check against a separately packed output.
    row = bytes(range(256)) * ((pitch + 255) // 256)
    data = bytearray(b"\x5a" * length)
    expected = bytearray(b"\xa5" * FB_SIZE)
    visible = w * values["bytes"]
    for y in range(h):
        pattern = struct.pack("<I", y) + row[:visible - 8] + struct.pack("<I", ~y & 0xffffffff)
        data[y * pitch:y * pitch + visible] = pattern
        expected[y * visible:(y + 1) * visible] = pattern
    cpu.mem_write(source, bytes(data))

    def present(size):
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        for r, v in zip(REGS + (UC_ARM64_REG_X6,), (source, size, pitch, 0, 0, w, h)):
            cpu.reg_write(r, v)
        cpu.emu_start(sym["_a8_scanout_present"], stop, count=25_000_000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        return cpu.reg_read(REGS[0])

    assert present((h - 1) * pitch + visible - 1) == 0
    assert cpu.mem_read(alias, FB_SIZE) == b"\xa5" * FB_SIZE
    assert cpu.mem_read(decon + 0x60, 4) == bytes(4)
    assert present(length) == 1
    assert cpu.mem_read(alias, FB_SIZE) == expected
    assert cpu.mem_read(decon + 0x60, 4) == struct.pack("<I", 0x8000000f)
    if "_a8_scanout_frame" in sym:
        snapshot = 0x520000000
        cpu.mem_map(snapshot, length)
        cpu.mem_write(snapshot, b"\x5a" * length)

        def readback(size, compare):
            cpu.reg_write(UC_ARM64_REG_SP, TOP)
            cpu.reg_write(UC_ARM64_REG_LR, stop)
            for r, v in zip(REGS, (snapshot, size, pitch, compare)):
                cpu.reg_write(r, v)
            cpu.emu_start(sym["_a8_scanout_frame"], stop, count=60_000_000)
            assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
            return cpu.reg_read(REGS[0])

        assert readback((h - 1) * pitch + visible - 1, 0) == 0
        assert cpu.mem_read(snapshot, length) == b"\x5a" * length
        assert readback(length, 0) == 1 and cpu.mem_read(snapshot, length) == data
        assert readback(length, 1) == 1
        last = w * h * 4 - 1
        cpu.mem_write(alias + last, bytes([expected[last] ^ 1]))
        assert readback(length, 1) == 0
        assert cpu.mem_read(snapshot, length) == data
        cpu.mem_write(alias + last, bytes([expected[last]]))
        assert cpu.mem_read(alias, FB_SIZE) == expected
        print("Linked frame capture, comparison, short buffer and final-byte mismatch checks passed")
    print(f"Emulated A8 scanout matched {w*h:,} pixels, {pitch} to {visible} bytes per row, tail intact")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("record", type=Path)
    args = parser.parse_args()
    if not __debug__ or not args.reference.is_file() or args.reference.stat().st_size != 16 << 30:
        parser.error("enable assertions and supply the local 16 GiB 20H392 HFSX image")
    if not args.record.is_file() or args.record.stat().st_size != 0xa68:
        parser.error("expected one 2664-byte layout from test_jackpotlte_surface.c")
    kernel = args.kernel.read_bytes()
    with args.reference.open("rb") as image:
        code, offset = framework(Catalog(kernel, image))
    reply = args.record.read_bytes()
    values = metadata(code, offset, reply)
    requests(code, reply)
    ownership(kernel)
    transfer(kernel, values)


if __name__ == "__main__":
    main()
