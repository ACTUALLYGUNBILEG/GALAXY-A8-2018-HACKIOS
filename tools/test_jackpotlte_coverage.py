"""Synthetic CodeDirectory coverage tests without OS images or signing tools."""
import hashlib
import struct
import unittest

from check_jackpotlte_coverage import directory, verify_pages


def fixture(data):
    identity = b"fixture"
    info = b"metadata"
    requirements = struct.pack(">III", 0xfade0c01, 12, 0)
    wrapper = struct.pack(">II", 0xfade0b01, 8)
    pages = [data[pos:pos+4096] for pos in range(0, len(data), 4096)]
    hashes = b"".join(hashlib.sha256(b).digest() for b in (requirements, info, *pages))
    offset = 88 + len(identity) + 1
    header = struct.pack(">9I4B", 0xfade0c02, offset + len(hashes), 0x20400, 2,
                         offset + 64, 88, 2, len(pages), len(data), 32, 2, 0, 12)
    cd = header.ljust(88, b"\0") + identity + b"\0" + hashes
    blob = struct.pack(">9I", 0xfade0cc0, 36 + len(cd) + 20, 3, 0, 36, 2,
                       36 + len(cd), 65536, 36 + len(cd) + 12) + cd + requirements + wrapper
    return blob + bytes(16)


class Coverage(unittest.TestCase):
    data = bytes(range(256)) * 18 + b"end"
    blob = fixture(data)

    def parse(self, blob):
        return directory(blob, len(self.data), 12, b"fixture", b"metadata")

    def test_partial_tail(self):
        slots = self.parse(self.blob)
        self.assertEqual(len(slots), 64)
        verify_pages(lambda p, n: self.data[p:p+n], len(self.data), 12, slots, "fixture")
        for offset in (0, 4095, 4096, len(self.data)-1):
            changed = bytearray(self.data)
            changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, "mismatch at page"):
                verify_pages(lambda p, n: changed[p:p+n], len(changed), 12, slots, "fixture")
        with self.assertRaisesRegex(ValueError, "wrong hash count"):
            verify_pages(lambda p, n: self.data[p:p+n], len(self.data), 12, slots[:-32], "fixture")
        with self.assertRaisesRegex(ValueError, "short read"):
            verify_pages(lambda p, n: self.data[p:p+n-1], len(self.data), 12, slots, "fixture")

    def test_directory_bounds(self):
        for off in (0, 7, 11, 19, 23, 27, 35, 36, 43, 51, 55, 59, 63, 67, 71, 72, 73, 75,
                    81, 95, 124, -25, -17, -1):
            changed = bytearray(self.blob)
            changed[off] ^= 1
            with self.subTest(offset=off), self.assertRaises(ValueError):
                self.parse(changed)
        for end in (0, 10, 35, 98, len(self.blob)-17):
            with self.subTest(end=end), self.assertRaises(ValueError):
                self.parse(self.blob[:end])

    def test_special_slot_and_page_size(self):
        for shift, info in ((14, b"metadata"), (12, b"changed"), (12, None)):
            with self.subTest(shift=shift, info=info), self.assertRaises(ValueError):
                directory(self.blob, len(self.data), shift, b"fixture", info)
