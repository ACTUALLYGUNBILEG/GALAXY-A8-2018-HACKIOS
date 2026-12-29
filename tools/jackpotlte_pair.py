#!/usr/bin/env python3
"""Build the local 20H392 virtual md0. Never include these files in CI."""
import argparse
import hashlib
from pathlib import Path
import struct

from check_jackpotlte_target import PAIR_ARGS, pair_capable
from inspect_jackpotlte_hfsx import IOS16_FILES

PAGE = 16384
FILES = (("launchd", *IOS16_FILES["/sbin/a8launchd"]), ("dyld", *IOS16_FILES["/usr/lib/dyld"]))
DYLD_OFFSET, SIZE = 557056, 1490944


def check_file(data, name, size, digest):
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"expected the original 20H392 arm64 {name}")


def make_pair(directory):
    disk = bytearray()
    for item in FILES:
        data = (directory / item[0]).read_bytes()
        check_file(data, *item)
        disk.extend(data)
        disk.extend(bytes(-len(data) % PAGE))
    check_pair(disk)
    return bytes(disk)


def check_pair(disk):
    if len(disk) != SIZE:
        raise ValueError("wrong two-file md0 length")
    for start, end, item in zip((0, DYLD_OFFSET), (DYLD_OFFSET, SIZE), FILES):
        stop = start + item[1]
        check_file(disk[start:stop], *item)
        if any(disk[stop:end]):
            raise ValueError(f"nonzero padding after {item[0]}")


def check_payload(payload, kernel):
    if not pair_capable(kernel) or payload[72:680] != PAIR_ARGS.encode().ljust(608, b"\0"):
        raise ValueError("wrong two-file kernel or command")
    magic, version, count = struct.unpack_from("<8sII", payload)
    if magic != b"SWEETXNU" or version != 1 or not 1 < count <= 32:
        raise ValueError("bad payload header")
    address, length, start, used = struct.unpack_from("<4Q", payload, 680 + 32 * (count - 1))
    tree, _, end = struct.unpack_from("<3Q", payload, 32)
    if (length != SIZE or used != SIZE or address % 4096 or address + SIZE != end or
            start < 680 + 32 * count or start + SIZE != tree or tree > len(payload)):
        raise ValueError("bad two-file md0 extent")
    check_pair(payload[start:tree])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="private directory with launchd and dyld")
    parser.add_argument("output", type=Path, help="new local md0 file")
    args = parser.parse_args()
    disk = make_pair(args.directory)
    with args.output.open("xb") as f:
        f.write(disk)
    print(f"20H392 virtual disk {len(disk)} bytes, SHA-256 {hashlib.sha256(disk).hexdigest()}")
    print(PAIR_ARGS)
