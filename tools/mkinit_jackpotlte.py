#!/usr/bin/env python3
"""Retain the iOS deployment target when wrapping the A8 diagnostic object."""
import argparse
import hashlib
from pathlib import Path
import struct

from check_jackpotlte_target import build_version

HELPER_SHA256 = "79b8585105d4ecfc6f47542563577d0c55c22e7eaa517cffb367cf24e7c4e8ac"


def wrap(helper, obj):
    if hashlib.sha256(helper.encode()).hexdigest() != HELPER_SHA256:
        raise ValueError("unexpected donor mkinit.py")
    platform, minimum, sdk = build_version(obj, filetype=1)
    if (platform, minimum) != (2, 16 << 16):
        raise ValueError("expected an iPhoneOS 16.0 ARM64 object")
    # The pinned static executable writer rebuilds the command list from
    # scratch. Add LC_BUILD_VERSION before it lays out and signs our code.
    anchor = "    cmds = [\n"
    if helper.count(anchor) != 1:
        raise ValueError("unexpected pinned mkinit command list")
    version = struct.pack("<6I", 0x32, 24, platform, minimum, sdk, 0)
    patched = helper.replace(anchor, anchor + "        target_command,\n")
    namespace = {"__name__": "mkinit", "target_command": version}
    exec(compile(patched, "mkinit.py", "exec"), namespace)
    result = namespace["build"](obj)
    if build_version(result) != (platform, minimum, sdk):
        raise ValueError("diagnostic lost its deployment target")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("helper", type=Path, help="pinned donor tools/mkinit.py")
    parser.add_argument("object", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    image = wrap(args.helper.read_text(), args.object.read_bytes())
    with args.output.open("xb") as stream:
        stream.write(image)
    print(f"{args.output} arm64 iPhoneOS 16.0, {len(image)} bytes")
