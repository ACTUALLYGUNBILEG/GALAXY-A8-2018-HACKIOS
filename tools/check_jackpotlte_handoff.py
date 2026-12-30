#!/usr/bin/env python3
"""Replay the v65 A8 handoff collision in memory and validate its replacement."""
import argparse
from pathlib import Path
import struct
import zlib

from a530n_boot import parse_boot, parse_dtbh
from check_jackpotlte_dyld import check, check_error_case
from check_jackpotlte_target import PAIR_ARGS
from inspect_jackpotlte_hfsx import require
from jackpotlte_pair import (DYLD_OFFSET, FDT_START, FDT_END, FILES,
                             check_fdt_gap, make_pair)


def copies(payload):
    """Compare the contents the shim uses, independent of their file offsets."""
    magic, version, count, va, pc, tree, n, end, pa, memory = struct.unpack_from("<8sII7Q", payload)
    require((magic, version) == (b"SWEETXNU", 1) and 1 < count <= 32, "bad A8 header")
    require(payload[72:680] == PAIR_ARGS.encode().ljust(608, b"\0"), "wrong arguments")
    last = 680 + 32 * count
    segments = []
    for i in range(count):
        addr, size, start, used = struct.unpack_from("<4Q", payload, 680 + 32*i)
        require(last <= start <= start + used <= tree and used <= size, "bad segment")
        segments.append((addr, size, payload[start:start+used]))
        last = start + used
    require(last == tree and n and tree + n <= len(payload), "bad ADT")
    return (va, pc, end, pa, memory), payload[tree:tree+n], segments


def overlay(payload, data):
    require(len(data) <= FDT_END - FDT_START, "test FDT too large")
    return payload[:FDT_START] + data + payload[FDT_START + len(data):]


def compare(before, after, directory):
    old, new = parse_boot(before), parse_boot(after)
    a, b = old.pop("ramdisk"), new.pop("ramdisk")
    require(old == new, "Android BOOT components other than initrd changed")
    check_fdt_gap(b)
    refs = copies(a)
    disk = make_pair(directory)
    require(refs[-1][-1][2] == disk and refs == copies(b), "shim inputs changed")
    require(copies(overlay(b, b"\xa5" * (FDT_END - FDT_START))) == refs,
            "full handoff window intersects a copy")
    table = old["dt"]
    _, rows = parse_dtbh(table)
    for row in rows:
        pos, size = row[5:7]
        dt = table[pos:pos+size]
        require(len(dt) == size and dt.startswith(b"\xd0\x0d\xfe\xed"), "bad Samsung DTB")
        require(copies(overlay(b, dt)) == refs, "DTB affects protected layout")
    print(f"{len(rows)} DTBs and full 1 MiB fill preserved {len(refs[-1])} segments and ADT")

    # Model the shifts inferred from three page CRCs. This is a placement
    # test, not a reconstruction of the phone's runtime /chosen properties.
    rev, = (r for r in rows if r[3] == 7)
    dt = table[rev[5]:rev[5]+rev[6]]
    pos = dt.index(b"chosen\0")
    model = bytes(16) + dt[:pos] + bytes(0x6ac) + dt[pos:]
    require(copies(overlay(b, model)) == refs, "expanded DTB intersects a copy")
    damaged = copies(overlay(a, model))[-1][-1][2][DYLD_OFFSET:]
    pages = [zlib.crc32(damaged[i:i+16384]) for i in range(0x80000, 0x94000, 16384)]
    require((pages[0], pages[2], pages[3]) == (0xbb076163, 0x885bd56e, 0xf947b50c),
            "did not reproduce stages 512, 514, 515")
    require(FDT_START - a.index(disk) - DYLD_OFFSET == 0x68d20, "wrong old dyld placement")
    print("v65 model CRCs (512, 514 and 515 match)", *(f"{x:08x}" for x in pages))
    images = {"/sbin/a8launchd": disk[:FILES[0][1]],
              "/usr/lib/dyld": disk[DYLD_OFFSET:DYLD_OFFSET+FILES[1][1]]}
    for slide in (0x140000000, 0x151238000):
        check_error_case(images, slide, "v65 handoff", 0x68d20,
                         damaged[0x68d20:0x68d20+len(model)],
                         [0x62cf8, 0x5bdc4, 0x5bd90, 0x526d4, 0x4788,
                          0xd034, 0x302c, 0x2fa4, 0x13d0c],
                         task=0x30303030, size=0x6d69662f5a5c0000)
        check(images, slide, b"/sbin/launchd")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("v65", type=Path)
    parser.add_argument("v66", type=Path)
    parser.add_argument("directory", type=Path, help="private 20H392 launchd and dyld")
    args = parser.parse_args()
    compare(args.v65.read_bytes(), args.v66.read_bytes(), args.directory)
