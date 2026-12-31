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
from check_jackpotlte_libraries import dependencies, image_table, segment_windows, slide_page_v2
from check_jackpotlte_root import parse_macho, read_symbols
from inspect_jackpotlte_hfsx import IOS16_FILES, check_cache_layout, require


BASE = "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
PRIVATE = b"\0\0\0\0HFS+ Private Data"
REGS = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
        UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5)


class MissingComponent(ValueError):
    """The linked HFSX path lookup returned Darwin ENOENT."""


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
        result = cpu.reg_read(UC_ARM64_REG_X0)
        if name == "_a8_hx_lookup" and result == 2:
            raise MissingComponent("missing HFSX component")
        require(result == 0, f"{name} returned error {result}")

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


def dependency_pages(reader, main, members, forks, strong, *, edges=None):
    """Walk the strong imports and resolve cache segments by unslid address."""
    images = image_table(main)
    require(len(images) == 2710, "wrong image count")
    mappings = []
    for i, (_, header, _) in enumerate(members):
        off, n = struct.unpack_from("<II", header, 16)
        for j in range(n):
            addr, size, pos, maximum, _ = struct.unpack_from("<QQQII", header, off + 32*j)
            mappings.append((addr, addr + size, pos, i, maximum))
    visited, pending = set(), set(strong)
    segment_count = 0
    pages = set()
    while pending:
        path = pending.pop()
        require(path in images, f"cache missing {path}")
        addr = images[path]
        matches = [m for m in mappings if m[0] <= addr < m[1] and m[4] & 4]
        require(len(matches) == 1, f"bad executable mapping for {path}")
        start, end, base, member, _ = matches[0]
        offset = base + addr - start
        require(addr + 32 <= end, "short header")
        header = reader.read(forks[member], offset, 32)
        length, = struct.unpack_from("<I", header, 20)
        require(0 < length <= 65536 and addr + 32 + length <= end, "bad command size")
        require(offset % 4096 == 0, "unexpected library alignment")
        pages.update((member, pos) for pos in range(offset, offset + 32 + length, 4096))
        code = header + reader.read(forks[member], offset + 32, length)
        segments = []
        imports, _ = dependencies(code, 6, path, segments=segments)
        windows = segment_windows(segments, mappings, addr)
        segment_count += len(segments)
        if edges is not None:
            edges.update(windows)
        visited.add(path)
        pending.update(imports - visited)
    return visited, pages, segment_count


def library_pages(reader, main, members, forks, *, edges=None):
    """Derive header pages from launchd and enforce the 20H392 probe constants."""
    rec = reader.lookup(reader.directory([b"sbin"]), b"launchd", 2)
    fork = rec[88:168]
    n, digest = IOS16_FILES["/sbin/a8launchd"]
    require(struct.unpack_from(">Q", fork)[0] == n, "wrong launchd size")
    binary = b"".join(reader.read(fork, pos, min(n - pos, 65536)) for pos in range(0, n, 65536))
    require(hashlib.sha256(binary).hexdigest() == digest, "wrong launchd")
    strong, _ = dependencies(binary, 2, "/sbin/launchd")
    visited, pages, segment_count = dependency_pages(reader, main, members, forks, strong, edges=edges)
    used = {member for member, _ in pages}
    require((len(strong), len(visited)) == (2, 36), "wrong dependency counts")
    require(used == {1, 3, 5, 9, 11, 13, 19, 21, 25, 33, 37}, "unexpected launchd subcaches")
    require(len(pages) == 38 and segment_count == 173, "unexpected header page or segment count")
    return sorted(pages)


