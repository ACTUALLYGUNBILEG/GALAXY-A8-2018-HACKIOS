#!/usr/bin/env python3
"""Create a separate HFSX test image from the exact staged A8 20H392 root.

Only the original SHA-256 below is supported. No mount, block device,
in-place update or existing output. A failed copy is never published.
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import tempfile

from inspect_jackpotlte_hfsx import inspect

SOURCE = "feb814759742c73ca914b6ec21b8cd7f9980c0156670f709083d7e53af67f24e"
SIZE = 16 << 30
# Catalog offset 8228 in the first extent at allocation block 183682.
# HFSPlusCatalogFolder for CNID 2, independently counted 13 subdirectories.
ROOT = 183682 * 4096 + 8228
EDITS = ((ROOT + 2, b"\0\0", b"\0\x10"), (ROOT + 84, bytes(4), b"\0\0\0\x0d"))


def copy_root(source, destination, *, readonly_root=False):
    if not source.is_file() or source.stat().st_size != SIZE:
        raise ValueError("expected the 16 GiB staged regular file")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    if shutil.disk_usage(destination.parent).free < SIZE:
        raise ValueError("insufficient space for the new image")
    if inspect(source, plan_root_count=True) != EDITS:
        raise ValueError("unexpected catalog layout or root subfolder count")
    changes = EDITS
    if readonly_root:
        # This exact unmounted image has an unused internal journal (JIB 0x5)
        # and no directory hard links. Keep both journal files allocated.
        # Only clear kHFSVolumeJournaledMask in the two volume headers.
        flags = (bytes.fromhex("80002100"), bytes.fromhex("80000100"))
        changes = ((1024 + 4, *flags), *EDITS, (SIZE - 1024 + 4, *flags))
    original, candidate = hashlib.sha256(), hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".a8-root-") as tmp:
        temp = Path(tmp) / "copy.img"
        with source.open("rb") as src, temp.open("xb") as dst:
            def transfer(length):
                while length:
                    chunk = src.read(min(length, 8 << 20))
                    if not chunk:
                        raise ValueError("short source read")
                    original.update(chunk)
                    candidate.update(chunk)
                    dst.write(chunk)
                    length -= len(chunk)

            for pos, before, after in changes:
                transfer(pos - src.tell())
                if src.read(len(before)) != before:
                    raise ValueError("unexpected volume or root folder fields")
                original.update(before)
                candidate.update(after)
                dst.write(after)
            transfer(SIZE - src.tell())
            if src.read(1) or original.hexdigest() != SOURCE:
                raise ValueError("source does not match the staged 20H392 image")
        with temp.open("rb") as result:
            if hashlib.file_digest(result, "sha256").digest() != candidate.digest():
                raise ValueError("copy readback failed")
        inspect(temp)
        # Windows rename refuses to overwrite. Use an exclusive link on POSIX.
        if os.name == "nt":
            temp.rename(destination)
        else:
            destination.hardlink_to(temp)
    return candidate.hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--readonly-root", action="store_true",
                        help="prepare a non-journaled copy for a read-only provider")
    args = parser.parse_args()
    print(f"{copy_root(args.source, args.destination, readonly_root=args.readonly_root)}  {args.destination.name}")
