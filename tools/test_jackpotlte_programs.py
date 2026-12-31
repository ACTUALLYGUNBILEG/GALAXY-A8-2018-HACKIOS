"""Synthetic launch jobs and regular file fixtures. No firmware required."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import struct
import tarfile
import tempfile
import unittest

from check_jackpotlte_launch import CRYPTEXES, arm64, check_programs, program_paths
from inspect_jackpotlte_hfsx import read_program
from test_jackpotlte_libraries import command, executable


def program(platform=2):
    version = struct.pack("<6I", 0x32, 24, platform, 16 << 16, 16 << 16, 0)
    return executable(2, version, command(0xe, "/usr/lib/dyld"), command(0xc, "/lib"))


def universal():
    code = program()
    header = struct.pack(">II", 0xcafebabe, 2)
    first = struct.pack(">5I", 0x100000c, 0, 512, len(code), 9)
    second = struct.pack(">5I", 0x100000c, 0x80000002, 1024, len(code), 9)
    return (header + first + second).ljust(512, b"\0") + code.ljust(512, b"\0") + code


class Programs(unittest.TestCase):
    def test_paths(self):
        jobs = {"a": {"Program": "/a", "ProgramArguments": ["b"]},
                "b": {"ProgramArguments": ["/a", "c"]}}
        self.assertEqual(program_paths(jobs), {"/a"})
        for value in ([], None, "path", [""], ["a"], ["/a/../b"], ["/b\0"]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                program_paths({"a": {"ProgramArguments": value}})

    def test_slices(self):
        self.assertEqual(arm64(program()), program())
        self.assertEqual(arm64(universal()), program())
        for pos, value in ((4, 0), (4, 65535), (12, 2), (16, 0), (16, 513),
                           (20, 0), (24, 32), (32, 0), (36, 512), (40, 65536)):
            sample = bytearray(universal())
            struct.pack_into(">I", sample, pos, value)
            with self.subTest(pos=pos, value=value), self.assertRaises(ValueError):
                arm64(sample)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.staging = Path(temp.name)
        self.files = {}
        for prefix, filename in (("", "os-root.tar"), *CRYPTEXES.items()):
            with tarfile.open(self.staging / filename, "w:") as archive:
                path = prefix.rstrip("/") + "/bin/x"
                data = universal() if prefix else program()
                item = tarfile.TarInfo("./bin/x")
                item.size, item.gid, item.mode = len(data), 80, 0o755
                archive.addfile(item, io.BytesIO(data))
                self.files[path] = (0, 80, 0o755, data)
        self.jobs = {name: {"Program": name} for name in (*self.files, "/absent")}

    def check(self, names):
        with redirect_stdout(io.StringIO()):
            return check_programs(self.staging, self.jobs, self.files.get, names)

    def test_three_volumes(self):
        self.assertEqual(self.check({"/lib"}), ({"/absent"}, {}))
        self.assertEqual(self.check(set())[1], {name: ["/lib"] for name in self.files})

    def test_staging_differences(self):
        original = self.files["/bin/x"]
        for item in (None, (0, 0, 0o755, program()), (0, 80, 0o644, program()),
                     (1, 80, 0o755, program()), (0, 80, 0o755, program(1))):
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.files["/bin/x"] = item
                self.check({"/lib"})
        self.files["/bin/x"] = self.files["/absent"] = original
        with self.assertRaises(ValueError):
            self.check({"/lib"})

    def test_cryptex_inode(self):
        def record(mode, number=0):
            body = bytearray(248)
            struct.pack_into(">II2xHI", body, 32, 0, 80, mode, number)
            return body

        link = record(0o120777)
        alias = record(0, 7)
        alias[48:56] = b"hlnkhfs+"
        files = {"/System/Cryptexes/App": link, "/private/preboot/Cryptexes/App/bin/x": alias,
                 "/\0\0\0\0HFS+ Private Data/iNode7": record(0o100755, 2)}

        def read(desc, limit):
            return b"../../private/preboot/Cryptexes/App" if limit == 4096 else program()

        path = "/System/Cryptexes/App/bin/x"
        self.assertEqual(read_program(path, files, read, 4096), self.files["/bin/x"])
        with self.assertRaises(ValueError):
            read_program(path, files, lambda *_: b"wrong alias", 4096)
        struct.pack_into(">I", alias, 44, 8)
        with self.assertRaises(ValueError):
            read_program(path, files, read, 4096)


if __name__ == "__main__":
    unittest.main()
