#!/usr/bin/env python3
"""Build a disposable unjournaled HFSX diagnostic disk on Linux using a diagnostic Mach-O.

Use a regular file under a private temporary directory for all guest writes.
An existing output is never replaced. No physical device is passed to guestfish.
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from inspect_jackpotlte_hfsx import IOS16_FILES, inspect


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("diag", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ios-bin", type=Path, help="local 20H392 launchd and dyld directory for v41")
    args = parser.parse_args()
    if args.output.exists() or not args.diag.is_file():
        parser.error("supply a diagnostic Mach-O and a new output filename")
    data = args.diag.read_bytes()
    if (not data.startswith(b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01") or
            b"A530N PID 1: heartbeat\n" not in data or
            sum(label in data for label in (b"A8 eMMC BOOT 4K PASS\n", b"A8 VFS TEXT 4K PASS\n")) != 1):
        parser.error("expected the A530N diagnostic init")
    child = b"/sbin/a8launchd\0" in data
    if child != bool(args.ios_bin):
        parser.error("use --ios-bin only with the v41 child diagnostic")
    layout = (3, 5, 4096, 2048) if child else (1, 3, 4096, 2048)
    digest = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(prefix="a8-hfsx-") as tmp:
        work = Path(tmp)
        raw = work / "fixture.hfsx"
        (work / "init").write_bytes(data)
        extra = ""
        if child:
            extra = "mkdir /usr\nmkdir /usr/lib\n"
            for dest, (size, sha) in IOS16_FILES.items():
                source = "dyld" if dest == "/usr/lib/dyld" else "launchd"
                binary = (args.ios_bin / source).read_bytes()
                if len(binary) != size or hashlib.sha256(binary).hexdigest() != sha:
                    parser.error(f"unexpected 20H392 {source}")
                (work / source).write_bytes(binary)
                extra += f"upload {source} {dest}\nchmod 0755 {dest}\nchown 0 0 {dest}\n"
        with raw.open("xb") as f:
            f.truncate(8 << 20)
        subprocess.run(["mkfs.hfsplus", "-s", "-b", "4096", "-v", "A8HFSX", str(raw)],
                       check=True)
        env = dict(os.environ, LIBGUESTFS_BACKEND="direct", LIBGUESTFS_BACKEND_SETTINGS="force_tcg")
        guest = ["guestfish", "--format=raw", "-a", str(raw)]
        subprocess.run(guest, cwd=work, env=env, check=True, text=True, input=f"""run
mount /dev/sda /
mkdir /sbin
mkdir /dev
upload init /sbin/launchd
chmod 0755 /sbin/launchd
chown 0 0 /sbin/launchd
{extra}sync
umount-all
""")
        # Linux can leave the alternate header at its pre-population counts.
        # Only synchronize the freshly built, unmounted temporary fixture.
        image = raw.read_bytes()
        if len(image) != 8 << 20 or image[1024:1028] != b"HX\x00\x05":
            raise SystemExit("unexpected size or HFSX signature")
        primary, alternate = image[1024:1536], image[-1024:-512]
        flags, = struct.unpack_from(">I", primary, 4)
        if flags & 0x2800 or not flags & 0x100:
            raise SystemExit("expected an unjournaled, cleanly unmounted fixture")
        if (primary[:8] != alternate[:8] or primary[40:48] != alternate[40:48] or
                primary[112:] != alternate[112:] or
                struct.unpack_from(">4I", primary, 32) != layout):
            raise SystemExit("unexpected HFSX geometry, file counts or metadata extents")
        if primary != alternate:
            with raw.open("r+b") as f:
                f.seek(-1024, 2)
                f.write(primary)
        # mkfs.hfsplus can omit the root's HFSX folder count. Populate only
        # those two fields, after validating the unmounted private fixture.
        edits = inspect(raw, work / "init", plan_root_count=True)
        if edits:
            with raw.open("r+b") as f:
                for pos, before, after in edits:
                    f.seek(pos)
                    if f.read(len(before)) != before:
                        raise SystemExit("fixture changed during inspection")
                    f.seek(pos)
                    f.write(after)
        inspect(raw, work / "init")
        subprocess.run(["fsck.hfsplus", "-f", "-n", str(raw)], check=True)
        check = subprocess.run([*guest, "--ro"], cwd=work, env=env, check=True, text=True,
                               stdout=subprocess.PIPE, input="""run
mount-ro /dev/sda /
is-dir /dev
is-file /sbin/Launchd
checksum sha256 /sbin/launchd
stat /sbin/launchd
umount-all
""").stdout.splitlines()
        if check[:3] != ["true", "false", digest] or not {"uid: 0", "gid: 0", "mode: 33261"} <= set(check):
            raise SystemExit("unexpected guest permissions, /dev or diagnostic contents")
        image = raw.read_bytes()
        if image[1024:1536] != primary or image[-1024:-512] != primary:
            raise SystemExit("volume headers differ after verification")
        with args.output.open("xb") as dst, raw.open("rb") as src:
            shutil.copyfileobj(src, dst)
        print(f"HFSX bytes={len(image)} sha256={hashlib.sha256(image).hexdigest()}")
        print(f"PID 1 sha256={digest}")


if __name__ == "__main__":
    main()
