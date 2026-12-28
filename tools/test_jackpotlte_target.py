"""Platform and boot ordering regressions with synthetic headers and source."""
import io
from pathlib import Path
import struct
import tempfile
import unittest

from check_jackpotlte_target import (build_version, check, check_control, check_devfs_order,
                                     check_lookup, check_secondary, check_source, display_driver, DISPLAY_LABELS,
                                     display_client, MATCH_LABELS, DISPLAY_ENTITLEMENT, full_frame, FRAME_LABELS)


FLAGS = ("clang -c -DXNU_TARGET_OS_IOS -DXNU_PLATFORM_iPhoneOS "
         "-DMOCKFS -DCONFIG_EMBEDDED -DCONFIG_JETSAM -DCONFIG_PROTECT -DCONFIG_UBSAN_MINIMAL "
         "-miphoneos-version-min=16.0 -DARM64_BOARD_CONFIG_A5XELTE "
         "/xnu/bsd/kern/kern_exec.c\n")


def kernel(platform=2, minimum=16 << 16, *, count=1, marker=True, kind=2):
    version = struct.pack("<6I", 0x32, 24, platform, minimum, 0x120500, 0)
    header = struct.pack("<8I", 0xfeedfacf, 0x100000c, 0, kind,
                         count, count * len(version), 0, 0)
    labels = b"v45 iPhoneOS exec target\0v45 iPhoneOS md0 control\0v45 MockFS lookup PASS\0"
    return header + version * count + (labels if marker else b"")


GUARD = "devfs_error = devfs_kernel_mount(mounthere);\nif (devfs_error == 0) {\n"
PROBE = "jackpotlte_vnode_probe(rootvnode);"


