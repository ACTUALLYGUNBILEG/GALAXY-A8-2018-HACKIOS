#!/usr/bin/env python3
"""Test folder count checks using an 8 MiB A8 diagnostic fixture, never a device."""
import argparse
import contextlib
import io
from pathlib import Path
import struct
import tempfile

from inspect_jackpotlte_hfsx import inspect, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("diagnostic", type=Path)
    args = parser.parse_args()
    require(args.fixture.is_file() and args.fixture.stat().st_size == 8 << 20,
            "supply the 8 MiB regular file from build_jackpotlte_hfsx_fixture.py")
    data = args.fixture.read_bytes()
    # Independently find the A8HFSX root key, folder record, valence and CNID.
    key = struct.pack(">HIH", 18, 1, 6) + "A8HFSX".encode("utf-16-be")
    prefix = key + struct.pack(">HHII", 1, 0x10, 3, 2)
    require(data.count(prefix) == 1, "expected the counted A8HFSX root")
    root = data.index(prefix) + len(key)
    flag, count = root + 2, root + 84
    require(data[count:count + 4] == struct.pack(">I", 3), "unexpected folder count")
    with tempfile.TemporaryDirectory() as tmp:
        sample = Path(tmp) / "test.hfsx"

        def verify(changes, *, plan=False, error=None):
            candidate = bytearray(data)
            for pos, value in changes:
                candidate[pos:pos + len(value)] = value
            sample.write_bytes(candidate)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    edits = inspect(sample, args.diagnostic, plan_root_count=plan)
            except ValueError as exc:
                if not error or error not in str(exc):
                    raise
                return None
            require(error is None, f"missed {error}")
            return edits

        require(verify([]) == () and verify([], plan=True) == (), "unexpected edit")
        missing = [(flag, bytes(2)), (count, bytes(4))]
        verify(missing, error="missing folder count flag")
        edits = verify(missing, plan=True)
        require(edits == ((flag, bytes(2), b"\0\x10"), (count, bytes(4), b"\0\0\0\x03")),
                "incorrect edit plan")
        verify(missing + [(pos, new) for pos, _, new in edits])
        verify([(flag, bytes(2))], plan=True, error="missing folder count flag")
        verify([(count, bytes(4))], plan=True, error="wrong folder count")
        verify([(root + 4, bytes(4))], plan=True, error="bad valence")
        verify([(1024, b"\0\0")], plan=True, error="header copies differ")
        cat_start, = struct.unpack_from(">I", data, 1024 + 288)
        verify([(cat_start * 4096 + 51, b"\xcf")], plan=True, error="not binary case-sensitive")
        change = data.index(args.diagnostic.read_bytes()) + 128
        verify([(change, bytes([data[change] ^ 1]))],
               plan=True, error="diagnostic executable differs")
    print("PASS: valid and uninitialized root, edit round trip, bad flags, "
          "counts, valence, comparison mode, header and PID 1")


if __name__ == "__main__":
    main()
