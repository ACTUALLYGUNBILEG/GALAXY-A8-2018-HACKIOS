"""Synthetic arm64 and dyld image index tests, without a system image."""
import struct
import unittest

from check_jackpotlte_libraries import dependencies, image_table, read_extent, segment_windows, slide_page_v2


def command(kind, name):
    size = 12 if kind == 0xe else 24
    value = (name.encode() + b"\0").ljust(32, b"\0")
    length = (size + len(value) + 7) & ~7
    return (struct.pack("<III", kind, length, size).ljust(size, b"\0") + value).ljust(length, b"\0")


def executable(kind, *commands):
    body = b"".join(commands)
    return struct.pack("<8I", 0xfeedfacf, 0x100000c, 0, kind, len(commands), len(body), 0, 0) + body


class Libraries(unittest.TestCase):
    def test_executable(self):
        code = executable(2, command(0xe, "/usr/lib/dyld"), command(0xc, "/a"),
                          command(0x8000001f, "/b"), command(0x80000018, "/c"),
                          command(0x80000023, "/d"), command(0x8000001c, "@executable_path"))
        self.assertEqual(dependencies(code, 2, "test"), ({"/a", "/b", "/d"}, {"/c"}))
        for pos, value in ((4, 0), (16, 3), (20, 32), (36, 0), (36, 31), (40, 1), (40, 48)):
            bad = bytearray(code)
            struct.pack_into("<I", bad, pos, value)
            with self.subTest(pos=pos, value=value), self.assertRaises(ValueError):
                dependencies(bad, 2, "test")

    def test_install_name_and_loader(self):
        code = executable(6, command(0xd, "/a"), command(0xc, "/b"))
        self.assertEqual(dependencies(code, 6, "/a"), ({"/b"}, set()))
        with self.assertRaises(ValueError):
            dependencies(code, 6, "/mismatch")
        with self.assertRaises(ValueError):
            dependencies(executable(2, command(0xe, "/other")), 2, "test")

    def test_empty_dirty_section(self):
        path = "/usr/lib/usd/libusd_ms.dylib"
        name = b"__DATA_DIRTY"
        cmd = struct.pack("<II16s4Q4I", 25, 152, name, 0x1234, 0, 512, 0, 3, 3, 1, 0)
        section = struct.pack("<16s16sQQI28x", b"__tf_func", name, 0x1234, 0, 512)
        code = executable(6, command(0xd, path), cmd + section)
        segments = []
        dependencies(code, 6, path, segments=segments)
        self.assertFalse(segments)
        for offset in (0, 16, 32, 40, 48):
            bad = bytearray(code)
            bad[len(code) - 80 + offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                dependencies(bad, 6, path, segments=[])

    def test_index(self):
        main = bytearray(600)
        struct.pack_into("<II", main, 448, 512, 2)
        struct.pack_into("<QQQII", main, 512, 0x1000, 0, 0, 576, 0)
        struct.pack_into("<QQQII", main, 544, 0x2000, 0, 0, 580, 0)
        main[576:584] = b"/aa\0/bb\0"
        self.assertEqual(image_table(main), {"/aa": 0x1000, "/bb": 0x2000})
        for index, value in ((448, 500), (452, 20), (544, 0x1000), (568, 576), (568, 605)):
            bad = main.copy()
            struct.pack_into("<I", bad, index, value)
            with self.subTest(index=index), self.assertRaises(ValueError):
                image_table(bad)
        with self.assertRaises(ValueError):
            image_table(main[:583])

    def test_slide_v2(self):
        block = bytearray(4096)
        struct.pack_into("<QQ", block, 16, (2 << 40) | 0x180001000, 0x180002000)
        before = bytes(block)
        self.assertEqual(slide_page_v2(before, 0x4000, 0x4000), before)
        result = slide_page_v2(before, 4, 0x4000)
        self.assertEqual(struct.unpack_from("<QQ", result, 16), (0x180005000, 0x180006000))
        self.assertEqual(slide_page_v2(before, 1023, 0x4000)[-4:], struct.pack("<I", 0x4000))
        for step in (1, 1020):
            struct.pack_into("<Q", block, 16, step << 40)
            with self.assertRaises(ValueError):
                slide_page_v2(block, 4, 0x4000)

    def test_segment_windows(self):
        # Identical file offsets can refer to different subcaches.
        mappings = [(0x10000, 0x18000, 0, 1, 5), (0x20000, 0x24000, 0, 42, 1)]
        text = (b"__TEXT", 0x10000, 0, 0x5000, 5)
        link = (b"__LINKEDIT", 0x20000, 0, 0x4000, 1)
        self.assertEqual(segment_windows([text, link], mappings, 0x10000),
                         {(1, 0), (1, 0x4000), (42, 0)})
        for bad in ([text], [text, text, link], [text, (*link[:2], 1, *link[3:])],
                    [text, (*link[:3], 0x4001, 1)], [text, (*link[:4], 5)]):
            with self.assertRaises(ValueError):
                segment_windows(bad, mappings, 0x10000)

    def test_segment_section_bounds(self):
        for size, count in ((64, 0), (72, 1)):
            seg = struct.pack("<II16s4Q4I", 25, size, b"__TEXT", 0x10000, 8, 0, 8, 5, 5, count, 0)
            with self.assertRaisesRegex(ValueError, "cached segment"):
                dependencies(executable(6, command(0xd, "/a"), seg[:size]), 6, "/a", segments=[])

    def test_split_extent(self):
        data = b"....abcd....efgh"
        def read(pos, length):
            return data[pos:pos + length]
        runs = [(1, 1), (3, 1)]
        self.assertEqual(read_extent(read, runs, 4, 2, 5), b"cdefg")
        self.assertEqual(read_extent(read, runs, 4, 4, 4), b"efgh")
        with self.assertRaises(ValueError):
            read_extent(read, runs, 4, 3, 6)


if __name__ == "__main__":
    unittest.main()
