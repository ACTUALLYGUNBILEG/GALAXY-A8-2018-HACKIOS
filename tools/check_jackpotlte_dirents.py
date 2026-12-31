#!/usr/bin/env python3
"""Feed the private C startup reader's dirents to the linked ARM64 vnode_readdir64.

Simulate vnode dispatch, allocation and uio. Compare the converted records
with names, IDs and modes independently decoded from the private fixture.
No mounting, phone access or execution of the files on the startup disk.
"""
import argparse
from pathlib import Path
import posixpath
import stat
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
    UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_LR, UC_ARM64_REG_SP, UC_ARM64_REG_PC,
)

from check_jackpotlte_console import machine, read_symbols, ARGS, TOP, SLIDE
from check_jackpotlte_startup_files import parse
from mkpayload_jackpotlte import parse_macho


def directory_batches(nodes, stream):
    paths = ["", *nodes]
    ids = {path: i for i, path in enumerate(paths)}
    for i, path in enumerate(paths):
        if i and not stat.S_ISDIR(nodes[path].mode):
            continue
        assert len(stream) >= 4 and struct.unpack_from("<I", stream)[0] == i
        stream = stream[4:]
        parent = posixpath.dirname(path).rstrip("/")
        items = [(i + 2, 4, "."), (ids[parent] + 2, 4, "..")]
        for child, value in nodes.items():
            if posixpath.dirname(child).rstrip("/") == path:
                items.append((ids[child] + 2, value.mode >> 12, posixpath.basename(child)))
        records = []
        for item in items:
            length = struct.unpack_from("<H", stream, 4)[0]
            assert 12 <= length <= 88 and not length % 4 and len(stream) >= length
            records.append((stream[:length], item))
            stream = stream[length:]
        assert stream[:4] == bytes(4)
        stream = stream[4:]
        yield records
    assert not stream


def check(kernel, nodes, stream):
    symbols = {name: value - SLIDE for name, value in read_symbols(kernel)[1].items()}
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    vp, mp, table, user, temp = (ARGS + i * 256 for i in range(5))
    buffer, output, stop = ARGS + 1280, ARGS + 2048, ARGS + 3800
    cpu.mem_write(vp + 0xd8, struct.pack("<Q", mp))
    cpu.mem_write(mp + 0x30, struct.pack("<Q", table))
    regs = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
            UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5)
    converted = []
    capacity = 1024
    limit = capacity * 3 // 8

    def service(mu, addr, size, name):
        nonlocal used
        a, b, c = (mu.reg_read(r) for r in regs[:3])
        result = 0
        if name == "_uio_resid":
            assert a in (temp, user)
            result = capacity if a == user else limit - len(batch)
        elif name == "_kalloc_ext":
            assert b == limit
            result = buffer
        elif name == "_uio_create":
            result = temp
        elif name == "_uio_addiov":
            assert (a, b, c) == (temp, buffer, limit)
        elif name == "_VNOP_READDIR":
            assert (a, b, c) == (vp, temp, 0)
            assert struct.unpack("<Q", mu.mem_read(temp + 24, 8))[0] == offset
            mu.mem_write(buffer, batch)
            mu.mem_write(temp + 24, struct.pack("<Q", offset + len(batch)))
        elif name == "_kalloc_type_impl_internal":
            result = output
        elif name == "_bzero":
            assert a == output and b <= 128
            mu.mem_write(a, bytes(b))
        elif name == "_memmove":
            assert a == output + 21 and buffer <= b <= buffer + len(batch) - c and c <= 80
            mu.mem_write(a, bytes(mu.mem_read(b, c)))
            result = a
        elif name == "_uiomove":
            assert a == output and c == user and 24 <= b <= 128 and b % 8 == 0
            used += b
            assert used <= capacity
            if fail_copy:
                result = 14
            else:
                data = bytes(mu.mem_read(a, b))
                ino, seek, length, n, kind = struct.unpack_from("<QQHHB", data)
                assert seek == 0 and length == b and n < b - 21 and not any(data[21 + n:])
                converted.append((ino, kind, data[21:21 + n].decode("ascii")))
                mu.mem_write(user + 24, struct.pack("<Q", offset + used))
        elif name == "_printf":
            assert malformed
        else:
            assert name in ("_uio_free", "_kfree_ext", "_kfree_type_impl_internal")
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_uio_resid", "_kalloc_ext", "_uio_create", "_uio_addiov", "_VNOP_READDIR",
                 "_kalloc_type_impl_internal", "_bzero", "_memmove", "_uiomove", "_printf",
                 "_uio_free", "_kfree_ext", "_kfree_type_impl_internal"):
        cpu.hook_add(UC_HOOK_CODE, service, name, begin=symbols[name], end=symbols[name])

    def convert():
        nonlocal used
        used = 0
        converted.clear()
        cpu.mem_write(user + 24, struct.pack("<Q", offset))
        for reg, val in zip(regs, (vp, user, 0, 0, 0, 0)):
            cpu.reg_write(reg, val)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.emu_start(symbols["_vnode_readdir64"], stop, count=50000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop
        return cpu.reg_read(UC_ARM64_REG_X0), struct.unpack("<Q", cpu.mem_read(user + 24, 8))[0]

    used = calls = total = dirs = 0
    fail_copy = malformed = False
    for records in directory_batches(nodes, stream):
        offset = 0
        dirs += 1
        while records:
            batch, expected = b"", []
            while records and len(batch) + len(records[0][0]) <= limit:
                record, item = records.pop(0)
                batch += record
                expected.append(item)
            assert batch and convert() == (0, offset + len(batch))
            assert converted == expected
            calls += 1
            total += len(converted)
            offset += len(batch)
        batch = b""
        assert convert() == (0, offset) and not converted
    assert total == len(nodes) + 2 * dirs
    offset = 12
    batch = struct.pack("<IHBB4s", 2, 12, 4, 2, b"..")
    fail_copy = True
    assert convert() == (14, offset) and not converted
    fail_copy, malformed = False, True
    batch = batch[:7] + b"\x50" + batch[8:]
    assert convert() == (5, offset) and not converted
    print(f"Linked vnode_readdir64 matched {total} records in {calls} batches, "
          f"{dirs} EOFs, copy failure and malformed entry")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("disk", type=Path)
    parser.add_argument("records", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    check(args.kernel.read_bytes(), parse(args.disk.read_bytes()), args.records.read_bytes())
