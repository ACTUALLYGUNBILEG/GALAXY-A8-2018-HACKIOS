#!/usr/bin/env python3
"""Check a host-only A8 file-backed BOOT image against its inputs. No installation."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import zipfile

from check_jackpotlte_package import require, verify_boot
from check_jackpotlte_target import check as check_target
from check_jackpotlte_recovery import DIGEST, IMAGE, SIZE
from make_twrp_v12_zip import render_installer, validate_image
from mkpayload_jackpotlte import build, reference_tools_path

COMMAND = "debug=0x14 cpus=1 keepsyms=1 rd=a8file"


def record(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("ci", type=Path)
    parser.add_argument("base", type=Path)
    parser.add_argument("adt", type=Path)
    parser.add_argument("--reference-tools", type=Path)
    parser.add_argument("--ram", action="store_true", help="expect the volatile v43 RAM layer")
    parser.add_argument("--exec-trace", action="store_true", help="require the v44 exec diagnostics")
    parser.add_argument("--ios-target", action="store_true", help="require v45 iPhoneOS target and build log")
    parser.add_argument("--package", type=Path, help="also verify the guarded local TWRP ZIP")
    parser.add_argument("--name", help="expected package label")
    parser.add_argument("--manifest", type=Path, help="create a new host verification record")
    args = parser.parse_args()
    if bool(args.name) != bool(args.package):
        parser.error("use --package with --name")
    command = COMMAND + (" a8ram=1" if args.ram else "")
    require(args.image.is_file() and args.image.stat().st_size <= 32 << 20,
            "expected a BOOT regular file")
    image = args.image.read_bytes()
    validate_image(image, args.image)
    kernel = args.ci / "kernel.development.a5xelte"
    raw = kernel.read_bytes()
    digest = record(raw)
    sums = (args.ci / "SHA256SUMS").read_text().splitlines()
    require(any(s.split() == [digest["sha256"], kernel.name] for s in sums),
            "kernel digest mismatch")
    if args.ios_target:
        with (args.ci / "build.log").open(encoding="utf-8", errors="replace") as log:
            check_target(raw, log)
    for marker in (b"v42 locating USERDATA image", b"v42 read-only iOS image selected",
                   b"iOS PID 1 dyld mapped", b"iOS PID 1 exec returned success",
                   b"iOS PID 1 first syscall mprotect", b"iOS PID 1 cache map returned OK"):
        require(marker + b"\0" in raw, f"missing marker {marker!r}")
    if args.ram:
        for marker in (b"v43 RAM overlay 16 MiB ready", b"v43 volatile iOS root selected",
                       b"first iOS root write held in RAM", b"iOS RAM overlay full",
                       b"root read-write remount entered", b"root remount returned OK"):
            require(marker + b"\0" in raw, f"missing marker {marker!r}")
    if args.exec_trace:
        for marker in (b"v44 activation EACCES", b"process_signature EACCES",
                       b"proc_transstart EACCES", b"iOS PID 1 exec EACCES", b"iOS PID 1 exec EPERM"):
            require(marker + b"\0" in raw, f"missing marker {marker!r}")
    payload, info = build(kernel, args.adt, reference_tools_path(args.reference_tools), command)
    boot = verify_boot(image, payload, args.base)
    magic, version, count = struct.unpack_from("<8sII", payload)
    require((magic, version, count) == (b"SWEETXNU", 1, len(info["segments"])), "bad handoff")
    require(payload[72:680].rstrip(b"\0") == command.encode(), "wrong root selection")
    off, size = struct.unpack_from("<QQ", payload, 32)
    adt = args.adt.read_bytes()
    require(adt == payload[off:off + size] and b"RAMDisk" not in adt
            and len(payload) - off - size < 16 and not any(payload[off + size:]),
            "unexpected ADT or appended data")
    prev = 680 + 32 * count
    for i in range(count):
        va, span, start, n = struct.unpack_from("<4Q", payload, 680 + i * 32)
        require((va, span) == tuple(info["segments"][i][1:])
                and prev <= start <= start + n <= off, "invalid segment")
        prev = start + n
    result = {
        "device": "SM-A530N", "status": "host check only", "boot_args": command,
        "volatile_write_capacity": (16 << 20) if args.ram else 0,
        "kernel": digest, "adt": record(adt), "shim": record(boot["kernel"]),
        "dtbh": record(boot["dt"]), "payload": record(payload), "boot": record(image),
        "required_external_image": {"path_in_recovery": IMAGE, "bytes": SIZE, "sha256": DIGEST},
    }
    if args.ios_target:
        result["kernel_target"] = "arm64 iPhoneOS 16.0"
    print(f"Checked {count} kernel segments and BOOT SHA-256 {result['boot']['sha256']}")
    if args.package:
        binary = "META-INF/com/google/android/update-binary"
        updater = "META-INF/com/google/android/updater-script"
        expected = {"boot.img", binary, updater, "README.txt"}
        with zipfile.ZipFile(args.package) as z:
            require(len(z.namelist()) == len(expected) and set(z.namelist()) == expected
                    and all(i.file_size <= 32 << 20 for i in z.infolist()) and z.testzip() is None,
                    "unexpected ZIP contents or CRC")
            require(z.read("boot.img") == image and z.getinfo(binary).external_attr >> 16 == 0o100755
                    and z.read(updater) == b"# updater logic is in update-binary\n", "bad BOOT or ZIP metadata")
            script = z.read(binary).decode()
            require(script == render_installer(image, args.name) and IMAGE in script
                    and DIGEST in script and script.index(DIGEST) < script.index('dd if="$IMG" of="$TARGET"'),
                    "wrong installer or missing root verification")
        result["package"] = record(args.package.read_bytes())
        result["label"] = args.name
        print(f"Guarded ZIP SHA-256 {result['package']['sha256']}")
    print("External root required. Storage and device boot were not tested by this check.")
    if args.manifest:
        with args.manifest.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")


if __name__ == "__main__":
    main()
