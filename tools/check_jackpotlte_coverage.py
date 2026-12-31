#!/usr/bin/env python3
"""Compare pinned 20H392 executable and cache bytes with embedded CodeDirectories.

Read-only PC fixture test. This measures byte coverage and consistency.
It cannot validate a signing identity, trust policy or volume authentication.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from inspect_jackpotlte_hfsx import IOS16_FILES, require


def directory(blob, limit, shift, identity, info=None):
    """Accept just the compact ad hoc layout in this particular HFSX copy."""
    require(12 <= len(blob) <= 1 << 20, "bad signature size")
    magic, size, count = struct.unpack_from(">3I", blob)
    cursor = 12 + 8 * count
    require(magic == 0xfade0cc0 and count in (3, 5) and cursor <= size <= len(blob)
            and not any(blob[size:]), "bad signature container")
    slots = {}
    for i in range(count):
        key, offset = struct.unpack_from(">II", blob, 12 + 8*i)
        require(key not in slots and offset == cursor and offset + 8 <= size, "invalid slot index")
        length, = struct.unpack_from(">I", blob, offset + 4)
        cursor = offset + length
        require(length >= 8 and cursor <= size, "invalid slot length")
        slots[key] = blob[offset:cursor]
    expected = [0, 2, 5, 7, 65536] if count == 5 else [0, 2, 65536]
    require(list(slots) == expected and cursor == size, "unexpected signature slots")
    require(slots.pop(65536) == struct.pack(">II", 0xfade0b01, 8), "expected empty CMS wrapper")
    for key, tag in ((2, 0xfade0c01), (5, 0xfade7171), (7, 0xfade7172)):
        if key in slots:
            require(slots[key][:4] == struct.pack(">I", tag), f"unexpected blob type in slot {key}")
    cd = slots.pop(0)
    require(len(cd) >= 88, "short CodeDirectory")
    magic, _, version, flags, hashes, ident, special, pages, covered, stride, algo, _, bits = (
        struct.unpack_from(">9I4B", cd))
    require((magic, version, flags, stride, algo, bits) == (0xfade0c02, 0x20400, 2, 32, 2, shift)
            and shift in (12, 14) and cd[44:64] == bytes(20), "wrong CodeDirectory layout")
    require(covered == limit and limit > 0 and pages == ((limit + (1 << shift) - 1) >> shift),
            "incorrect code coverage")
    require(ident == 88 and special == max(slots) and hashes == ident + len(identity) + 1 + special*32
            and hashes + pages*32 == len(cd) and cd[ident:hashes-special*32] == identity + b"\0",
            "bad identifier or hash bounds")
    if info is not None:
        slots[1] = info
    for i in range(1, special + 1):
        want = hashlib.sha256(slots[i]).digest() if i in slots else bytes(32)
        require(cd[hashes - i*32:hashes - (i-1)*32] == want, f"bad special slot {i}")
    return cd[hashes:]


def verify_pages(read, limit, shift, hashes, label):
    require(shift in (12, 14) and limit > 0, "bad page parameters")
    unit = 1 << shift
    require(len(hashes) == 32 * ((limit + unit - 1) // unit), "wrong hash count")
    for start in range(0, limit, 1 << 20):
        size = min(limit - start, 1 << 20)
        chunk = memoryview(read(start, size))
        require(len(chunk) == size, "short read")
        for off in range(0, size, unit):
            number = (start + off) >> shift
            digest = hashlib.sha256(chunk[off:off+unit]).digest()
            require(digest == hashes[number*32:number*32+32], f"{label} mismatch at page {number}")


def verify(reader):
    from check_jackpotlte_cache_reads import cache_members

    for path, identity in (("/sbin/launchd", b"com.apple.xpc.launchd"),
                           ("/usr/lib/dyld", b"com.apple.darwin.ignition")):
        *parent, name = path.encode().split(b"/")[1:]
        fork = reader.lookup(reader.directory(parent), name, 2)[88:168]
        length, = struct.unpack_from(">Q", fork)
        n, sha = IOS16_FILES["/sbin/a8launchd" if name == b"launchd" else path]
        require(length == n, "unexpected executable size")
        data = b"".join(reader.read(fork, pos, min(n-pos, 65536)) for pos in range(0, n, 65536))
        require(hashlib.sha256(data).hexdigest() == sha, "wrong executable")
        count, size = struct.unpack_from("<II", data, 16)
        pos, sig, info = 32, None, None
        for _ in range(count):
            cmd, width = struct.unpack_from("<II", data, pos)
            require(width >= 8 and pos + width <= 32 + size, "bad Mach-O command")
            if cmd == 0x19 and data[pos+8:pos+24].rstrip(b"\0") == b"__TEXT":
                sections, = struct.unpack_from("<I", data, pos+64)
                require(width == 72 + sections*80, "bad __TEXT section table")
                for j in range(sections):
                    section = pos + 72 + j*80
                    if data[section:section+16].rstrip(b"\0") == b"__info_plist":
                        length, offset = struct.unpack_from("<QI", data, section+40)
                        require(info is None and 0 < length <= n - offset, "bad Info.plist")
                        info = data[offset:offset+length]
            if cmd == 0x1d:
                require(sig is None and width == 16, "bad LC_CODE_SIGNATURE")
                sig = struct.unpack_from("<II", data, pos + 8)
            pos += width
        require(pos == 32 + size and sig and sum(sig) == n, "bad signature boundary")
        limit = sig[0]
        require(info is not None, "missing Info.plist")
        slots = directory(data[limit:], limit, 12, identity, info)
        verify_pages(lambda p, n: data[p:p+n], limit, 12, slots, path)
        print(f"{path} matched {len(slots)//32} code slots (4 KiB) and embedded special slots")

    _, members, forks = cache_members(reader)
    total = pages = ranges = 0
    for i, ((_, header, size), fork) in enumerate(zip(members, forks)):
        limit, length = struct.unpack_from("<QQ", header, 40)
        table, count = struct.unpack_from("<II", header, 16)
        # cache_members checked the tables agree and file ranges start at zero with no gaps.
        end = sum(struct.unpack_from("<Q", header, table + j*32 + 8)[0] for j in range(count))
        require(end == limit and limit + length == size and 0 < length <= 1 << 20,
                f"cache {i} incomplete coverage")
        allocated, start, blocks = struct.unpack_from(">III", fork, 12)
        require(start and allocated == blocks and 0 < size <= blocks * 4096
                and start + blocks <= 1 << 22 and not any(fork[24:]),
                "expected one bounded contiguous extent")

        def read(offset, amount):
            require(0 <= offset and 0 < amount <= size - offset, "invalid extent read")
            reader.image.seek(start * 4096 + offset)
            return reader.image.read(amount)

        require(read(0, len(header)) == header, "extent header mismatch")
        blob = read(limit, length)
        require(len(blob) == length, "short signature")
        slots = directory(blob, limit, 14, b"com.apple.dyld.cache.arm64.universal")
        verify_pages(read, limit, 14, slots, f"cache {i}")
        total += limit
        pages += len(slots) // 32
        ranges += count
    require((total, pages, ranges) == (2732474368, 166777, 51), "unexpected 20H392 totals")
    print(f"{len(members)} caches, {ranges} ranges, {pages} code slots (16 KiB), {total} bytes matched")
    print("Ad hoc CodeDirectories with empty CMS wrappers. Platform trust remains unverified.")


if __name__ == "__main__":
    from check_jackpotlte_cache_reads import Catalog

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    require(args.image.is_file() and args.image.stat().st_size == 16 << 30, "expected 16 GiB image")
    with args.image.open("rb") as image:
        verify(Catalog(args.kernel.read_bytes(), image))
