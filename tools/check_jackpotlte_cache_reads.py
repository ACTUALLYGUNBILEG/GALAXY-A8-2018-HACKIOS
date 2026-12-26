#!/usr/bin/env python3
"""Use the linked A8 catalog and fork reader for a 20H392 cache rehearsal.

The supplied PC image stands in for eMMC. Keep all paths and virtual
addresses in the host harness. No phone, code execution from the image,
shared-region mapping or claim of a working dynamic linker.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import zlib

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
    UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_SP, UC_ARM64_REG_PC,
    UC_ARM64_REG_LR,
)

from check_jackpotlte_console import ARGS, SLIDE, TOP, machine
from check_jackpotlte_libraries import dependencies, image_table
from check_jackpotlte_root import parse_macho, read_symbols
from inspect_jackpotlte_hfsx import IOS16_FILES, check_cache_layout, require


BASE = "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
PRIVATE = b"\0\0\0\0HFS+ Private Data"
REGS = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
        UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5)


class Catalog:
    """Run the kernel's ARM64 lookup and read routines against an identity extent."""
    def __init__(self, data, image):
        self.cpu = cpu = machine(data, parse_macho(data)["segments"])
        self.sym = sym = {k: v - SLIDE for k, v in read_symbols(data)[1].items()}
        self.image = image
        self.sectors = 0
        sector = sym["_emmc_read_sector"]
        cpu.hook_add(UC_HOOK_CODE, self.sector, begin=sector, end=sector)
        cpu.mem_map(ARGS + 4096, 0x60000)
        # Same 16 GiB identity map as check_jackpotlte_catalog.py. Supply
        # the catalog fork and root index from the fixture's volume header.
        cpu.mem_write(sym["_a8_fs"], struct.pack("<I", 2040))
        cpu.mem_write(sym["_a8_runs"], struct.pack("<III", 0, 1, 4194304))
        cpu.mem_write(sym["_a8_nruns"], struct.pack("<I", 1))
        image.seek(1024)
        vol = image.read(512)
        require(vol[:4] == b"HX\0\5" and struct.unpack_from(">II", vol, 40) ==
                (4096, 4194304), "wrong volume")
        fork = vol[272:352]
        cpu.mem_write(sym["_a8_hx"], fork)
        node = self.read(fork, 0, 8192)
        depth, self.root = struct.unpack_from(">HI", node, 14)
        require(depth == 3 and self.root and node[51] == 0xbc, "wrong catalog")

    def sector(self, mu, addr, size, unused):
        lba = mu.reg_read(UC_ARM64_REG_X0)
        require(2048 <= lba < 2048 + (1 << 25), "out-of-range image sector")
        self.image.seek((lba - 2048) * 512)
        sector = self.image.read(512)
        require(len(sector) == 512, "short host read")
        mu.mem_write(mu.reg_read(UC_ARM64_REG_X1), sector)
        self.sectors += 1
        mu.reg_write(UC_ARM64_REG_X0, 0)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    def invoke(self, name, *args):
        cpu, stop = self.cpu, ARGS + 2048
        for reg, value in zip(REGS, args):
            cpu.reg_write(reg, value)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.emu_start(self.sym[name], stop, count=10000000)
        require(cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP,
                f"incomplete {name}")
        require(cpu.reg_read(UC_ARM64_REG_X0) == 0, f"{name} returned an error")

    def lookup(self, parent, name, typ):
        require(0 < len(name) <= 255, "invalid component")
        self.cpu.mem_write(ARGS, name + b"\0")
        self.invoke("_a8_hx_lookup", self.root, parent, ARGS, len(name), typ, ARGS + 512)
        ptr, = struct.unpack("<Q", self.cpu.mem_read(ARGS + 512, 8))
        return bytes(self.cpu.mem_read(ptr, 248 if typ == 2 else 88))

    def directory(self, path):
        parent = 2
        for part in path:
            parent, = struct.unpack_from(">I", self.lookup(parent, part, 1), 8)
        return parent

    def read(self, fork, pos, length):
        require(len(fork) == 80 and 0 < length <= 0x60000 and
                0 <= pos <= struct.unpack_from(">Q", fork)[0] - length, "bad cache range")
        self.cpu.mem_write(ARGS, fork)
        self.cpu.mem_write(ARGS + 512, b"\xff" * 8)
        self.invoke("_a8_hx_read", ARGS, pos, ARGS + 4096, length, ARGS + 512)
        require(self.cpu.mem_read(ARGS + 512, 8) == struct.pack("<Q", length), "short fork read")
        return bytes(self.cpu.mem_read(ARGS + 4096, length))


