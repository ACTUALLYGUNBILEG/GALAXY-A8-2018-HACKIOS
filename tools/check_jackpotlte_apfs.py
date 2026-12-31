#!/usr/bin/env python3
"""Verify the PC-only 20H392 OS.dmg and its expanded Apple_APFS partition."""
import argparse
import hashlib
from pathlib import Path
import plistlib
import struct
import zlib


DMG_SIZE = 4_730_814_044
DMG_SHA = "80f426d5b8fca8552f95be427434f1911dbb4c2c6d28aad94f2426ddd0c92483"
APFS_SIZE = 5_635_047_424
APFS_SHA = "0c638c90c6dbc7ab037dc932967f95ed97d6aee380d00e808d02e9c7260588b8"
COPY, ZERO2, LZFSE, END = 1, 2, 0x80000007, 0xffffffff


def read_table(dmg):
    """Read the single partition table and nsiz digest from this pinned UDIF."""
    end = dmg.seek(-512, 2)
    trailer = dmg.read(512)
    offset, size = struct.unpack_from(">QQ", trailer, 216)
    if (trailer[:8] != b"koly\0\0\0\4" or not 0 < size <= 1 << 20
            or offset + size != end):
        raise ValueError("unexpected UDIF trailer or resource bounds")
    dmg.seek(offset)
    resources = plistlib.loads(dmg.read(size))["resource-fork"]
    partition, = (item for item in resources["blkx"] if item["Name"] == "Apple_APFS")
    meta, = resources["nsiz"]
    digest = plistlib.loads(meta["Data"])["SHA-256-digest"]
    table = partition["Data"]
    if (partition["ID"] != "3" or len(digest) != 32 or len(table) < 244
            or struct.unpack_from(">4sIQQQ", table) != (b"mish", 1, 34, APFS_SIZE // 512, 0)
            or struct.unpack_from(">II", table, 64) != (2, 32)
            or len(table) != 204 + 40 * struct.unpack_from(">I", table, 200)[0]):
        raise ValueError("unexpected Apple_APFS block table")
    runs = list(struct.iter_unpack(">II4Q", table[204:]))
    return runs, offset, struct.unpack_from(">I", table, 72)[0], digest


def verify_partition(image, runs, data_end, expected_crc, expected_digest):
    """Check the expanded bytes, including the sparse ranges skipped by UDIF."""
    size = image.seek(0, 2)
    image.seek(0)
    header = image.read(48)
    if (len(header) != 48 or size % 4096
            or struct.unpack_from("<4sIQ", header, 32) != (b"NXSB", 4096, size // 4096)):
        raise ValueError("unexpected APFS container geometry")
    if not runs or runs[-1] != (END, 0, size // 512, 0, 0, 0):
        raise ValueError("bad partition terminator")
    image.seek(0)
    full, payload = hashlib.sha256(), hashlib.sha256()
    full_crc = crc = skipped = 0
    for method, reserved, sector, count, offset, length in runs[:-1]:
        n = count * 512
        if (reserved or not n or sector * 512 != image.tell() or image.tell() + n > size
                or method not in (COPY, ZERO2, LZFSE)
                or (method == ZERO2 and (offset or length))
                or (method != ZERO2 and (not length or offset + length > data_end))
                or (method == COPY and length != n)):
            raise ValueError(f"invalid partition run at sector {sector}")
        while n:
            data = image.read(min(n, 4 << 20))
            if not data:
                raise ValueError("short APFS read")
            full.update(data)
            full_crc = zlib.crc32(data, full_crc)
            if method == ZERO2:
                if data != bytes(len(data)):
                    raise ValueError("nonzero data in sparse run")
                skipped += len(data)
            else:
                payload.update(data)
                crc = zlib.crc32(data, crc)
            n -= len(data)
    if image.tell() != size or crc != expected_crc or payload.digest() != expected_digest:
        raise ValueError("partition coverage or UDIF checksums differ")
    return full.hexdigest(), full_crc, skipped


def check(source, expanded):
    for path, size in ((source, DMG_SIZE), (expanded, APFS_SIZE)):
        if not path.is_file() or path.is_symlink() or path.stat().st_size != size:
            raise ValueError(f"expected a {size}-byte regular file at {path}")
    with source.open("rb") as dmg:
        if hashlib.file_digest(dmg, "sha256").hexdigest() != DMG_SHA:
            raise ValueError("expected the original 20H392 OS.dmg")
        runs, bound, crc, digest = read_table(dmg)
    with expanded.open("rb") as image:
        result = verify_partition(image, runs, bound, crc, digest)
    if result != (APFS_SHA, 0xb0df860c, 314_613_760):
        raise ValueError("unexpected expanded APFS data")
    print(f"{len(runs) - 1} runs, {result[2]} zero bytes in sparse ranges")
    print(f"UDIF payload CRC32 {crc:08x}, SHA-256 {digest.hex()}")
    print(f"Expanded partition CRC32 {result[1]:08x}, SHA-256 {result[0]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dmg", type=Path)
    parser.add_argument("apfs", type=Path)
    args = parser.parse_args()
    check(args.dmg, args.apfs)
