"""The private mode must not broaden normal md0 image acceptance."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import jackpotlte_pair as pair
from check_jackpotlte_target import (CATALOG, CATALOG_ARGS, CONTROL, PAIR, PAIR_ARGS,
                                     check_control, valid_md0_command)


class PairTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name)
        # Synthetic data in place of private OS files, preserving both exact lengths.
        files = []
        for index, (name, size, _) in enumerate(pair.FILES):
            data = bytes([index + 1]) * size
            (self.path / name).write_bytes(data)
            files.append((name, size, hashlib.sha256(data).hexdigest()))
        fixture = patch.object(pair, "FILES", tuple(files))
        fixture.start()
        self.addCleanup(fixture.stop)
        self.disk = pair.make_pair(self.path)
        self.kernel = (CONTROL + CATALOG + PAIR + b"v60 rejected md0 pair\0"
                       b"v60 MAC syscall ENOPOLICY\0v60 root status ENOTSUP\0"
                       b"iOS PID 1 dyld mapped\0iOS PID 1 first syscall mprotect\0")

    def test_padding_and_files(self):
        self.assertEqual(len(self.disk), pair.SIZE)
        for i in (0, 541599, 541600, pair.DYLD_OFFSET - 1, pair.DYLD_OFFSET,
                  pair.DYLD_OFFSET + 922912 - 1, pair.DYLD_OFFSET + 922912, pair.SIZE - 1):
            bad = bytearray(self.disk)
            bad[i] ^= 1
            with self.subTest(i=i), self.assertRaises(ValueError):
                pair.check_pair(bad)
        for bad in (self.disk[:-1], self.disk + b"\0", self.disk[:541600]):
            with self.assertRaises(ValueError):
                pair.check_pair(bad)
        with self.assertRaises(ValueError):
            check_control(self.disk)

    def test_mode(self):
        self.assertTrue(valid_md0_command(self.kernel, PAIR_ARGS.encode()))
        self.assertTrue(valid_md0_command(self.kernel, CATALOG_ARGS.encode()))
        for kernel in (CONTROL + CATALOG, self.kernel[:-4], self.kernel.replace(PAIR, b"")):
            self.assertFalse(valid_md0_command(kernel, PAIR_ARGS.encode()))
        for suffix in (" a8pair=1", " a8pair=0", " extra", "\0"):
            self.assertFalse(valid_md0_command(self.kernel, (PAIR_ARGS + suffix).encode()))

    def test_input_file_mismatch(self):
        (self.path / "dyld").write_bytes((self.path / "launchd").read_bytes())
        with self.assertRaises(ValueError):
            pair.make_pair(self.path)

    def test_payload(self):
        payload = bytearray(752) + self.disk
        struct.pack_into("<8sII", payload, 0, b"SWEETXNU", 1, 2)
        struct.pack_into("<3Q", payload, 32, len(payload), 0, 4096 + pair.SIZE)
        payload[72:680] = PAIR_ARGS.encode().ljust(608, b"\0")
        struct.pack_into("<4Q", payload, 712, 4096, pair.SIZE, 752, pair.SIZE)
        pair.check_payload(payload, self.kernel)
        for i in (0, 8, 12, 32, 48, 72, 679, 712, 720, 728, 736, 752, len(payload) - 1):
            bad = bytearray(payload)
            bad[i] ^= 1
            with self.subTest(i=i), self.assertRaises(ValueError):
                pair.check_payload(bad, self.kernel)


if __name__ == "__main__":
    unittest.main()
