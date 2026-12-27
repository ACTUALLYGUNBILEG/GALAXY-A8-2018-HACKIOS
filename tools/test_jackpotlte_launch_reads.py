"""Bounds and case-sensitivity tests for linked launch path checks."""
import struct
import unittest

from check_jackpotlte_launch_reads import CACHE, LIMIT, files


class FakeCatalog:
    def __init__(self):
        self.mode, self.length = 0o100644, 0x60007
        self.alias, self.short = False, False
        self.lookups, self.reads = [], []

    def lookup(self, parent, component, kind):
        self.lookups.append((parent, component, kind))
        data = bytearray(88 if kind == 1 else 248)
        if kind == 1:
            struct.pack_into(">I", data, 8, parent + 1)
        else:
            struct.pack_into(">H", data, 42, self.mode)
            struct.pack_into(">Q", data, 88, self.length)
            if self.alias:
                data[48:56] = b"hlnkhfs+"
        return bytes(data)

    def read(self, fork, offset, size):
        self.reads.append((offset, size))
        return b"x" * (size - int(self.short))


class TestLaunchReads(unittest.TestCase):
    def test_chunk_boundary_and_parent(self):
        c = FakeCatalog()
        read = files(c)
        self.assertEqual(read("/System/Library/ABC"), b"x" * c.length)
        self.assertEqual(c.reads, [(0, 0x60000), (0x60000, 7)])
        read("/System/Library/abc")
        self.assertEqual(c.lookups, [(2, b"System", 1), (3, b"Library", 1),
                                     (4, b"ABC", 2), (4, b"abc", 2)])

    def test_bad_paths(self):
        c = FakeCatalog()
        for path in ("relative", "/../file", "/a//b", "/one/.", "/a\0b", "/é", "/" + "x"*256,
                     "/x"*33, "/abcd"*205):
            with self.subTest(path=path), self.assertRaises(ValueError):
                files(c)(path)
        self.assertEqual(c.lookups, [])

    def test_invalid_forks(self):
        for field, value in (("length", 0), ("length", LIMIT+1), ("mode", 0o120777),
                             ("alias", True), ("short", True)):
            c = FakeCatalog()
            setattr(c, field, value)
            with self.subTest(field=field), self.assertRaises(ValueError):
                files(c)("/file")
        with self.assertRaisesRegex(ValueError, "original launch cache"):
            files(FakeCatalog())(CACHE)


if __name__ == "__main__":
    unittest.main()