def check_slide_pages(reader, members, forks, windows):
    """Test XNU's v2 page relocations on private copies of sampled library data.

    Only the 20H392 arm64 layout is supported. No extras arrays or pointer
    authentication formats occur here. This never installs a shared region.
    """
    cpu = reader.cpu
    # Keep slide tables away from the catalog reader's scratch area.
    table, page = ARGS + 0x62000, ARGS + 0x73000
    cpu.mem_map(table, 0x10000)
    cpu.mem_map(page, 4096)
    tables, sampled, changed = 0, 0, 0
    for member, (_, header, _) in enumerate(members):
        offset, n = struct.unpack_from("<II", header, 312)
        for i in range(n):
            addr, length, start, pos, size = struct.unpack_from("<5Q", header, offset + 56*i)
            require((addr | length | start) & 16383 == 0, "unaligned 16 KiB runtime mapping")
            if not size:
                continue
            require(member in (27, 41) and 40 <= size <= 65536, "unexpected slide table")
            info = reader.read(forks[member], pos, size)
            count = length // 4096
            require(struct.unpack_from("<6IQQ", info) ==
                    (2, 4096, 40, count, 0, 0, 0xffff0000000000, 0) and
                    size == 40 + 2 * count, "unexpected 20H392 slide info")
            starts = struct.unpack_from(f"<{count}H", info, 40)
            require(all(s == 0x4000 or s <= 1023 for s in starts), "bad slide start")
            cpu.mem_write(table, info)
            tables += 1
            indices = {0, count - 1}
            for key, base in windows:
                if key == member and start <= base < start + length:
                    indices.update((base - start) // 4096 + j for j in range(4))
            for index in sorted(indices):
                raw = reader.read(forks[member], start + 4096 * index, 4096)
                sampled += 1
                changed += starts[index] != 0x4000
                for slide in (0, 0x4000):
                    expected = slide_page_v2(raw, starts[index], slide)
                    # Non-arm64e vm_shared_region_slide_info has its entry at +48.
                    cpu.mem_write(ARGS, struct.pack("<I4x6Q", slide, addr + slide, start,
                                                    start + length, 0, size, table))
                    cpu.mem_write(page, raw)
                    reader.invoke("_vm_shared_region_slide_page", ARGS, page,
                                  addr + 4096 * index + slide, index, 0)
                    require(cpu.mem_read(page, 4096) == expected,
                            f"slide mismatch at member {member} page {index}")
    require((tables, sampled, changed) == (4, 246, 227), "incomplete 20H392 slide coverage")
    print(f"Linked XNU slide checks matched {sampled} pages ({changed} with chains) at 0 and 16 KiB")


def check_vnode_tails(reader, members, forks):
    """Attempt one kernel read per cache tail using the linked vnode callback."""
    cpu, sym = reader.cpu, reader.sym
    if "_a8_pair_readlink" not in sym:
        return
    expanded = "_a8_hx_vread.seen" in sym
    io, marks, hooks = {}, [], []
    node, uio = ARGS + 0x100, ARGS + 0x180
    active = sym["_a8_hx_active"]
    entries = sym["_a8_hx_entries"] + 10 * 84
    old = bytes(cpu.mem_read(entries, len(members)*84))
    old_active = bytes(cpu.mem_read(active, 1))

    def stub(mu, pc, size, name):
        a, b, c = (mu.reg_read(reg) for reg in REGS[:3])
        result = 0
        if name == "_vnode_fsnode":
            require(a == node, "unexpected cache vnode")
            result = io["entry"]
        elif name in ("_lck_mtx_lock", "_lck_mtx_unlock"):
            require(a == sym["_jackpotlte_emmc_lock"] and io["locked"] == (name == "_lck_mtx_unlock"),
                    "unbalanced cache lock")
            io["locked"] = not io["locked"]
        elif name == "_sweet_early_mark":
            marks.append(a)
        elif name == "_uiomove":
            require(not io["locked"] and c == uio and 0 < b <= min(io["left"], 512),
                    "unexpected cache copy")
            io["data"].extend(mu.mem_read(a, b))
            io["left"] -= b
            io["pos"] += b
        else:
            require(a == uio, "unexpected uio")
            result = {"_uio_isuserspace": 0, "_uio_resid": io["left"], "_uio_offset": io["pos"],
                      "_uio_rw": 0}[name]
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    blocked = 0
    try:
        for name in ("_vnode_fsnode", "_lck_mtx_lock", "_lck_mtx_unlock", "_sweet_early_mark",
                     "_uiomove", "_uio_isuserspace", "_uio_resid", "_uio_offset", "_uio_rw"):
            hooks.append(cpu.hook_add(UC_HOOK_CODE, stub, name, begin=sym[name], end=sym[name]))
        cpu.mem_write(active, b"\1")
        for index, ((_, header, _), fork) in enumerate(zip(members, forks, strict=True)):
            start, count = struct.unpack_from("<QQ", header, 40)
            want = b"".join(reader.read(fork, start + i, 16384) for i in range(0, count, 16384))
            entry = entries + index * 84
            cpu.mem_write(entry + 4, fork)
            io.update(entry=entry, pos=start, left=count, data=bytearray(), locked=False)
            cpu.mem_write(ARGS, struct.pack("<5Q", 0, node, uio, 0, 0))
            if count > 16384 and not expanded:
                try:
                    reader.invoke("_a8_hx_vread", ARGS)
                except ValueError as error:
                    require(str(error) == "_a8_hx_vread returned error 22" and not io["data"],
                            "unexpected large read failure")
                    blocked += 1
                else:
                    raise ValueError("unexpected large read accepted")
            else:
                reader.invoke("_a8_hx_vread", ARGS)
                require(not io["left"] and not io["locked"] and io["data"] == want, "wrong kernel read")
        require((blocked, marks) == ((0, [502]) if expanded else (23, [])), "unexpected kernel reads")
        print(f"Linked VNOP_READ returned {43-blocked} complete tails and rejected {blocked} large reads")
    finally:
        for handle in hooks:
            cpu.hook_del(handle)
        cpu.mem_write(entries, old)
        cpu.mem_write(active, old_active)


def check_cache_tails(reader, members, forks):
    """Check the file ranges needed by XNU's vn_rdwr, without interpreting the signatures."""
    total, maximum, large = 0, 0, 0
    for (_, header, size), fork in zip(members, forks, strict=True):
        start, length = struct.unpack_from("<QQ", header, 40)
        require(start and length and (start | length) % 16384 == 0
                and start + length == size and length <= 655360, "bad cache tail bounds")
        # Compute a separate byte reference from HFSX allocation blocks. The
        # kernel uses its own sector reader and traverses the extent list.
        ref = bytearray()
        logical = 0
        for block, count in struct.iter_unpack(">II", fork[16:]):
            end = logical + count * 4096
            if end > start and logical < size:
                pos = max(start, logical)
                n = min(size, end) - pos
                where = block * 4096 + pos - logical
                require(0 < where <= (16 << 30) - n, "bad reference extent")
                reader.image.seek(where)
                ref.extend(reader.image.read(n))
            logical = end
        require(len(ref) == length, "short reference extent")
        for pos in range(0, length, 16384):
            require(reader.read(fork, start + pos, 16384) == ref[pos:pos + 16384],
                    "cache tail data mismatch")
        total += length
        maximum = max(maximum, length)
        large += int(length > 16384)
    print(f"{len(members)} cache tails matched {total} bytes in 16 KiB chunks, "
          f"{large} larger than one chunk, maximum {maximum} bytes")
    return total, maximum, large


def check(reader):
    main, members, forks = cache_members(reader)
    require(check_cache_tails(reader, members, forks) == (5783552, 655360, 23), "unexpected cache sizes")
    check_vnode_tails(reader, members, forks)
    edges = set()
    pages = library_pages(reader, main, members, forks, edges=edges)
    used = {i for i, _ in pages}
    crc = 0
    for i, offset in pages:
        crc = zlib.crc32(reader.read(forks[i], offset, 4096), crc)
    require(crc == 0x93383ee4, "unexpected library header page CRC")
    require(len(edges) == 119 and {i for i, _ in edges} == used | {27, 41, 42},
            "wrong segment windows")
    crc = 0
    for i, offset in sorted(edges):
        require(offset + 16384 <= members[i][2], "segment window outside file")
        crc = zlib.crc32(reader.read(forks[i], offset, 16384), crc)
    require(crc == 0xa8016026, "unexpected segment sample CRC")
    check_slide_pages(reader, members, forks, edges)
    print("173 library segments resolved across 14 members, 119 boundary windows matched")
    print(f"Linked ARM64 catalog reads resolved both aliases for {len(members)} cache files")
    print(f"launchd's 2 direct and 34 indirect dependencies occupy {len(pages)} header pages")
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
