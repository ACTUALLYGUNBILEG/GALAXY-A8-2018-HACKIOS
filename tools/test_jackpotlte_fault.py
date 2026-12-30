"""Synthetic v64 fault records and private startup layouts. No Apple files needed."""
import argparse
import hashlib
import stat
import struct
import unittest
from unittest.mock import patch

import check_jackpotlte_startup_files as fs
import decode_jackpotlte_fault as fault
import jackpotlte_pair as pair


class FaultTests(unittest.TestCase):
    def test_screen(self):
        self.assertEqual(fault.screen_value("0000000FFFFFC100"), 0xfffffc100)
        self.assertEqual(fault.screen_value("0x0000"), 0)
        for raw in ("", " 12", "0x", "-1", "000_0", "g", "1" * 17):
            with self.subTest(raw=raw), self.assertRaises(argparse.ArgumentTypeError):
                fault.screen_value(raw)

    def test_return_offsets(self):
        self.assertEqual(fault.call_sites([0x62cf8, 0x5bdc4]), [0x62cf4, 0x5bdc0])
        for values in ([0], [0x80000], [0x212], [0x100] * 10):
            with self.assertRaises(ValueError):
                fault.call_sites(values)

    def test_symbols(self):
        text = struct.pack("<II16s4Q4I", 25, 72, b"__TEXT", 0x1000, 0x4000, 0, 128, 5, 5, 0, 0)
        table = struct.pack("<6I", 2, 24, 128, 2, 160, 6)
        data = (struct.pack("<16xII8x", 2, 96) + text + table +
                struct.pack("<IBBHQ", 1, 15, 1, 0, 0x1234) +
                struct.pack("<IBBHQ", 1, 1, 0, 0, 0x1238) + b"\0_foo\0")
        symbols = fault.text_symbols(data)
        self.assertEqual(symbols, {0x234: "_foo"})
        self.assertEqual(fault.nearest(symbols, 0x230), "")
        self.assertIn("_foo+0x8", fault.nearest(symbols, 0x23c))
        with self.assertRaises(ValueError):
            fault.text_symbols(data[:-1])

    def test_types(self):
        self.assertEqual(fault.syndrome(0x82000007), "instruction fetch, translation level 3")
        self.assertEqual(fault.syndrome(0x9200004f), "write, permission level 3")
        self.assertEqual(fault.syndrome(0x92000005), "read, translation level 1")
        self.assertIn("FAR invalid", fault.syndrome(0x92000410))
        self.assertIn("no EL0", fault.syndrome(0))
        with self.assertRaises(ValueError):
            fault.syndrome(1 << 32)

    def test_addresses(self):
        def macho(base):
            segment = struct.pack("<II16s4Q4I", 25, 72, b"__TEXT", base, 0x4000, 0, 0x300, 5, 5, 0, 0)
            thread = struct.pack("<4I32QQ8x", 5, 288, 6, 68, *([0] * 32), base + 0x200)
            return struct.pack("<16xII8x", 2, len(segment + thread)) + segment + thread

        disk = macho(0x100000000).ljust(pair.DYLD_OFFSET, b"\0") + macho(0).ljust(pair.SIZE-pair.DYLD_OFFSET, b"\0")
        header, start = 0x100004000, 0x110008200
        _, segments = fault.layout(disk, start, header)
        self.assertEqual(fault.locate(segments, start)[2], 0x200)
        self.assertEqual(fault.locate(segments, header)[1].image, "launchd")
        self.assertIn("zero fill", fault.locate(segments, start + 0x100)[0])
        self.assertIn("outside", fault.locate(segments, start + 0x3e00)[0])
        self.assertIn("commpage", fault.locate(segments, 0xfffffc100)[0])
        for a, b in ((start+1, header), (start, header+1), (header+0x200, header), (0x10000000200, header)):
            with self.assertRaises(ValueError):
                fault.layout(disk, a, b)


