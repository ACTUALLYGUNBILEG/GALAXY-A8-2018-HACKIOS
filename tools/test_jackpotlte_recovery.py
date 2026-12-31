"""Simulate recovery responses. No USB or device access."""
import contextlib
import io
import struct
import unittest

from check_jackpotlte_recovery import DIGEST, IMAGE, PARTITION, SIZE, check_partition, crc32c, survey


def responses(inode_size=512, *, mode=0o40755, inodes=201 * 8176):
    sb = bytearray(1024)
    struct.pack_into("<II", sb, 0, inodes, 6572032)
    struct.pack_into("<III", sb, 24, 2, 2, 32768)
    struct.pack_into("<I", sb, 40, 8176)
    struct.pack_into("<HH", sb, 56, 0xef53, 1)
    struct.pack_into("<H", sb, 88, inode_size)
    struct.pack_into("<II", sb, 96, 0x2c6, 0x46b)
    struct.pack_into("<H", sb, 254, 64)
    sb[373] = 1
    struct.pack_into("<I", sb, 1020, crc32c(sb[:1020]))
    group = bytearray(64)
    struct.pack_into("<I", group, 8, 1061)
    seed = crc32c(sb[104:120])
    struct.pack_into("<H", group, 30, crc32c(bytes(4) + group, seed) & 0xffff)
    inode = bytearray(inode_size)
    struct.pack_into("<H2xI", inode, 0, mode, 4096)
    struct.pack_into("<H", inode, 26, 2)
    struct.pack_into("<I", inode, 32, 0x80000)
    struct.pack_into("<4H4I", inode, 40, 0xf30a, 1, 4, 0, 0, 0, 1, 17413)
    struct.pack_into("<H", inode, 128, 32)
    checksum = struct.pack("<I", crc32c(struct.pack("<II", 2, 0) + inode, seed))
    inode[124:126], inode[130:132] = checksum[:2], checksum[2:]
    data = {
        "getprop ro.twrp.boot": b"1", "getprop ro.twrp.version": b"3.7.1",
        "getprop ro.twrp.fastbootd": b"0", "getprop ro.product.device": b"jackpotlte",
        "getprop ro.boot.em.model": b"SM-A530N", "id -u": b"0",
        "cat /proc/self/mountinfo": b"39 1 259:17 / /data rw - ext4 /dev/block/mmcblk0p25 rw",
        "cat /sys/class/block/mmcblk0p25/dev": b"259:17",
        "cat /sys/class/block/mmcblk0p25/uevent": b"PARTNAME=USERDATA\n",
        "cat /sys/class/block/mmcblk0p25/start": b"8480768",
        "cat /sys/class/block/mmcblk0p25/size": b"52576256",
        f"blockdev --getsize64 {PARTITION}": b"26919043072",
        "stat -c '%i %s' /data": b"2 4096", "stat -f -c '%S %a' /data": b"4096 5974863",
        f"if [ -e {IMAGE} ] || [ -L {IMAGE} ]; then echo present; else echo absent; fi": b"absent",
        f"stat -c '%f %u %h %s %b' {IMAGE}": f"8100 0 1 {SIZE} {SIZE//512}".encode(),
        f"sha256sum {IMAGE}": f"{DIGEST}  {IMAGE}".encode(),
    }
    for offset, buf in ((1024, sb), (4096, group), (1061 * 4096 + inode_size, inode)):
        data[f"dd if={PARTITION} bs={len(buf)} skip={offset//len(buf)} count=1 2>/dev/null"] = buf
    return data


class Recovery(unittest.TestCase):
    def test_survey(self):
        self.assertEqual(crc32c(b"123456789") ^ 0xffffffff, 0xe3069283)
        for size in (256, 512):
            data = responses(size)
            with contextlib.redirect_stdout(io.StringIO()):
                survey(data.__getitem__)
                with self.assertRaisesRegex(ValueError, "absent"):
                    survey(data.__getitem__, True)
                data[next(k for k in data if k.startswith("if "))] = b"present"
                survey(data.__getitem__, True)

    def test_invalid_metadata_with_valid_checksums(self):
        with self.assertRaisesRegex(ValueError, "inode count"):
            survey(responses(inodes=0).__getitem__)
        with self.assertRaisesRegex(ValueError, "root directory inode"):
            survey(responses(mode=0o100644).__getitem__)

    def test_unmounted(self):
        data = responses()
        mountinfo = "cat /proc/self/mountinfo"
        sb = data[f"dd if={PARTITION} bs=1024 skip=1 count=1 2>/dev/null"]
        sb[96] &= ~4
        struct.pack_into("<I", sb, 1020, crc32c(sb[:1020]))
        for info in (data[mountinfo], b"39 1 259:17 /media /sdcard rw - ext4 /dev/block/mmcblk0p25 rw",
                     b"39 1 254:1 / /data rw - ext4 /dev/dm-1 rw", b""):
            data[mountinfo] = info
            with self.subTest(info=info), self.assertRaises(ValueError):
                check_partition(data.__getitem__, unmounted=True)
        data[mountinfo] = b"1 0 0:1 / / rw - rootfs rootfs rw"
        original = bytes(sb)
        result = check_partition(data.__getitem__, unmounted=True)
        self.assertEqual(result, (8480768, 52576256, original, 6572032, 512, False))
        self.assertEqual(sb, original)
        for offset, mask in ((96, 4), (58, 1), (58, 2), (232, 1), (102, 1)):
            sb[:] = original
            sb[offset] ^= mask
            struct.pack_into("<I", sb, 1020, crc32c(sb[:1020]))
            with self.subTest(offset=offset, mask=mask), self.assertRaisesRegex(ValueError, "clean|errors"):
                check_partition(data.__getitem__, unmounted=True)

    def test_bad_metadata(self):
        for command in responses():
            if command.startswith("dd "):
                with self.subTest(command=command):
                    data = responses()
                    data[command][-1] ^= 1
                    with self.assertRaisesRegex(ValueError, "checksum|group descriptor"):
                        survey(data.__getitem__)

    def test_stops(self):
        for cmd, result in (
            ("getprop ro.product.device", b"jackpotlteother"),
            ("getprop ro.boot.em.model", b"SM-A530F"),
            ("getprop ro.twrp.boot", b"0"),
            ("cat /proc/self/mountinfo", b"39 1 254:1 / /data rw - ext4 /dev/dm-1 rw"),
            ("cat /sys/class/block/mmcblk0p25/start", b"34"),
            ("stat -c '%i %s' /data", b"2 8192"),
            ("stat -f -c '%S %a' /data", b"4096 123"),
            (f"stat -c '%f %u %h %s %b' {IMAGE}", f"a1ff 0 1 {SIZE} {SIZE//512}".encode()),
            (f"sha256sum {IMAGE}", b"wrong"),
        ):
            with self.subTest(command=cmd), contextlib.redirect_stdout(io.StringIO()):
                data = responses()
                verify = cmd.endswith(IMAGE)
                if verify:
                    data[next(k for k in data if k.startswith("if "))] = b"present"
                data[cmd] = result
                with self.assertRaises(ValueError):
                    survey(data.__getitem__, verify)


if __name__ == "__main__":
    unittest.main()
