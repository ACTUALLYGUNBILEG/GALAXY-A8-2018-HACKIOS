#!/usr/bin/env python3
"""Create a SWEETXNU payload variant with a different boot-argument line."""

from __future__ import annotations

import argparse
import hashlib
import struct
from pathlib import Path


MAGIC = b"SWEETXNU"
VERSION = 1
CMDLINE_OFFSET = 0x48
CMDLINE_CAPACITY = 608


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="existing raw SWEETXNU payload")
    parser.add_argument("output", type=Path, help="new payload path; must not exist")
    parser.add_argument("cmdline", help="replacement ASCII XNU boot-argument line")
    args = parser.parse_args()

    if not args.source.is_file():
        raise SystemExit(f"source payload not found: {args.source}")
    if args.output.exists():
        raise SystemExit(f"refusing to overwrite existing output: {args.output}")

    data = bytearray(args.source.read_bytes())
    if len(data) < CMDLINE_OFFSET + CMDLINE_CAPACITY:
        raise SystemExit("payload is too short to contain the complete boot-argument field")
    if data[:8] != MAGIC:
        raise SystemExit("source does not have the SWEETXNU payload signature")
    version = struct.unpack_from("<I", data, 8)[0]
    if version != VERSION:
        raise SystemExit(f"unsupported SWEETXNU payload version: {version}")

    old_cmdline = bytes(data[CMDLINE_OFFSET:CMDLINE_OFFSET + CMDLINE_CAPACITY])
    old_cmdline = old_cmdline.split(b"\0", 1)[0].decode("ascii", "replace")
    encoded = args.cmdline.encode("ascii", "strict")
    if not encoded or b"\0" in encoded:
        raise SystemExit("replacement boot-argument line must be non-empty and contain no NUL")
    if len(encoded) >= CMDLINE_CAPACITY:
        raise SystemExit(f"replacement boot-argument line exceeds {CMDLINE_CAPACITY - 1} bytes")

    data[CMDLINE_OFFSET:CMDLINE_OFFSET + CMDLINE_CAPACITY] = bytes(CMDLINE_CAPACITY)
    data[CMDLINE_OFFSET:CMDLINE_OFFSET + len(encoded)] = encoded
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("xb") as stream:
        stream.write(data)

    print(f"old_cmdline={old_cmdline!r}")
    print(f"new_cmdline={args.cmdline!r}")
    print(f"payload_bytes={len(data)}")
    print(f"payload_sha256={hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