class Target(unittest.TestCase):
    def test_display_pair(self):
        self.assertFalse(display_driver(kernel()))
        names = [*DISPLAY_LABELS.values(), b"samsung,jackpotlte-display", b"A8Display",
                 b"_a8_scanout_present", b"_a8_scanout_last_row", b"_a8_display_status",
                 b"v56 Mach task_info PID 1 PASS"]
        complete = kernel() + b"".join(x + b"\0" for x in names)
        self.assertTrue(display_driver(complete))
        for name in names:
            with self.subTest(marker=name), self.assertRaises(ValueError):
                display_driver(complete.replace(name, b""))

    def test_display_client(self):
        base = kernel() + b"\0".join((*DISPLAY_LABELS.values(), b"samsung,jackpotlte-display",
                                     b"A8Display", b"_a8_scanout_present", b"_a8_scanout_last_row",
                                     b"_a8_display_status", b"v56 Mach task_info PID 1 PASS", b""))
        markers = [*MATCH_LABELS.values(), b"_a8_display_match", b"IOMobileFramebufferUserClient",
                   DISPLAY_ENTITLEMENT]
        client = b"\0".join(markers)
        self.assertFalse(display_client(base))
        self.assertTrue(display_client(base + client))
        with self.assertRaises(ValueError):
            display_client(client)
        for name in markers:
            with self.subTest(marker=name), self.assertRaises(ValueError):
                display_client(base + client.replace(name, b""))

        probe = [*FRAME_LABELS.values(), b"_a8_surface_check", b"_a8_scanout_frame"]
        frame = b"\0".join(probe)
        self.assertFalse(full_frame(base + client))
        self.assertTrue(full_frame(base + client + frame))
        with self.assertRaises(ValueError):
            full_frame(base + frame)
        for name in probe:
            with self.subTest(marker=name), self.assertRaises(ValueError):
                full_frame(base + client + frame.replace(name, b""))

    def test_secondary_pair(self):
        k = (b"v51 a8hx ready for PID 1\0v51 dyld read and mmap PASS\0"
             b"v46 checking 20H392 via ext4\0")
        d = (b"/dev/a8hx/sbin/launchd\0/dev/a8hx/usr/lib/dyld\0" +
             b"".join(b"A8HX %02d\n" % i for i in range(1, 5)) +
             b"".join(b"A8HX E%d\n" % i for i in range(1, 9)))
        self.assertTrue(check_secondary(k, d))
        self.assertFalse(check_secondary(b"v50", b"old diagnostic"))
        for kernel_data, diag in ((b"v50", d), (k, b"old diagnostic"), (k, d[:-1]),
                                  (k, d + d), (k[1:], d), (k, d.replace(b"dyld", b"Dyld"))):
            with self.subTest(kernel_data=kernel_data, diag=diag), self.assertRaises(ValueError):
                check_secondary(kernel_data, diag)


    def test_cache_pair(self):
        k = (b"v52 a8hx ready for PID 1\0v52 dyld read and mmap PASS\0"
             b"v52 43 files 51 ranges PASS\0v46 checking 20H392 via ext4\0")
        d = (b"/dev/a8hx/sbin/launchd\0/dev/a8hx/usr/lib/dyld\0" +
             b"".join(b"A8HX %02d\n" % i for i in range(1, 5)) +
             b"".join(b"A8HX E%d\n" % i for i in range(1, 9)))
        extra = (b"/dev/a8hx/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64\0" +
                 b"".join(b"A8HX %02d\n" % i for i in range(5, 9)) + b"A8C 000\n")
        self.assertTrue(check_secondary(k, d + extra))
        k53 = (k.replace(b"v52", b"v53") + b"v53 main cache unmapped and closed\0"
               b"v53 36 library headers 38 pages PASS\0v53 cache munmap EINVAL\0"
               b"v53 library count or CRC failed\0")
        d53 = d + extra + b"A8HX 09\nA8HX 10\nA8HX 11\n"
        self.assertTrue(check_secondary(k53, d53))
        from check_jackpotlte_target import PRIVATE_LABELS
        k54 = k53.replace(b"v53", b"v54") + b"".join(s + b"\0" for s in PRIVATE_LABELS.values())
        d54 = d53 + b"".join(b"A8V %03d\n" % i for i in range(361, 378))
        self.assertTrue(check_secondary(k54, d54))
        from check_jackpotlte_target import SERVICE_LABELS
        k55 = k54.replace(b"v54", b"v55") + b"".join(s + b"\0" for s in SERVICE_LABELS.values())
        d55 = d54 + b"".join(b"A8D %03d\n" % i for i in SERVICE_LABELS if i not in (379, 380))
        self.assertTrue(check_secondary(k55, d55))
        from check_jackpotlte_target import IPC_LABELS, SPRING_PATH
        k56 = k54.replace(b"v54", b"v56") + b"".join(s + b"\0" for s in IPC_LABELS.values())
        d56 = d55 + SPRING_PATH + b"".join(b"A8D %03d\n" % i for i in range(455, 471))
        self.assertTrue(check_secondary(k56, d56))
        for bad_k, bad_d in ((k55, d56), (k56, d55), (k56[:-1], d56), (k56, d56[:-1]),
                             (k56, d56.replace(SPRING_PATH, b"")), (k56, d56 + b"A8D 462\n")):
            with self.subTest(kernel=bad_k, diag=bad_d), self.assertRaises(ValueError):
                check_secondary(bad_k, bad_d)
        for kernel_data, diag in ((k54, d55), (k55, d54), (k55[:-1], d55),
                                  (k55, d55 + b"A8D 378\n"), (k55, d55[:-1]),
                                  (k55.replace(b"Sandbox", b"unknown"), d55)):
            with self.assertRaises(ValueError):
                check_secondary(kernel_data, diag)
        for kernel_data, diag in ((k53, d54), (k54, d53), (k54 + k53, d54),
                                  (k54[:-1], d54), (k54, d54[:-1]), (k54, d54 + b"A8V 369\n"),
                                  (k54.replace(b"119 windows", b"118 windows"), d54)):
            with self.assertRaises(ValueError):
                check_secondary(kernel_data, diag)
        for kernel_data, diag in ((k53, d + extra), (k, d53), (k53 + k, d53), (k53, d53[:-1]),
                                  (k53[:-1], d53), (k53, d53 + b"A8HX 10\n"),
                                  (k53.replace(b"38 pages", b"37 pages"), d53)):
            with self.assertRaises(ValueError):
                check_secondary(kernel_data, diag)
        old = k.replace(b"v52", b"v51")
        for kernel_data, diag in ((k, d), (k, d + extra[:-1]), (k, d + extra * 2), (old, d + extra),
                                  (k.replace(b"43 files", b"42 files"), d + extra)):
            with self.assertRaises(ValueError):
                check_secondary(kernel_data, diag)

    def test_devfs_order(self):
        valid = GUARD + PROBE + "\n}"
        check_devfs_order(valid, "devfs_make_node(...)")
        with self.assertRaises(ValueError):
            check_devfs_order(valid, 'devfs_make_link(block_node, "a8hx/boot");')
        for bad in (PROBE + GUARD + "}", GUARD + "}" + PROBE, valid + PROBE,
                    valid.replace("== 0", "!= 0"), GUARD + "}"):
            with self.subTest(startup=bad), self.assertRaises(ValueError):
                check_devfs_order(bad, "")

    def test_mockfs_requires_two_existence_checks(self):
        access = bytes.fromhex("010080d2 300480d2 011000d4")
        old_open = bytes.fromhex("010080d2 020080d2 b00080d2 011000d4")
        check_lookup(access + b"test" + access)
        for probes in (old_open * 2, old_open + access, access * 3):
            with self.subTest(probes=probes), self.assertRaises(ValueError):
                check_lookup(probes)

    def test_matching_build(self):
        check(kernel(), io.StringIO(FLAGS))
        dyld = kernel(minimum=0x100700, kind=7, marker=False)
        self.assertEqual(build_version(dyld, 7), (2, 0x100700, 0x120500))
        with self.assertRaises(ValueError):
            build_version(dyld)

    def test_wrong_build(self):
        for data in (kernel(1, 0xf0500), kernel(7), kernel(minimum=0x110000),
                     kernel(count=0), kernel(count=2), kernel(marker=False), kernel()[:-1]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                check(data, [FLAGS])

    def test_malformed(self):
        for end in (0, 31, 32, 40, 55):
            with self.subTest(end=end), self.assertRaises(ValueError):
                build_version(kernel()[:end])
        for offset, value in ((4, 7), (8, 2), (20, 32), (32, 0x25),
                              (36, 0), (36, 23), (36, 32), (52, 1)):
            data = bytearray(kernel())
            struct.pack_into("<I", data, offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                build_version(data)

    def test_wrong_log(self):
        for lines in ([], [FLAGS.replace("kern_exec.c", "other.c")],
                      [FLAGS.replace("TARGET_OS_IOS", "TARGET_OS_OSX")],
                      [FLAGS, "-DXNU_PLATFORM_MacOSX " + FLAGS],
                      [FLAGS.replace("-DCONFIG_JETSAM", "")],
                      [FLAGS.replace("-DCONFIG_EMBEDDED", "")],
                      [FLAGS.replace("-DMOCKFS", "")],
                      [FLAGS.replace("-DCONFIG_PROTECT", "")],
                      [FLAGS + " -UCONFIG_PROTECT"],
                      [FLAGS + " -U CONFIG_PROTECT"],
                      [FLAGS + " -DCONFIG_PROTECT=0"],
                      [FLAGS.replace("-DCONFIG_UBSAN_MINIMAL", "")],
                      ["-DSWEET_HFS " + FLAGS],
                      [FLAGS.replace("16.0", "18.5")]):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                check(kernel(), lines)

    def test_control_rejects_other_executables(self):
        for bad in (kernel(), kernel(1), bytes(8192)):
            with self.assertRaises(ValueError):
                check_control(bad)

    def test_source_guards(self):
        paths = ("bsd/kern/ubc_subr.c", "bsd/vm/vm_unix.c", "osfmk/vm/vm_shared_region.c",
                 "security/mac_base.c", "security/mac_internal.h", "security/mac_policy.h",
                 "osfmk/ipc/mach_kernelrpc.c", "bsd/kern/bsd_init.c")
        with tempfile.TemporaryDirectory() as tmp:
            original, prepared = (Path(tmp) / name for name in ("clean", "prepared"))
            for tree in (original, prepared):
                for name in paths:
                    path = tree / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("if (!bsd_rooted_ramdisk()) {\n\t\tFSIOC_KERNEL_ROOTAUTH\n\t}\n"
                                    if name == paths[-1] else "original\n")
            driver = prepared / "bsd/dev/jackpotlte_emmc.c"
            driver.parent.mkdir(parents=True)
            driver.write_text("devfs_make_node(...)")
            startup = prepared / paths[-1]
            startup.write_text(startup.read_text() + GUARD + PROBE + "\n}")
            check_source(original, prepared)
            for name in paths:
                path = prepared / name
                before = path.read_bytes()
                with self.subTest(name=name), self.assertRaises(ValueError):
                    path.write_text(path.read_text().replace("\n", " changed\n"))
                    check_source(original, prepared)
                path.write_bytes(before)


if __name__ == "__main__":
    unittest.main()