def cache_members(reader):
    directory, name = BASE.encode().rsplit(b"/", 1)
    normal, alias = [reader.directory((prefix + directory).split(b"/"))
                     for prefix in (b"", b"private/preboot/Cryptexes/OS/")]
    private = reader.directory([PRIVATE])
    used = set()

    def member(suffix, uuid):
        entries = [reader.lookup(parent, name + suffix, 2) for parent in (normal, alias)]
        a, b = entries
        require(a[48:56] == b[48:56] == b"hlnkhfs+" and a[44:48] == b[44:48],
                f"hard link mismatch {suffix!r}")
        ino, = struct.unpack_from(">I", a, 44)
        require(ino and ino not in used, "missing or duplicate hard link")
        used.add(ino)
        body = reader.lookup(private, f"iNode{ino}".encode(), 2)
        require(struct.unpack_from(">HI", body, 42) == (0o100755, 2), "bad mode or link count")
        fork = body[88:168]
        length, = struct.unpack_from(">Q", fork)
        head = reader.read(fork, 0, 4096)
        require(head[:16] == b"dyld_v1   arm64\0" and head[88:104] == uuid,
                f"cache header mismatch {suffix!r}")
        reader.read(fork, length - 4096, 4096)
        return fork, head, length

    fork, header, size = member(b"", bytes.fromhex("8f970452c9e33e88b114feb1864bc9e0"))
    require(size == 393216, "unexpected main cache size")
    main = reader.read(fork, 0, size)
    require(zlib.crc32(main) == 0x37d65434, "unexpected main cache CRC")
    members = [(0, header, size)]
    forks = [fork]
    table, n = struct.unpack_from("<II", main, 392)
    require(n == 42 and 512 <= table <= size - n * 56, "bad subcache table")
    seen = {main[88:104], main[400:416]}
    for i in range(n):
        uuid, offset, label = struct.unpack_from("<16sQ32s", main, table + i * 56)
        require(any(uuid) and uuid not in seen, "unexpected cache UUID")
        seen.add(uuid)
        suffix = label.split(b"\0", 1)[0]
        prefix = f".{i+1:02}".encode()
        require(suffix in (prefix, prefix + b".dylddata", prefix + b".dyldlinkedit"), "bad suffix")
        fork, header, length = member(suffix, uuid)
        forks.append(fork)
        members.append((offset, header, length))
    require(check_cache_layout(members) == (51, 0xaade8000, 0x55214000), "unexpected layout")
    return main, members, forks


def check(reader):
    main, members, forks = cache_members(reader)
    images = image_table(main)
    require(len(images) == 2710, "wrong image count")
    mappings = []
    for i, (_, header, _) in enumerate(members):
        off, n = struct.unpack_from("<II", header, 16)
        for j in range(n):
            addr, size, pos, _, prot = struct.unpack_from("<QQQII", header, off + 32*j)
            if prot & 4:
                mappings.append((addr, addr + size, pos, i))
    rec = reader.lookup(reader.directory([b"sbin"]), b"launchd", 2)
    fork = rec[88:168]
    n, digest = IOS16_FILES["/sbin/a8launchd"]
    require(struct.unpack_from(">Q", fork)[0] == n, "wrong launchd size")
    binary = b"".join(reader.read(fork, pos, min(n - pos, 65536)) for pos in range(0, n, 65536))
    require(hashlib.sha256(binary).hexdigest() == digest, "wrong launchd")
    strong, _ = dependencies(binary, 2, "/sbin/launchd")
    used, visited, pending = set(), set(), set(strong)
    while pending:
        path = pending.pop()
        require(path in images, f"cache missing {path}")
        addr = images[path]
        matches = [m for m in mappings if m[0] <= addr < m[1]]
        require(len(matches) == 1, f"bad executable mapping for {path}")
        start, end, base, member = matches[0]
        offset = base + addr - start
        require(addr + 32 <= end, "short header")
        header = reader.read(forks[member], offset, 32)
        length, = struct.unpack_from("<I", header, 20)
        require(0 < length <= 65536 and addr + 32 + length <= end, "bad command size")
        code = header + reader.read(forks[member], offset + 32, length)
        imports, _ = dependencies(code, 6, path)
        visited.add(path)
        used.add(member)
        pending.update(imports - visited)
    require((len(strong), len(visited)) == (2, 36), "wrong dependency counts")
    require(used == {1, 3, 5, 9, 11, 13, 19, 21, 25, 33, 37}, "unexpected launchd subcaches")
    print(f"Linked ARM64 catalog reads resolved both aliases for {len(members)} cache files")
    print(f"launchd requires {sorted(strong)} and {len(visited)-len(strong)} indirect libraries")
    print(f"Load commands located in cache members {sorted(used)} using {reader.sectors} sector reads")


def check_errors(reader):
    """Perturb returned records in memory only. Never modify the fixture."""
    class Fault:
        def __init__(self, target):
            self.target = target
            self.hit = False

        def directory(self, path):
            return reader.directory(path)

        def lookup(self, parent, name, typ):
            raw = reader.lookup(parent, name, typ)
            if self.target == "link" and name.endswith(b".01") and not self.hit:
                self.hit = True
                return raw[:44] + bytes(4) + raw[48:]
            return raw

        def read(self, fork, off, count):
            raw = reader.read(fork, off, count)
            if not self.hit and ((self.target == "uuid" and count == 4096) or
                                 (self.target == "crc" and count == 393216)):
                self.hit = True
                return raw[:88] + bytes([raw[88] ^ 1]) + raw[89:]
            return raw

    for target, reason in (("link", "hard link mismatch"), ("uuid", "cache header mismatch"),
                           ("crc", "unexpected main cache CRC")):
        fault = Fault(target)
        try:
            cache_members(fault)
        except ValueError as exc:
            require(fault.hit and str(exc).startswith(reason), f"wrong failure for {target}: {exc}")
        else:
            raise ValueError(f"missed {target} fault")
    print("Rejected changed hard link, UUID and main cache data in memory")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    require(args.image.is_file() and args.image.stat().st_size == 16 << 30, "expected a regular 16 GiB image")
    with args.image.open("rb") as image:
        reader = Catalog(args.kernel.read_bytes(), image)
        check(reader)
        check_errors(reader)
