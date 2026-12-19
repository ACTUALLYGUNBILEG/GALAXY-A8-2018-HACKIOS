"""Small synthetic 20H392-style tables. No device or Apple files required."""
import struct
import unittest

from inspect_jackpotlte_hfsx import check_cache_layout


def member(offset=0, extent=0x4000, *, initial=5):
    header = bytearray(4096)
    start = 0x180000000 + offset
    span, slide = (0, 0) if offset else (0x10000, 0xffff0000)
    struct.pack_into("<IIQQQ", header, 216, 2, 0, start, span, slide)
    if not offset:
        struct.pack_into("<QQ", header, 496, 0xc000, 0x4000)
    struct.pack_into("<II", header, 16, 512, 1)
    struct.pack_into("<II", header, 312, 568, 1)
    struct.pack_into("<QQQII", header, 512, start, extent, 0, 5, initial)
    struct.pack_into("<QQQQQQII", header, 568, start, extent, 0, 0, 0, 0, 5, initial)
    return offset, header, extent


class CacheLayout(unittest.TestCase):
    def test_gap_and_dynamic_config(self):
        self.assertEqual(check_cache_layout([member(), member(0x8000)]),
                         (2, 0x10000, 0xffff0000))

    def test_bad_headers(self):
        for pos, value in ((216, 1), (224, 0), (240, 0xffff1000), (496, 0),
                           (504, 0), (16, 128), (20, 0), (312, 4080), (316, 2),
                           (520, 4096), (592, 16384), (600, 1)):
            main = member()
            struct.pack_into("<I", main[1], pos, value)
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                check_cache_layout([main, member(0x8000)])

    def test_bad_ranges(self):
        sub = member(0x8000)
        for main, other in ((member(extent=0x9000), sub), (member(initial=7), sub),
                            (member(extent=0x4001), sub), (member(), member(0x9000)),
                            (member(), member(0x7000)), (member(), (0x4000, *sub[1:])),
                            (member(), (sub[0], sub[1], 4096)),
                            (member(), (sub[0], sub[1][:511], sub[2]))):
            with self.assertRaises(ValueError):
                check_cache_layout([main, other])

    def test_entry_limits_include_anonymous_mapping(self):
        with self.assertRaisesRegex(ValueError, "file count"):
            check_cache_layout([member()] * 256)
        with self.assertRaisesRegex(ValueError, "file count"):
            check_cache_layout([])


if __name__ == "__main__":
    unittest.main()
