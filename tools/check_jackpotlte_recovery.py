#!/usr/bin/env python3
"""Read-only TWRP storage survey. No mount, repair, file transfer or partition write."""
import argparse
from functools import lru_cache
import struct
import subprocess

IMAGE = "/data/a8ios16.img"
PARTITION = "/dev/block/mmcblk0p25"
SIZE = 16 << 30
DIGEST = "8d6c7cc54a795e6b730bd58a1b056948a0edd6869cf73522332ba29153deec32"


def require(ok, message):
    if not ok:
        raise ValueError(message)


@lru_cache(maxsize=256)
def crc_byte(value):
    for _ in range(8):
        value = (value >> 1) ^ (0x82f63b78 if value & 1 else 0)
    return value


def crc32c(data, seed=0xffffffff):
    for c in data:
        seed = (seed >> 8) ^ crc_byte((seed ^ c) & 255)
    return seed


def inspect_super(sb, sectors):
    """Check geometry while /data is mounted. Its journal may still be active."""
    require(len(sb) == 1024, "short superblock read")

    def u16(off):
        return struct.unpack_from("<H", sb, off)[0]

    def u32(off):
        return struct.unpack_from("<I", sb, off)[0]

    require(u16(56) == 0xef53 and u32(20) == 0 and u32(24) == u32(28) == 2
            and u16(88) in (256, 512), "unsupported ext4 block or inode layout")
    flags = u32(96)
    require(flags & 0x42 == 0x42 and not flags & ~0x162c6
            and not u32(100) & 0x200, "unsupported ext4 features")
    require(not flags & 0x80 or (not u32(336) and u16(254) == 64),
            "unsupported 64-bit group layout")
    require(SIZE // 4096 <= u32(4) <= sectors // 8
            and 0 < u32(32) <= 32768 and 0 < u32(40) <= 32768 and not u32(40) % (4096 // u16(88)),
            "invalid ext4 geometry")
    require(2 <= u32(0) <= ((u32(4) - 1) // u32(32) + 1) * u32(40),
            "bad inode count")
    if u32(100) & 0x400:
        require(sb[373] == 1 and crc32c(sb[:1020]) == u32(1020), "ext4 checksum mismatch")
    require(not u16(58) & 2, "ext4 reports errors")
    return u32(4), u16(88), bool(flags & 4)


def check_directory(read, sb, blocks, inode_size):
    """Read only the first group descriptor and root inode. No directory listings."""
    def read_at(offset, size):
        data = read(f"dd if={PARTITION} bs={size} skip={offset // size} count=1 2>/dev/null")
        require(len(data) == size, "short ext4 metadata read")
        return bytearray(data)

    flags, ro = struct.unpack_from("<II", sb, 96)
    group = read_at(4096, 64 if flags & 0x80 else 32)
    seed = struct.unpack_from("<I", sb, 624)[0] if flags & 0x2000 else crc32c(sb[104:120])
    if ro & 0x400:
        checksum = struct.unpack_from("<H", group, 30)[0]
        group[30:32] = bytes(2)
        require(crc32c(bytes(4) + group, seed) & 0xffff == checksum, "bad group descriptor")
    table = struct.unpack_from("<I", group, 8)[0]
    require(0 < table < blocks and not any(group[40:44]), "invalid root inode table")
    inode = read_at(table * 4096 + inode_size, inode_size)
    if ro & 0x400:
        checksum = inode[124:126] + inode[130:132]
        inode[124:126] = inode[130:132] = bytes(2)
        crc = crc32c(struct.pack("<I", 2) + inode[100:104] + inode, seed)
        require(struct.unpack_from("<H", inode, 128)[0] >= 4
                and struct.pack("<I", crc) == checksum, "bad root inode checksum")
    require(struct.unpack_from("<H", inode)[0] & 0xf000 == 0x4000
            and struct.unpack_from("<I", inode, 4)[0] == 4096 and not any(inode[108:112])
            and not any(inode[20:24]) and any(inode[26:28]), "invalid root directory inode")
    attr = struct.unpack_from("<I", inode, 32)[0]
    require(attr & 0x80000 and not attr & 0x50101804,
            "unsupported directory flags (index, encryption or inline data)")
    magic, entries, limit, depth, _, logical, length, physical = struct.unpack_from(
        "<4H4I", inode, 40)
    require((magic, entries, limit, depth, logical, length) == (0xf30a, 1, 4, 0, 0, 1)
            and 0 < physical < blocks, "unsupported root directory extent")


def check_partition(read, *, unmounted=False):
    def text(command):
        return read(command).decode("utf-8", "replace").strip()

    require(text("getprop ro.twrp.boot") == "1" and text("getprop ro.twrp.version")
            and text("getprop ro.twrp.fastbootd") != "1", "need TWRP recovery")
    require(text("getprop ro.product.device") == "jackpotlte"
            and text("getprop ro.boot.em.model") == "SM-A530N", "unexpected device")
    require(text("id -u") == "0", "need recovery shell access")
    # Accept only a direct ext4 mount on p25. Reject mapped or bind-mounted data.
    entries = [s.split() for s in text("cat /proc/self/mountinfo").splitlines()]
    matches = [e for e in entries if len(e) >= 10 and e[4] == "/data"]
    dev = text("cat /sys/class/block/mmcblk0p25/dev")
    require(dev and entries and all(len(e) >= 10 and "-" in e for e in entries),
            "missing device or mount information")
    if unmounted:
        require(not matches and not any(e[2] == dev for e in entries),
                "p25 must be unmounted, including any bind mounts")
    else:
        require(len(matches) == 1 and matches[0][3] == "/", "need one existing /data mount")
        entry = matches[0]
        source = entry[entry.index("-") + 1:]
        require(len(source) >= 3 and source[0] == "ext4" and entry[2] == dev
                and not any(e[4] == IMAGE for e in entries),
                "need direct ext4 on mmcblk0p25 without a mount over the image")
    require("PARTNAME=USERDATA" in text("cat /sys/class/block/mmcblk0p25/uevent").splitlines(),
            "partition label mismatch")
    start = int(text("cat /sys/class/block/mmcblk0p25/start"))
    sectors = int(text("cat /sys/class/block/mmcblk0p25/size"))
    require(start == 8480768 and sectors == 52576256
            and sectors * 512 == int(text(f"blockdev --getsize64 {PARTITION}")),
            "partition geometry mismatch")
    sb = read(f"dd if={PARTITION} bs=1024 skip=1 count=1 2>/dev/null")
    blocks, inode_size, recover = inspect_super(sb, sectors)
    if unmounted:
        require(not recover and sb[58:60] == b"\x01\x00" and not any(sb[232:236])
                and not struct.unpack_from("<I", sb, 100)[0] & 0x10000,
                "need clean ext4 without journal or orphan recovery")
    check_directory(read, sb, blocks, inode_size)
    return start, sectors, sb, blocks, inode_size, recover


def survey(read, verify=False):
    def text(command):
        return read(command).decode("utf-8", "replace").strip()

    start, sectors, _, blocks, inode_size, recover = check_partition(read)
    require(text("stat -c '%i %s' /data").split() == ["2", "4096"],
            "need inode 2 and a one-block root directory")
    unit, avail = map(int, text("stat -f -c '%S %a' /data").split())
    require(unit == 4096 and 0 <= avail <= blocks, "invalid space report")
    print(f"SM-A530N p25 start {start}, sectors {sectors}, ext4 blocks {blocks}, "
          f"inode size {inode_size}, available {unit * avail} bytes, journal recovery flag {int(recover)}")
    exists = text(f"if [ -e {IMAGE} ] || [ -L {IMAGE} ]; then echo present; else echo absent; fi")
    if exists == "absent":
        require(not verify, "expected image is absent")
        require(unit * avail >= SIZE, "less than 16 GiB available")
        print("File absent. Size fits before metadata overhead. Preserve USERDATA.")
    else:
        require(exists == "present", "could not confirm path state")
        mode, uid, links, size, allocated = text(f"stat -c '%f %u %h %s %b' {IMAGE}").split()
        require(int(mode, 16) & 0o170022 == 0o100000 and uid == "0" and links == "1"
                and int(size) == SIZE and int(allocated) >= SIZE // 512,
                "existing path fails file checks, leave it untouched")
        if verify:
            require(text(f"sha256sum {IMAGE}").split() == [DIGEST, IMAGE], "image hash mismatch")
            print("Existing image SHA-256 matches the local read-only 20H392 copy.")
        else:
            print("Existing file detected. Content not checked. Use --verify for SHA-256.")
    print("Survey only. Clean unmount, file encryption and file extents remain unverified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb", help="path to adb")
    parser.add_argument("--verify", action="store_true", help="also hash an existing 16 GiB file")
    args = parser.parse_args()

    def read(command):
        # -d targets a single USB device and rejects ambiguous transports.
        result = subprocess.run([args.adb, "-d", "exec-out", command], capture_output=True,
                                timeout=1800 if command.startswith("sha256sum ") else 15)
        require(result.returncode == 0, "USB recovery query failed, check ADB connectivity")
        return result.stdout

    try:
        survey(read, args.verify)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"Survey stopped. {exc}") from None


if __name__ == "__main__":
    main()
