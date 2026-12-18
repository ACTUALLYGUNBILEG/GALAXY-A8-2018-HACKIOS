#!/usr/bin/env python3
"""Check ARM64 build versions and the actual A8 XNU exec compile line."""
import argparse
from pathlib import Path
import struct


def check_source(original, prepared):
    """Compare with the pinned clean tree, including after DXB's patch pass."""
    for name in ("bsd/kern/ubc_subr.c", "osfmk/vm/vm_shared_region.c"):
        if (original / name).read_bytes() != (prepared / name).read_bytes():
            raise ValueError(f"expected unmodified {name}")
    name = "bsd/kern/bsd_init.c"
    source = (original / name).read_text()
    output = (prepared / name).read_text()
    start = source.index("if (!bsd_rooted_ramdisk()) {")
    end = source.index("\n\t}\n", start) + len("\n\t}\n")
    if output.count(source[start:end]) != 1 or output.count("FSIOC_KERNEL_ROOTAUTH") != 1:
        raise ValueError("unexpected change to root authentication")
    print("Upstream UBC, VM shared region and root authentication checks preserved")


def build_version(data, filetype=2):
    """Read LC_BUILD_VERSION from a thin arm64 executable or dynamic linker."""
    if len(data) < 32:
        raise ValueError("truncated Mach header")
    magic, cpu, subtype, kind, count, size = struct.unpack_from("<6I", data)
    if (magic, cpu, subtype, kind) != (0xfeedfacf, 0x100000c, 0, filetype):
        raise ValueError(f"expected thin arm64 Mach-O type {filetype}")
    offset, end = 32, 32 + size
    if end > len(data) or count > size // 8:
        raise ValueError("bad Mach-O command area")
    targets = []
    for _ in range(count):
        if offset + 8 > end:
            raise ValueError("short load command")
        cmd, length = struct.unpack_from("<II", data, offset)
        if length < 8 or length % 8 or offset + length > end:
            raise ValueError("bad load command length")
        if cmd == 0x32:  # LC_BUILD_VERSION
            if length < 24:
                raise ValueError("short LC_BUILD_VERSION")
            platform, minimum, sdk, tools = struct.unpack_from("<4I", data, offset + 8)
            if length != 24 + 8 * tools:
                raise ValueError("bad LC_BUILD_VERSION tools")
            targets.append((platform, minimum, sdk))
        elif cmd in (0x24, 0x25, 0x2f, 0x30):
            raise ValueError("unexpected legacy minimum version")
        offset += length
    if offset != end or len(targets) != 1:
        raise ValueError("expected exactly one LC_BUILD_VERSION")
    return targets[0]


def check(data, lines):
    platform, minimum, sdk = build_version(data)
    if (platform, minimum) != (2, 16 << 16):
        raise ValueError(f"expected iOS 16.0, got platform {platform}, min {minimum:#x}")
    if any(s not in data for s in (b"v45 iPhoneOS exec target\0", b"v45 iPhoneOS md0 control\0")):
        raise ValueError("missing v45 iPhoneOS control or exec marker")
    seen = False
    for line in lines:
        if "/bsd/kern/kern_exec.c" not in line or "clang -c " not in line:
            continue
        args = set(line.split())
        if not {"-DXNU_TARGET_OS_IOS", "-DXNU_PLATFORM_iPhoneOS",
                "-miphoneos-version-min=16.0", "-DARM64_BOARD_CONFIG_A5XELTE"} <= args:
            raise ValueError("missing iPhoneOS target flags on kern_exec.c")
        if any(a.startswith(("-DXNU_TARGET_OS_OSX", "-DXNU_PLATFORM_MacOSX",
                             "-mmacosx-version-min=")) for a in args):
            raise ValueError("mixed desktop and iOS targets")
        seen = True
    if not seen:
        raise ValueError("missing kern_exec.c compile command")
    print(f"iPhoneOS arm64 kernel, minimum 16.0, SDK field {sdk:#x}, exec flags and stage 313 OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="store_true", help="compare clean and prepared XNU trees")
    parser.add_argument("kernel", type=Path, help="kernel or clean XNU tree")
    parser.add_argument("log", type=Path, help="build log or prepared XNU tree")
    args = parser.parse_args()
    if args.source:
        check_source(args.kernel, args.log)
    else:
        with args.log.open(encoding="utf-8", errors="replace") as log:
            check(args.kernel.read_bytes(), log)
