"""Read the original 20H392 launch configuration with the linked ARM64 catalog.

Use the separate PC reference with the original launch cache. Never edit the
working image on the phone. The simulated controller reads a regular file.
"""
import argparse
from functools import lru_cache
import hashlib
from pathlib import Path
import struct

from check_jackpotlte_cache_reads import Catalog
from check_jackpotlte_launch import CACHE, LIMIT, absolute, compare, program_paths
from inspect_jackpotlte_hfsx import require


ORIGINAL = "49ec179382565256769f6d07d017dab006fbb64eaf2309f6eeb195684effbb0b"
CACHE_HASH = "810070302b5c4d7c5f00bdc8df20aaea2dd33cd8342d2402fcdf7ff6397d374c"


def files(reader):
    @lru_cache(maxsize=1024)
    def parent(parts):
        if not parts:
            return 2
        data = reader.lookup(parent(parts[:-1]), parts[-1], 1)
        cnid, = struct.unpack_from(">I", data, 8)
        require(cnid > 2, "invalid folder ID")
        return cnid

    def read_file(path):
        require(absolute(path) and path.isascii() and len(path) < 1024, "invalid launch path")
        parts = path[1:].encode().split(b"/")
        require(len(parts) <= 32 and all(0 < len(p) <= 255 for p in parts), "invalid component")
        body = reader.lookup(parent(tuple(parts[:-1])), parts[-1], 2)
        mode, = struct.unpack_from(">H", body, 42)
        require(mode & 0o170000 == 0o100000 and body[48:56] != b"hlnkhfs+",
                f"expected a direct regular file at {path}")
        fork = body[88:168]
        length, = struct.unpack_from(">Q", fork)
        require(0 < length <= LIMIT, f"unexpected size at {path}")
        data = b"".join(reader.read(fork, pos, min(length - pos, 0x60000))
                        for pos in range(0, length, 0x60000))
        require(len(data) == length, f"short read at {path}")
        if path == CACHE:
            require(hashlib.sha256(data).hexdigest() == CACHE_HASH, "expected original launch cache")
        return data
    return read_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("os_tar", type=Path)
    args = parser.parse_args()
    require(args.reference.is_file() and args.reference.stat().st_size == 16 << 30,
            "expected the original-launch PC reference")
    require(args.os_tar.is_file(), "expected local staging archive")
    with args.reference.open("rb") as image:
        require(hashlib.file_digest(image, "sha256").hexdigest() == ORIGINAL, "wrong PC reference")
        reader = Catalog(args.kernel.read_bytes(), image)
        jobs = compare(args.os_tar, files(reader))
        paths = program_paths(jobs)
        require((len(jobs), len(paths)) == (532, 524), "unexpected job inventory")
        print(f"Linked ARM64 catalog, {len(jobs)} jobs, {len(paths)} paths, {reader.sectors} sectors")


if __name__ == "__main__":
    main()
