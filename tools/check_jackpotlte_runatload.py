#!/usr/bin/env python3
"""Verify a private PC-only index for the 20H392 RunAtLoad programs.

Only records and page hashes are written. This is not a bootable image.
The v69 kernel still accepts its original md0 and the two-file control.
"""
import argparse
import hashlib
from pathlib import Path, PurePosixPath
import stat
import struct

from check_jackpotlte_cache_reads import Catalog, cache_members
from check_jackpotlte_launch import CACHE, jobs, program_paths
from check_jackpotlte_launch_reads import DISPLAY_JOBS, paths
from check_jackpotlte_libraries import dependencies, image_table
from check_jackpotlte_startup_files import ENTRY, PAGE, parse
from check_jackpotlte_target import build_version
from inspect_jackpotlte_hfsx import require
from jackpotlte_pair import check_disk

HEADER = struct.Struct("<8s6I")
RECORD = ENTRY.size + 80
ABSENT = {"/Developer/usr/local/libexec/NFQRCoded", "/usr/sbin/sntpd"}
BASE = 696
MAGIC = b"A8JOBS01"


def extent(fork):
    require(len(fork) == 80, "invalid fork length")
    length, _, allocated, start, blocks = struct.unpack_from(">QIIII", fork)
    require(start and 0 < length <= 64 << 20 and (length+4095)//4096 == blocks == allocated
            and start + blocks <= 1 << 22 and not any(fork[24:]), "invalid service extent")
    return start*4096, length


def collect(disk, reader, reference):
    nodes = parse(disk[:8884224])
    local = {path: i for i, path in enumerate(sorted(nodes), 1)}
    launch = jobs(nodes[CACHE].data)
    requested = program_paths({n: j for n, j in launch.items() if j.get("RunAtLoad") is True})
    require(len(local) == 652 and len(requested) == 54 and requested & local.keys() == set(DISPLAY_JOBS.values()),
            "unexpected startup set")
    _, read = paths(reader)
    _, compare = paths(reference)
    main, _, _ = cache_members(reader)
    libraries = image_table(main)
    extra, missing = {}, set()

    def record(r, path, kind):
        *parents, name = path[1:].encode("ascii").split(b"/")
        return r.lookup(r.directory(parents), name, kind)

    for path in sorted(requested):
        file = read(path)
        require(file == compare(path), f"program or attributes differ for {path}")
        if file is None:
            missing.add(path)
            continue
        uid, gid, mode, data = file
        require(mode & 0o111 and build_version(data)[0] == 2, "expected iPhoneOS executable")
        required, _ = dependencies(data, 2, path)
        require(required and not required - libraries.keys(), f"missing import for {path}")
        if path in local:
            node = nodes[path]
            require((node.uid, node.gid, node.mode, node.data) == (uid, gid, stat.S_IFREG | mode, data),
                    "local executable mismatch")
            continue
        body = record(reader, path, 2)
        fork = body[88:168]
        start, length = extent(fork)
        reader.image.seek(start)
        require(body[48:56] != b"hlnkhfs+" and len(data) == length and
                reader.image.read(length) == data, "raw service bytes differ from linked HFSX read")
        extra[path] = (stat.S_IFREG | mode, uid, gid, fork, data)
        for part in PurePosixPath(path).parents:
            directory = str(part)
            if directory == "/" or directory in local:
                break
            if directory in extra:
                continue
            info = record(reader, directory, 1)[32:44]
            require(info == record(reference, directory, 1)[32:44], "directory attributes differ")
            owner, group, bits = struct.unpack(">II2xH", info)
            require(stat.S_ISDIR(bits), "expected directory")
            extra[directory] = (bits, owner, group, bytes(80), b"")
    require(missing == ABSENT and len(extra) == 81, "unexpected missing or additional services")
    return local, extra