class StartupTests(unittest.TestCase):
    def setUp(self):
        folder = fs.Node(stat.S_IFDIR | 0o755, 0, 0, b"")
        self.nodes = {name: folder for name in ("/sbin", "/usr", "/usr/lib")}
        self.nodes["/var"] = fs.Node(stat.S_IFLNK | 0o777, 0, 0, b"private/var")
        self.nodes["/usr/test"] = fs.Node(stat.S_IFREG | 0o644, 501, 501, b"contents")
        files = []
        for i, (name, size, _) in enumerate(pair.FILES):
            data = bytes([1+i]) * size
            files.append((name, size, hashlib.sha256(data).hexdigest()))
            self.nodes[fs.PAIR[i]] = fs.Node(stat.S_IFREG | 0o755, 0, 0, data)
        fixture = patch.object(pair, "FILES", tuple(files))
        fixture.start()
        self.addCleanup(fixture.stop)
        self.disk = fs.build(self.nodes)

    def test_layout(self):
        self.assertEqual(fs.parse(self.disk), self.nodes)
        self.assertEqual(fs.build(dict(reversed(list(self.nodes.items())))), self.disk)
        with self.assertRaises(ValueError):
            pair.check_pair(self.disk)

    def test_compact_layout(self):
        regular = self.nodes["/usr/test"]
        program = fs.Node(stat.S_IFREG | 0o755, 0, 0, b"program")
        nodes = {**self.nodes, "/usr/tool": program, "/usr/zzz": regular}
        disk = fs.build(nodes, compact=True)
        self.assertEqual(fs.parse(disk), nodes)
        self.assertEqual(disk[:pair.SIZE], self.disk[:pair.SIZE])
        self.assertLess(len(disk), len(fs.build(nodes)))
        self.assertEqual(disk.index(program.data) % pair.PAGE, 0)
        for offset in (pair.SIZE + 7, pair.SIZE + 20, disk.index(program.data) - 1,
                       disk.index(regular.data) + len(regular.data), -1):
            damaged = bytearray(disk)
            damaged[offset] ^= 1
            with self.assertRaises(ValueError):
                fs.parse(damaged)

    def test_cache_alias(self):
        extra = {"/System": self.nodes["/usr"], "/System/Library": self.nodes["/usr"],
                 fs.CACHE_LINK: fs.CACHE_ALIAS}
        self.assertEqual(fs.parse(fs.build({**self.nodes, **extra}))[fs.CACHE_LINK], fs.CACHE_ALIAS)
        for link in (b"/dev/a8hx/System", b"/dev/a8hx/System/Library/Caches/", b"private/var"):
            extra[fs.CACHE_LINK] = fs.Node(stat.S_IFLNK | 0o755, 0, 0, link)
            with self.assertRaises(ValueError):
                fs.build({**self.nodes, **extra})

    def test_paths(self):
        for name in ("/bad/", "/bad\\name", "//usr", "/../usr", "/.", "/sbin/launchd/file", "/unknown/item",
                     "/var/data", "/" + "x" * 80, "/etc", "/usr/\x00", "/usr/\n"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                fs.build({**self.nodes, name: self.nodes["/usr/test"]})

    def test_alias_and_file_types(self):
        for path, mode, data in (("/var", stat.S_IFLNK, b"private/etc"),
                                 ("/foo", stat.S_IFLNK, b"private/var"),
                                 ("/usr", stat.S_IFDIR, b"x"), ("/misc", stat.S_IFCHR, b"z"),
                                 ("/sbin/launchd", stat.S_IFREG, self.nodes["/sbin/launchd"].data)):
            with self.subTest(path=path), self.assertRaises(ValueError):
                fs.build({**self.nodes, path: fs.Node(mode, 0, 0, data)})

    def test_noncanonical(self):
        table = pair.SIZE + fs.HEADER.size
        row = table + sorted(self.nodes).index("/usr/test") * fs.ENTRY.size
        for offset in (0, pair.DYLD_OFFSET - 1, pair.SIZE, pair.SIZE + 12, pair.SIZE + 24,
                       table, table + 16, row + 8, row + 15, row + 79, row + 95, -1):
            disk = bytearray(self.disk)
            disk[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                fs.parse(disk)
        for disk in (self.disk[:-1], self.disk + b"\0"):
            with self.assertRaises(ValueError):
                fs.parse(disk)


if __name__ == "__main__":
    unittest.main()
