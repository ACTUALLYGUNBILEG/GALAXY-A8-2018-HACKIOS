#!/usr/bin/env python3
"""Check a host-only A8 file-backed BOOT image against its inputs. No installation."""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from check_jackpotlte_package import require, verify_boot
from check_jackpotlte_recovery import DIGEST, IMAGE, SIZE
from make_twrp_v12_zip import validate_image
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
    parser.add_argument("--manifest", type=Path, help="create a new host verification record")
    args = parser.parse_args()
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
    for marker in (b"v42 locating USERDATA image", b"v42 read-only iOS image selected",
                   b"iOS PID 1 dyld mapped", b"iOS PID 1 exec returned success",
                   b"iOS PID 1 first syscall mprotect", b"iOS PID 1 cache map returned OK"):
        require(marker + b"\0" in raw, f"missing marker {marker!r}")
    payload, info = build(kernel, args.adt, reference_tools_path(args.reference_tools), COMMAND)
    boot = verify_boot(image, payload, args.base)
    magic, version, count = struct.unpack_from("<8sII", payload)
    require((magic, version, count) == (b"SWEETXNU", 1, len(info["segments"])), "bad handoff")
    require(payload[72:680].rstrip(b"\0") == COMMAND.encode(), "wrong root selection")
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
        "device": "SM-A530N", "status": "host check only", "boot_args": COMMAND,
        "kernel": digest, "adt": record(adt), "shim": record(boot["kernel"]),
        "dtbh": record(boot["dt"]), "payload": record(payload), "boot": record(image),
        "required_external_image": {"path_in_recovery": IMAGE, "bytes": SIZE, "sha256": DIGEST},
    }
    print(f"Checked {count} kernel segments and BOOT SHA-256 {result['boot']['sha256']}")
    print("External root required. Storage and device boot were not tested by this check.")
    if args.manifest:
        with args.manifest.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")


if __name__ == "__main__":
    main()