def encode(local, extra):
    ids = local.copy()
    records, hashes = bytearray(), bytearray()
    files = total = 0
    for i, path in enumerate(sorted(extra), BASE+1):
        mode, uid, gid, fork, data = extra[path]
        part = PurePosixPath(path)
        parent = str(part.parent)
        key = part.name.encode("ascii")
        require(path not in ids and 0 < len(key) < 80 and key not in (b".", b".."), "bad name")
        parent_id = 0 if parent == "/" else ids[parent]
        ids[path] = i
        first = len(hashes)//32 if data else 0
        files += bool(data)
        total += len(data)
        records.extend(ENTRY.pack(parent_id, mode, uid, gid, first, len(data), key) + fork)
        for pos in range(0, len(data), PAGE):
            hashes.extend(hashlib.sha256(data[pos:pos+PAGE].ljust(PAGE, b"\0")).digest())
    require((files, total, len(hashes)) == (49, 87907200, 5390*32), "bad 20H392 program totals")
    header = HEADER.pack(MAGIC, BASE, len(extra), RECORD, files, len(hashes)//32, PAGE)
    require(len(header) + len(records) <= PAGE, "record table too large")
    return (header + records).ljust(PAGE, b"\0") + hashes + bytes(-len(hashes) % PAGE)


def verify(index, local, extra, image):
    """Read back the data through the index, zero filling past each logical EOF."""
    require(len(index) == PAGE*12 and HEADER.unpack_from(index) ==
            (MAGIC, BASE, 81, RECORD, 49, 5390, PAGE), "wrong index header")
    parents = {v: k for k, v in local.items()}
    parents[0] = ""
    pages = 0
    offset = HEADER.size
    for i, path in enumerate(sorted(extra), BASE+1):
        parent, mode, uid, gid, first, length, key = ENTRY.unpack_from(index, offset)
        fork = index[offset+ENTRY.size:offset+RECORD]
        name = key.split(b"\0")[0]
        require(parent in parents and parents[parent]+"/"+name.decode("ascii") == path
                and key == name.ljust(80, b"\0"), "bad indexed path")
        bits, owner, group, origin, data = extra[path]
        require((mode, uid, gid, fork, length) == (bits, owner, group, origin, len(data)),
                "indexed attributes differ")
        offset += RECORD
        if stat.S_ISDIR(mode):
            require(not length and first == 0 and not any(fork), "bad indexed directory")
            parents[i] = path
            continue
        start, size = extent(fork)
        require(size == length and first == pages, "bad service page range")
        image.seek(start)
        for pos in range(0, size, PAGE):
            payload = image.read(min(PAGE, size-pos))
            at = PAGE + pages*32
            require(payload == data[pos:pos+PAGE] and
                    hashlib.sha256(payload.ljust(PAGE, b"\0")).digest() == index[at:at+32],
                    "service page mismatch")
            pages += 1
    require(pages == 5390 and not any(index[offset:PAGE]) and not any(index[PAGE+pages*32:]),
            "bad service padding or page count")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("kernel", "md0", "root", "reference"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--output", type=Path, help="new private .fixture file for PC tests")
    args = parser.parse_args()
    kernel, disk = args.kernel.read_bytes(), args.md0.read_bytes()
    check_disk(disk, kernel)
    require(args.root.stat().st_size == args.reference.stat().st_size == 16 << 30 and
            not args.root.samefile(args.reference), "need two distinct 20H392 images")
    with args.root.open("rb") as image, args.reference.open("rb") as original:
        local, extra = collect(disk, Catalog(kernel, image), Catalog(kernel, original))
        index = encode(local, extra)
        verify(index, local, extra, image)
        require(hashlib.sha256(index).hexdigest() ==
                "0920938bc8b868fadce581eee3af50d972b0bf520f0b3d6ce9b04a3ea3d77fda",
                "unexpected 20H392 service index")
        if args.output:
            require(args.output.suffix == ".fixture", "expected a private .fixture")
            with args.output.open("xb") as out:
                out.write(index)
            verify(args.output.read_bytes(), local, extra, image)
    print(f"PC index {len(index)} bytes SHA-256 {hashlib.sha256(index).hexdigest()}")
    print("49 extra programs, 32 directories and 5390 pages matched. 3 programs already in md0.")
    print("Absent in both HFSX images:", ", ".join(sorted(ABSENT)))


if __name__ == "__main__":
    main()
