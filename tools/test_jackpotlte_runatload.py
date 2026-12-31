"""No firmware is needed for the program extent boundary tests."""
import struct
import unittest

from check_jackpotlte_runatload import extent


def fork(length=16385, allocated=5, start=400, blocks=5):
    return struct.pack(">QIIII56x", length, 0, allocated, start, blocks)


class ProgramExtents(unittest.TestCase):
    def test_partial_page(self):
        self.assertEqual(extent(fork()), (400*4096, 16385))
        self.assertEqual(extent(fork(4096, 1, (1 << 22)-1, 1)), ((1 << 34)-4096, 4096))

    def test_bad_bounds(self):
        for item in (fork(0), fork(16384), fork(start=0), fork(blocks=4), fork(allocated=4),
                     fork(start=(1 << 22)-4), fork()[:-1], fork()[:-1] + b"\x01",
                     fork(64*1024*1024+1, 16385, 400, 16385)):
            with self.subTest(item=item), self.assertRaises(ValueError):
                extent(item)
