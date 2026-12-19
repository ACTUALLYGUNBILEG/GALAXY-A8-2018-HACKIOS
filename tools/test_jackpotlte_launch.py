"""Synthetic filesystem and tar inputs for the read-only launch comparison."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import plistlib
import tarfile
import tempfile
import unittest

from check_jackpotlte_launch import CACHE, PROGRAMS, compare, jobs


JOB = "/System/Library/LaunchDaemons/example.plist"
OTHER = "/System/Library/LaunchDaemons/second.plist"


def cache(*paths):
    return plistlib.dumps({"VersionNumber": 7, "LaunchDaemons": {
        name: {"Label": name} for name in paths
    }}, fmt=plistlib.FMT_BINARY)


class LaunchComparison(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tar = Path(tmp.name) / "os-root.tar"
        self.source = {name: b"fixture" for name in (JOB, OTHER, *PROGRAMS, CACHE + ".sig")}
        self.source[CACHE] = cache(JOB, OTHER)

    def write_tar(self, *, duplicate=False, link=False):
        with tarfile.open(self.tar, "w") as archive:
            for name, data in self.source.items():
                member = tarfile.TarInfo("." + name)
                member.size = len(data)
                if link and name == JOB:
                    member.type = tarfile.SYMTYPE
                    member.linkname = OTHER
                    member.size = 0
                archive.addfile(member, io.BytesIO(data))
                if duplicate and name == JOB:
                    archive.addfile(member, io.BytesIO(data))

    def test_matches(self):
        self.write_tar()
        with redirect_stdout(io.StringIO()) as report:
            compare(self.tar, self.source.__getitem__)
        self.assertIn("7 of 7", report.getvalue())

    def test_omitted_job_still_compared(self):
        self.write_tar()
        image = {**self.source, CACHE: cache(JOB), OTHER: b"changed"}
        with redirect_stdout(io.StringIO()) as report, self.assertRaises(ValueError) as exc:
            compare(self.tar, image.__getitem__)
        self.assertIn("missing 1", report.getvalue())
        self.assertIn(OTHER, str(exc.exception))
        self.assertIn(CACHE, str(exc.exception))

    def test_exact_bytes_required(self):
        self.write_tar()
        for path in (CACHE, CACHE + ".sig", *PROGRAMS):
            with self.subTest(path=path), redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
                image = dict(self.source)
                image[path] = (plistlib.dumps(plistlib.loads(self.source[path]))
                               if path == CACHE else b"different")
                compare(self.tar, image.__getitem__)

    def test_rejects_ambiguous_or_missing_members(self):
        for mode in ("link", "duplicate", "missing"):
            with self.subTest(mode=mode), redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
                if mode == "missing":
                    del self.source[JOB]
                self.write_tar(link=mode == "link", duplicate=mode == "duplicate")
                compare(self.tar, self.source.__getitem__)

    def test_rejects_invalid_cache_paths(self):
        for name in ("test.plist", "/../test.plist", "//test.plist", "/test", CACHE):
            with self.subTest(path=name), self.assertRaises(ValueError):
                jobs(cache(name))


if __name__ == "__main__":
    unittest.main()
