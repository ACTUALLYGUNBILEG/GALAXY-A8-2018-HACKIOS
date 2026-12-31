#!/usr/bin/env python3
"""Read-only TWRP check of the A8 file-backed root with a linked ARM64 kernel.

Use only after independently checking the entire file SHA-256. Never mount,
unmount or write the phone. Cache a bounded set of metadata and sampled pages
in process memory. By default model shutdown on a private superblock copy.
Use --unmounted for a second check against unchanged on-disk metadata.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import sys

from check_jackpotlte_recovery import (DIGEST, IMAGE, PARTITION, SIZE, check_partition, crc32c,
                                       inspect_super, require, survey)
from check_jackpotlte_root import (DIRECTORY_CASES, MOUNT_CASES, PAGING_CASES, SLIDE, USERDATA_START, check,
                                  mount_version, parse_boot, parse_macho, read_symbols, reference_tools_path)
from check_jackpotlte_target import CATALOG, PAIR_ARGS, valid_md0_command

SECTORS = 52576256


class Snapshot:
    """4 KiB reads within p25 only, with no file or partition write interface."""

    def __init__(self, read):
        self.read_device = read
        self.cache = {}
        self.position = 0

    def seek(self, offset, whence=0):
        require(whence in (0, 2), "unexpected seek")
        self.position = offset + (SECTORS * 512 if whence == 2 else 0)
        require(0 <= self.position <= SECTORS * 512, "seek outside p25")
        return self.position

    def read(self, n):
        block, offset = divmod(self.position, 4096)
        require(0 < n <= 4096 - offset and self.position + n <= SECTORS * 512,
                "invalid read size or offset")
        if block not in self.cache:
            require(len(self.cache) < 4200, "sample limit exceeded")
            data = self.read_device(f"dd if={PARTITION} bs=4096 skip={block} count=1 2>/dev/null")
            require(len(data) == 4096, "short USB read")
            self.cache[block] = bytes(data)
        self.position += n
        return self.cache[block][offset:offset + n]

    def model_unmount(self):
        self.seek(0)
        block = bytearray(self.read(4096))
        inspect_super(block[1024:2048], SECTORS)
        flags, ro = struct.unpack_from("<II", block, 1024 + 96)
        require(flags & 4 and struct.unpack_from("<H", block, 1024 + 58)[0] == 1
                and not any(block[1256:1260]) and not ro & 0x10000,
                "need a mounted journal with valid state and no outstanding orphan list")
        struct.pack_into("<I", block, 1024 + 96, flags & ~4)
        if ro & 0x400:
            struct.pack_into("<I", block, 2044, crc32c(block[1024:2044]))
        self.cache[0] = bytes(block)


def inspect(read, kernel, boot, reg, reference, *, unmounted=False):
    if unmounted:
        before = check_partition(read, unmounted=True)
        print("Checking unmounted p25 with unchanged on-disk metadata")
    else:
        survey(read)
        require(read(f"stat -c '%s' {IMAGE}").strip() == str(SIZE).encode(), "missing root image")
    gpt = read("dd if=/dev/block/mmcblk0 bs=512 skip=1 count=33 2>/dev/null")
    require(len(gpt) == 33 * 512 and struct.unpack_from("<QII", gpt, 72) == (2, 128, 128)
            and struct.unpack_from("<QQ", gpt, 512 + 24 * 128 + 32) ==
            (USERDATA_START, USERDATA_START + SECTORS - 1), "unexpected GPT layout")
    symbols = {k: v - SLIDE for k, v in read_symbols(kernel)[1].items()}
    segments = parse_macho(kernel)["segments"]
    gpt = bytes(gpt)
    outer = Snapshot(read)
    probe = CATALOG in kernel
    if not unmounted:
        check(kernel, symbols, segments, boot, reg, "mounted", outer, gpt=gpt, probe=probe)
        outer.model_unmount()
        print("Modeling clean unmount in PC memory only")
    check(kernel, symbols, segments, boot, reg, "valid", outer, reference, gpt=gpt, probe=probe)
    if probe:
        check(kernel, symbols, segments, boot, reg, "bad-launchd", outer, gpt=gpt, probe=True)
        if b"v47 private vnode test\0" in kernel:
            check(kernel, symbols, segments, boot, reg, "bad-range", outer, gpt=gpt, probe=True)
        version = mount_version(kernel)
        if version:
            for case in MOUNT_CASES:
                if case in DIRECTORY_CASES and version not in (b"v49", b"v50", b"v51", b"v52", b"v53", b"v54", b"v55", b"v56"):
                    continue
                if case in PAGING_CASES and version not in (b"v50", b"v51", b"v52", b"v53", b"v54", b"v55", b"v56"):
                    continue
                check(kernel, symbols, segments, boot, reg, case, outer, gpt=gpt, probe=True)
    if unmounted:
        require(before == check_partition(read, unmounted=True)
                and outer.cache[0][1024:2048] == before[2], "partition state changed during check")
    print(f"Sampled {len(outer.cache)} p25 blocks. This test does not boot the phone.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("boot", type=Path)
    parser.add_argument("root", type=Path, help="local reference HFSX file")
    parser.add_argument("--reference-tools", type=Path)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--unmounted", action="store_true", help="require clean, unmounted p25")
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    sys.path.insert(0, str(reference_tools_path(args.reference_tools)))
    import adt
    boot = args.boot.read_bytes()
    payload = parse_boot(boot)["ramdisk"]
    base = b"debug=0x14 cpus=1 keepsyms=1 rd=a8file"
    kernel = args.kernel.read_bytes()
    command = payload[72:680].rstrip(b"\0")
    if CATALOG in kernel:
        require(valid_md0_command(kernel, command), "unexpected BOOT mode")
        if command == PAIR_ARGS.encode():
            from jackpotlte_pair import check_payload
            check_payload(payload, kernel)
    else:
        require(command in (base, base + b" a8ram=1"), "unexpected BOOT mode")
    offset, length = struct.unpack_from("<QQ", payload, 32)
    tree, _ = adt.parse(payload[offset:offset + length])
    reg = next(node for node in tree.children if node.name == "jackpotlte-emmc").prop("reg")

    def read(cmd):
        return subprocess.check_output([args.adb, "-d", "exec-out", cmd], timeout=20)

    require(args.root.is_file() and args.root.stat().st_size == SIZE, "unexpected local file")
    with args.root.open("rb") as reference:
        require(hashlib.file_digest(reference, "sha256").hexdigest() == DIGEST, "local hash mismatch")
        inspect(read, kernel, boot, reg, reference, unmounted=args.unmounted)


if __name__ == "__main__":
    main()
