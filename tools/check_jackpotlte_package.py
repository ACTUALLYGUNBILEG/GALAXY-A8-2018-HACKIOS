#!/usr/bin/env python3
"""Verify a local A8 md0 diagnostic ZIP against its exact build inputs.

No extraction, TWRP execution or connected device is required.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import zipfile

from a530n_boot import parse_boot
from make_twrp_v12_zip import INSTALLER, validate_image
from mkpayload_jackpotlte import build, reference_tools_path


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("ci", type=Path, help="directory containing the CI kernel, disk and SHA256SUMS")
    parser.add_argument("base", type=Path, help="original BOOT with the known shim and DTBH")
    parser.add_argument("adt", type=Path)
    parser.add_argument("diag", type=Path)
    parser.add_argument("--name", required=True, help="candidate label printed by the installer")
    parser.add_argument("--reference-tools", type=Path)
    args = parser.parse_args()
    kernel = args.ci / "kernel.development.a5xelte"
    disk = args.ci / "jackpotlte-root.cdr"
    digest = hashlib.sha256(kernel.read_bytes()).hexdigest()
    sums = (args.ci / "SHA256SUMS").read_text().splitlines()
    require(any(line.split() == [digest, kernel.name] for line in sums), "kernel digest mismatch")
    root = disk.read_bytes()
    require(len(root) == 8 << 20 and root[1024:1026] in (b"H+", b"HX"), "bad md0 image")
    require(root.count(args.diag.read_bytes()) == 1, "PID 1 missing, changed or duplicated")
    command = "debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT"
    payload, info = build(kernel, args.adt, reference_tools_path(args.reference_tools), command, disk)

    installer = "META-INF/com/google/android/update-binary"
    names = {"boot.img", installer, "META-INF/com/google/android/updater-script", "README.txt"}
    with zipfile.ZipFile(args.package) as z:
        require(len(z.namelist()) == len(names) and set(z.namelist()) == names, "unexpected ZIP layout")
        require(all(i.file_size <= 32 << 20 for i in z.infolist()), "oversized ZIP member")
        require(z.testzip() is None, "ZIP CRC mismatch")
        require(z.getinfo(installer).external_attr >> 16 == 0o100755, "installer mode mismatch")
        image = z.read("boot.img")
        validate_image(image, args.package)
        boot_sha = hashlib.sha256(image).hexdigest()
        expected = (INSTALLER.read_text(encoding="utf-8")
                    .replace("__IMAGE_SHA256__", boot_sha)
                    .replace("__IMAGE_SIZE__", str(len(image)))
                    .replace("__CANDIDATE_NAME__", args.name))
        require(z.read(installer) == expected.encode(), "installer, label or BOOT digest mismatch")
        require(z.read("META-INF/com/google/android/updater-script") ==
                b"# updater logic is in update-binary\n", "unexpected updater-script")

    base = parse_boot(args.base.read_bytes())
    boot = parse_boot(image)
    for field in base:
        if field != "ramdisk":
            require(boot[field] == base[field], f"BOOT {field} changed")
    require(boot["ramdisk"] == payload, "payload differs from rebuilt kernel, ADT or RAM disk")
    ident = hashlib.sha1()
    for part in ("kernel", "ramdisk", "second", "dt"):
        ident.update(boot[part])
        ident.update(struct.pack("<I", len(boot[part])))
    require(ident.digest() == image[576:596], "BOOT ID mismatch")
    print(f"Verified {len(info['segments'])} segments, md0, PID 1, BOOT, installer and ZIP CRC")
    print(f"BOOT {len(image)} bytes SHA-256 {boot_sha}")
    print(f"ZIP SHA-256 {hashlib.sha256(args.package.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
