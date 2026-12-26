"""Synthetic arm64 and dyld image index tests, without a system image."""
import struct
import unittest

from check_jackpotlte_libraries import dependencies, image_table, read_extent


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
