"""Bounds and case-sensitivity tests for linked launch path checks."""
import plistlib
import struct
import unittest

from check_jackpotlte_launch_reads import (CACHE, DISPLAY_JOBS, LIMIT, MissingComponent,
                                           check_display_metadata, paths)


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


class DisplayPrerequisites(unittest.TestCase):
    def setUp(self):
        spring, back, running = DISPLAY_JOBS
        self.files = {
            "/System/Library/CoreServices/SystemVersion.plist":
                plistlib.dumps({"ProductVersion": "16.7.16", "ProductBuildVersion": "20H392"}),
            DISPLAY_JOBS[spring].rsplit("/", 1)[0] + "/Info.plist": plistlib.dumps({
                "CFBundleIdentifier": "com.apple.springboard", "CFBundleExecutable": "SpringBoard",
                "NSPrincipalClass": "SpringBoard", "CFBundleSupportedPlatforms": ["iPhoneOS"],
                "MinimumOSVersion": "16.7", "UIRequiredDeviceCapabilities": ["arm64"],
                "UIApplicationShowsViewsWhileLocked": True}),
            "/private/etc/passwd": b"mobile:*:501:501:Test:/var/mobile:/bin/sh\n",
            "/private/etc/group": b"mobile:*:501:mobile\n",
        }
        ports = {spring: ["PurpleSystemAppPort", "com.apple.springboard.services"],
                 back: ["PurpleSystemEventPort", "com.apple.CARenderServer", "com.apple.iohideventsystem"],
                 running: ["com.apple.runningboard"]}
        self.jobs = {}
        for label, names in ports.items():
            self.jobs[f"/System/Library/LaunchDaemons/{label}.plist"] = dict(
                Label=label, RunAtLoad=True, KeepAlive=True, MachServices=dict.fromkeys(names, True),
                UserName=None if label == running else "mobile")
        self.app, self.back, _ = self.jobs.values()
        self.app.update(EmbeddedHomeScreen=True, CFBundleIdentifier="com.apple.springboard")
        self.app["MachServices"].update({f"test.{n}": {} for n in range(48)})

    def check(self):
        return check_display_metadata(self.files.__getitem__, self.jobs)

    def test_owners(self):
        self.assertEqual(self.check()["com.apple.CARenderServer"], "com.apple.backboardd")
        self.back["MachServices"]["PurpleSystemAppPort"] = True
        with self.assertRaisesRegex(ValueError, "duplicate service"):
            self.check()

    def test_bundle(self):
        self.app["CFBundleIdentifier"] = "test"
        with self.assertRaisesRegex(ValueError, "bundle and launch"):
            self.check()

    def test_render_server(self):
        del self.back["MachServices"]["com.apple.CARenderServer"]
        with self.assertRaisesRegex(ValueError, "missing service"):
            self.check()

    def test_account(self):
        self.files["/private/etc/group"] = b"mobile:*:999:mobile\n"
        with self.assertRaisesRegex(ValueError, "mobile identity"):
            self.check()
        self.files["/private/etc/passwd"] *= 2
        with self.assertRaisesRegex(ValueError, "duplicate mobile"):
            self.check()


class TestLaunchReads(unittest.TestCase):
    def test_chunk_boundary_and_parent(self):
        c = FakeCatalog()
        read = paths(c)[0]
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
                paths(c)[0](path)
        self.assertEqual(c.lookups, [])

    def test_invalid_forks(self):
        for field, value in (("length", 0), ("length", LIMIT+1), ("mode", 0o120777),
                             ("alias", True), ("short", True)):
            c = FakeCatalog()
            setattr(c, field, value)
            with self.subTest(field=field), self.assertRaises(ValueError):
                paths(c)[0]("/file")
        with self.assertRaisesRegex(ValueError, "original launch cache"):
            paths(FakeCatalog())[0](CACHE)


    def test_program_missing_and_io(self):
        c = FakeCatalog()
        c.length = 12
        self.assertEqual(paths(c)[1]("/bin/job"), (0, 0, 0o644, b"x" * 12))
        for exc in (MissingComponent, ValueError):
            def missing(*args):
                raise exc("lookup failed")
            c.lookup = missing
            if exc is MissingComponent:
                self.assertIsNone(paths(c)[1]("/bin/job"))
                with self.assertRaises(MissingComponent):
                    paths(c)[0]("/bin/job")
            else:
                with self.assertRaises(ValueError):
                    paths(c)[1]("/bin/job")

    def test_program_links(self):
        c = FakeCatalog()
        c.alias = True
        with self.assertRaisesRegex(ValueError, "invalid link ID"):
            paths(c)[1]("/bin/job")
        c.alias = False
        with self.assertRaisesRegex(ValueError, "Cryptex alias"):
            paths(c)[1]("/System/Cryptexes/OS/bin/job")
        c.mode, c.length = 0o120777, 8
        with self.assertRaisesRegex(ValueError, "Cryptex alias"):
            paths(c)[1]("/System/Cryptexes/App/bin/job")
        with self.assertRaisesRegex(ValueError, "regular program"):
            paths(c)[1]("/bin/job")


if __name__ == "__main__":
    unittest.main()
