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

STARTUP_SIZE = 14270464
STARTUP_SHA = "8ca7282083733c74287cfa5546b836acf3fbc70de7c2f0eeff1bfcb62c0fea61"

# Samsung writes its live FDT inside the Android initrd. The A8 v65
# trace places it at +16 MiB. Keep a full MiB clear, including growth
# in /chosen. This concerns source offsets only, never XNU target VAs.
FDT_START = 16 << 20
FDT_END = 17 << 20


def pair_source_offset(previous_end):
    if previous_end > FDT_START:
        raise ValueError("kernel sources reach the Samsung FDT window")
    return FDT_END


def check_fdt_gap(payload):
    """Reject overlap by any source copied by the v34 shim, including the ADT."""
    if len(payload) < FDT_END:
        raise ValueError("missing Samsung FDT gap")
    magic, version, count = struct.unpack_from("<8sII", payload)
    tree, tree_size = struct.unpack_from("<QQ", payload, 32)
    if (magic != b"SWEETXNU" or version != 1 or not 1 < count <= 32 or
            not tree_size or tree_size > 1 << 20 or tree + tree_size > len(payload)):
        raise ValueError("bad handoff table or ADT")
    end = 680 + count * 32
    for i in range(count - 1):
        _, _, start, used = struct.unpack_from("<4Q", payload, 680 + 32*i)
        if start < end or start + used > FDT_START:
            raise ValueError("kernel source overlaps handoff table, segment or FDT")
        end = start + used
    _, size, start, used = struct.unpack_from("<4Q", payload, 680 + 32*(count - 1))
    if (start != FDT_END or used != size or size not in (SIZE, STARTUP_SIZE) or start + used != tree
            or any(payload[end:start])):
        raise ValueError("expected an unused Samsung FDT window followed by md0")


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


def check_disk(disk, kernel):
    if len(disk) == SIZE:
        check_pair(disk)
        return
    if (len(disk) != STARTUP_SIZE or hashlib.sha256(disk).hexdigest() != STARTUP_SHA or
            b"v68 startup disk ready\0" not in kernel or b"v67 VM page bytes\0" not in kernel or
            bytes.fromhex(STARTUP_SHA) not in kernel):
        raise ValueError("unexpected startup disk or kernel")
    check_pair(disk[:SIZE])


def check_payload(payload, kernel):
    if not pair_capable(kernel) or payload[72:680] != PAIR_ARGS.encode().ljust(608, b"\0"):
        raise ValueError("wrong two-file kernel or command")
    magic, version, count = struct.unpack_from("<8sII", payload)
    if magic != b"SWEETXNU" or version != 1 or not 1 < count <= 32:
        raise ValueError("bad payload header")
    address, length, start, used = struct.unpack_from("<4Q", payload, 680 + 32 * (count - 1))
    tree, _, end = struct.unpack_from("<3Q", payload, 32)
    if (length != used or address % (PAGE if length == STARTUP_SIZE else 4096) or address + length != end or
            start < 680 + 32 * count or start + length != tree or tree > len(payload)):
        raise ValueError("bad two-file md0 extent")
    check_disk(payload[start:tree], kernel)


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
