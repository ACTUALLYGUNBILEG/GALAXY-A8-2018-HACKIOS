"""Small synthetic UDIF run lists, without any firmware."""
import hashlib
import io
import struct
import unittest
import zlib

from check_jackpotlte_apfs import COPY, ZERO2, LZFSE, END, verify_partition


class Partition(unittest.TestCase):
    def setUp(self):
        self.data = bytearray(4096)
        struct.pack_into("<4sIQ", self.data, 32, b"NXSB", 4096, 1)
        self.data[-512:] = b"A" * 512
        self.runs = [(COPY, 0, 0, 1, 0, 512), (ZERO2, 0, 1, 6, 0, 0),
                     (LZFSE, 0, 7, 1, 512, 120), (END, 0, 8, 0, 0, 0)]
        payload = self.data[:512] + self.data[-512:]
        self.digest = hashlib.sha256(payload).digest()
        self.crc = zlib.crc32(payload)

    def check(self):
        return verify_partition(io.BytesIO(self.data), self.runs, 632, self.crc, self.digest)

    def test_sparse(self):
        self.assertEqual(self.check(), (hashlib.sha256(self.data).hexdigest(),
                                       zlib.crc32(self.data), 3072))

    def test_corruption(self):
        for offset in (32, 36, 40, 511, 512, 4095):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.data[offset] ^= 1
                self.check()
            self.data[offset] ^= 1
        self.crc ^= 1
        with self.assertRaises(ValueError):
            self.check()
        self.crc ^= 1
        self.digest = bytes(32)
        with self.assertRaises(ValueError):
            self.check()

    def test_ranges(self):
        for index, field, value in ((0, 0, 3), (0, 1, 2), (0, 5, 511),
                                    (1, 2, 2), (1, 3, 0), (1, 4, 1), (1, 5, 1),
                                    (2, 2, 6), (2, 3, 2), (2, 5, 121), (3, 2, 9)):
            original = self.runs[index]
            self.runs[index] = original[:field] + (value,) + original[field + 1:]
            with self.subTest(index=index, field=field), self.assertRaises(ValueError):
                self.check()
            self.runs[index] = original
        self.runs.pop()
        with self.assertRaises(ValueError):
            self.check()


if __name__ == "__main__":
    unittest.main()
