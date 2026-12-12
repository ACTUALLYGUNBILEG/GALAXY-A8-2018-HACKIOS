#!/usr/bin/env python3
"""Restore an APFS decmpfs type-14 file from its two xattr streams.

The ResourceFork is a table of little-endian block offsets followed by 64 KiB
chunks. Compressed chunks use the ZBM codec. A chunk beginning with 0xFF is
stored verbatim after that marker; it must not be passed to the ZBM decoder.

Build libzbitmap from the MIT-licensed ipsw-unpack-toolkit source and pass its
shared-library path with --library. This script never changes the source xattrs
or the original zero-byte file; it atomically replaces only the requested output.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import struct
import tempfile
from pathlib import Path


BLOCK_SIZE = 0x10000
DECMPFS_TYPE_LZBITMAP = 14


def restore(decmpfs_path: Path, resource_path: Path, library_path: Path, output_path: Path) -> tuple[int, int, int]:
    header = decmpfs_path.read_bytes()
    if len(header) != 16:
        raise ValueError(f"decmpfs header must be 16 bytes, got {len(header)}")
    compression_type = struct.unpack_from("<I", header, 4)[0]
    expected_size = struct.unpack_from("<Q", header, 8)[0]
    if compression_type != DECMPFS_TYPE_LZBITMAP:
        raise ValueError(f"expected decmpfs type 14, got {compression_type}")
    if expected_size <= 0:
        raise ValueError(f"invalid uncompressed size: {expected_size}")

    resource = resource_path.read_bytes()
    if len(resource) < 8:
        raise ValueError("resource fork is too short")
    table_bytes = struct.unpack_from("<I", resource, 0)[0]
    if table_bytes % 4 or table_bytes > len(resource):
        raise ValueError(f"invalid offset-table size: {table_bytes}")
    offset_count = table_bytes // 4
    expected_blocks = (expected_size + BLOCK_SIZE - 1) // BLOCK_SIZE
    if offset_count != expected_blocks + 1:
        raise ValueError(
            f"offset table has {offset_count} entries; expected {expected_blocks + 1}"
        )
    offsets = struct.unpack_from(f"<{offset_count}I", resource, 0)
    if offsets[0] != table_bytes or offsets[-1] != len(resource):
        raise ValueError("offset table boundaries do not match the resource fork")

    decoder_library = ctypes.CDLL(str(library_path))
    decoder = decoder_library.zbm_decompress
    decoder.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    decoder.restype = ctypes.c_int
    decoded_buffer = ctypes.create_string_buffer(BLOCK_SIZE)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.", suffix=".partial", dir=output_path.parent
    )
    compressed_count = 0
    raw_count = 0
    written = 0
    try:
        with os.fdopen(fd, "wb") as output:
            for index in range(expected_blocks):
                start, end = offsets[index], offsets[index + 1]
                if start < table_bytes or end <= start or end > len(resource):
                    raise ValueError(f"invalid offset pair for block {index}: {start}, {end}")
                chunk = resource[start:end]
                wanted = min(BLOCK_SIZE, expected_size - written)

                if chunk[0] == 0xFF:
                    if len(chunk) != wanted + 1:
                        raise ValueError(
                            f"raw block {index} has {len(chunk)} bytes; expected {wanted + 1}"
                        )
                    output.write(chunk[1:])
                    raw_count += 1
                    written += wanted
                    continue

                source_buffer = ctypes.create_string_buffer(chunk, len(chunk))
                decoded_length = ctypes.c_size_t(0)
                result = decoder(
                    decoded_buffer,
                    BLOCK_SIZE,
                    source_buffer,
                    len(chunk),
                    ctypes.byref(decoded_length),
                )
                if result != 0:
                    raise ValueError(f"ZBM decoder returned {result} for block {index}")
                if decoded_length.value != wanted:
                    raise ValueError(
                        f"block {index} decoded to {decoded_length.value} bytes; expected {wanted}"
                    )
                output.write(decoded_buffer.raw[: decoded_length.value])
                compressed_count += 1
                written += decoded_length.value

            output.flush()
            os.fsync(output.fileno())

        if written != expected_size or os.path.getsize(temporary_name) != expected_size:
            raise ValueError(f"restored {written} bytes; expected {expected_size}")
        os.replace(temporary_name, output_path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise

    return compressed_count, raw_count, written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decmpfs", required=True, type=Path)
    parser.add_argument("--resource", required=True, type=Path)
    parser.add_argument("--library", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    compressed, raw, size = restore(args.decmpfs, args.resource, args.library, args.output)
    print(
        f"restored {args.output}: {size} bytes "
        f"({compressed} compressed chunks, {raw} raw chunks)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
