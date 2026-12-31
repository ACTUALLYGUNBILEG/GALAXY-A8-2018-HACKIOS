#!/usr/bin/env python3
"""Verify a local A8 diagnostic ZIP against its exact build inputs.

No extraction, TWRP execution or connected device is required.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import zipfile

from a530n_boot import align, parse_boot
from check_jackpotlte_target import (CATALOG, CONTROL, CONTROL_ARGS, PAIR_ARGS, control_args, display_client, display_driver, full_frame,
                                     check as check_target, check_control, check_secondary)
from check_jackpotlte_recovery import DIGEST
from inspect_jackpotlte_hfsx import IOS16_FILES, inspect
from make_twrp_v12_zip import render_installer, validate_image
from mkpayload_jackpotlte import FIXTURE_COMMAND, build, build_fixture_payload, reference_tools_path


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def verify_control(payload, diag, tools, command=CONTROL_ARGS):
    """Independently check the embedded executable and its physical memory map."""
    import sys
    sys.path.insert(0, str(tools))
    import adt
    magic, version, count, va, _, offset, size, end, pa, memory = struct.unpack_from("<8sII7Q", payload)
    require((magic, version) == (b"SWEETXNU", 1) and 1 < count <= 32, "bad control header")
    require(payload[72:680].rstrip(b"\0") == command.encode(), "unexpected control arguments")
    address, length, start, used = struct.unpack_from("<4Q", payload, 680 + 32 * (count - 1))
    require(address >= va and address % 4096 == 0 and length == align(len(diag), 4096)
            and address + length == end <= va + memory, "bad md0 extent")
    require(start >= 680 + 32 * count and used == len(diag) and align(start + used, 16) == offset
            and payload[start:start + used] == diag and payload.count(diag) == 1
            and not any(payload[start + used:offset]), "bad md0 executable or padding")
    tree, _ = adt.parse(payload[offset:offset + size])
    chosen, = (node for node in tree.children if node.name == "chosen")
    mapping, = (node for node in chosen.children if node.name == "memory-map")
    entries = [value for key, _, value in mapping.props if key == "RAMDisk"]
    require(entries == [struct.pack("<QQ", pa + address - va, length)], "bad ADT RAMDisk mapping")
    return length


def verify_slice(image, payload, root, adt):
    """Decode the on-disk offsets independently of the builder's layout."""
    require(image[16 << 20:24 << 20] == root and image.count(root) == 1,
            "missing, duplicated or moved BOOT HFSX slice")
    magic, version, count = struct.unpack_from("<8sII", payload)
    offset, size = struct.unpack_from("<QQ", payload, 32)
    require((magic, version) == (b"SWEETXNU", 1) and 0 < count <= 32, "bad handoff")
    require(payload[72:680].rstrip(b"\0") == b"debug=0x14 cpus=1 keepsyms=1 rd=a8hfsx",
            "unexpected eMMC command line")
    previous = 680 + 32 * count
    for i in range(count):
        _, _, start, length = struct.unpack_from("<4Q", payload, 680 + i * 32)
        require(previous <= start <= start + length <= offset, "overlapping payload segment")
        previous = start + length
    require(offset + size <= len(payload) - len(root) and payload[offset:offset + size] == adt
            and b"RAMDisk" not in adt and not any(payload[offset + size:-len(root)])
            and payload.endswith(root), "unexpected ADT, mapped disk or nonzero padding")


def verify_boot(image, payload, base_path):
    """Check the reconstructed header, shim, ADT payload, padding, DTBH and footer."""
    base_data = base_path.read_bytes()
    base = parse_boot(base_data)
    boot = parse_boot(image)
    for field in base:
        if field != "ramdisk":
            require(boot[field] == base[field], f"BOOT {field} changed")
    require(boot["ramdisk"] == payload, "payload differs from rebuilt kernel, ADT or root")
    ident = hashlib.sha1()
    for part in ("kernel", "ramdisk", "second", "dt"):
        ident.update(boot[part])
        ident.update(struct.pack("<I", len(boot[part])))
    require(ident.digest() == image[576:596], "BOOT ID mismatch")
    # The parsed string fields stop at NUL. Check the complete header and
    # padding as well, so a change outside the parsed fields cannot slip by.
    page = base["page_size"]
    header = bytearray(base_data[:page])
    struct.pack_into("<I", header, 16, len(payload))
    header[576:608] = ident.digest() + bytes(12)
    require(image[:page] == header, "BOOT header differs from the base and rebuilt ID")
    pos = page
    for part in ("kernel", "ramdisk", "second", "dt"):
        end = pos + len(boot[part])
        pos = align(end, page)
        require(not any(image[end:pos]), f"unexpected BOOT padding after {part}")
    return boot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("ci", type=Path, help="directory containing the CI kernel, disk and SHA256SUMS")
    parser.add_argument("base", type=Path, help="original BOOT with the known shim and DTBH")
    parser.add_argument("adt", type=Path)
    parser.add_argument("diag", type=Path)
    parser.add_argument("--name", required=True, help="candidate label printed by the installer")
    parser.add_argument("--reference-tools", type=Path)
    roots = parser.add_mutually_exclusive_group()
    roots.add_argument("--hfsx", type=Path, help="expected local HFSX disk instead of CI HFS+")
    roots.add_argument("--mockfs", action="store_true", help="use the CI diagnostic itself as md0")
    roots.add_argument("--pair", type=Path, help="private 20H392 md0, with the original launchd as diag")
    parser.add_argument("--emmc-root", action="store_true", help="check fixed BOOT slice")
    parser.add_argument("--manifest", type=Path, help="new JSON file recording validated inputs")
    parser.add_argument("--source-commit", help="CI source commit for the manifest")
    parser.add_argument("--run-id", type=int, help="GitHub Actions run ID for the manifest")
    args = parser.parse_args()
    if args.emmc_root and not args.hfsx:
        parser.error("--emmc-root requires --hfsx")
    if args.manifest and (not args.source_commit or len(args.source_commit) != 40 or
                          any(c not in "0123456789abcdef" for c in args.source_commit) or
                          not args.run_id or args.run_id < 1):
        parser.error("provide --source-commit and --run-id with --manifest")
    kernel = args.ci / "kernel.development.a5xelte"
    md0 = args.mockfs or args.pair is not None
    disk = (args.ci / "jackpotlte-diag.mach" if args.mockfs else
            args.pair or args.hfsx or args.ci / "jackpotlte-root.cdr")
    digest = hashlib.sha256(kernel.read_bytes()).hexdigest()
    sums = (args.ci / "SHA256SUMS").read_text().splitlines()
    require(any(line.split() == [digest, kernel.name] for line in sums), "kernel digest mismatch")
    root = disk.read_bytes()
    require((CONTROL in kernel.read_bytes()) == md0, "kernel and root mode disagree")
    if args.pair:
        from jackpotlte_pair import DYLD_OFFSET, FDT_START, FDT_END, check_fdt_gap, check_disk, check_payload, STARTUP_SIZE
        check_disk(root, kernel.read_bytes())
        startup = len(root) == STARTUP_SIZE
        if args.name.startswith(("v68 ", "v69 ")):
            require(startup, "expected the indexed startup disk")
        require(args.diag.read_bytes() == root[:IOS16_FILES["/sbin/a8launchd"][0]],
                "expected the original 20H392 launchd")
        with (args.ci / "build.log").open(encoding="utf-8", errors="replace") as log:
            check_target(kernel.read_bytes(), log)
    elif args.mockfs:
        check_control(root)
        secondary = check_secondary(kernel.read_bytes(), root)
        require(any(line.split() == [hashlib.sha256(root).hexdigest(), disk.name] for line in sums),
                "CI diagnostic digest mismatch")
        require(args.diag.read_bytes() == root, "expected the exact CI MockFS diagnostic")
        with (args.ci / "build.log").open(encoding="utf-8", errors="replace") as log:
            check_target(kernel.read_bytes(), log)
    else:
        require(len(root) == 8 << 20 and root[1024:1026] in (b"H+", b"HX"), "bad root image")
    require(root.count(args.diag.read_bytes()) == 1, "PID 1 missing, changed or duplicated")
    if args.hfsx:
        binary = "jackpotlte-emmc-init.mach" if args.emmc_root else "jackpotlte-diag.mach"
        require((args.ci / binary).read_bytes() == args.diag.read_bytes(),
                "diagnostic does not match the CI executable")
        require(root[1024:1028] == b"HX\0\x05", "expected HFSX version 5, not the CI HFS+ control")
        child = b"/sbin/a8launchd\0" in args.diag.read_bytes()
        version = (b"v41" if child else b"v40") if args.emmc_root else b"v39"
        require(version + b" HFSX CASE PASS\0" in kernel.read_bytes() and
                b"A8 HFSX CASE PASS\n" in args.diag.read_bytes(), "missing case test")
    tools = reference_tools_path(args.reference_tools)
    if args.emmc_root:
        command = FIXTURE_COMMAND
        require(b"PID 1 root file 4K PASS\0" in kernel.read_bytes(), "missing root file check")
        payload, info = build_fixture_payload(kernel, args.adt, tools, args.base, disk, args.diag)
    else:
        if args.hfsx:
            try:
                inspect(args.hfsx, args.diag)
            except ValueError as exc:
                raise SystemExit(f"invalid diagnostic root: {exc}") from exc
        command = PAIR_ARGS if args.pair else control_args(kernel.read_bytes()) if md0 else CONTROL_ARGS
        payload, info = build(kernel, args.adt, tools, command, disk)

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
        expected = render_installer(image, args.name)
        if md0:
            catalog = CATALOG in kernel.read_bytes()
            require("requires SM-A530N TWRP" in expected and ("/data/" in expected) == catalog and
                    expected.index("requires SM-A530N TWRP") < expected.index('dd if="$IMG" of="$TARGET"'),
                    "unexpected MockFS preflight")
            if catalog:
                require(DIGEST in expected and "/data/a8ios16.img" in expected and
                        expected.index(DIGEST) < expected.index('dd if="$IMG" of="$TARGET"'),
                        "missing v46 image verification")
        require(z.read(installer) == expected.encode(), "installer, label or BOOT digest mismatch")
        require(z.read("META-INF/com/google/android/updater-script") ==
                b"# updater logic is in update-binary\n", "unexpected updater-script")

    boot = verify_boot(image, payload, args.base)
    if args.emmc_root:
        verify_slice(image, boot["ramdisk"], root, args.adt.read_bytes())
    if args.pair:
        check_payload(boot["ramdisk"], kernel.read_bytes())
        check_fdt_gap(boot["ramdisk"])
        linked = kernel.read_bytes()
        trace = [f"v64 {field}\0".encode() in linked for field in
                 ("dyld entry", "main header", "EL0 PC", "FAR", "ESR", "EXC code", "SP", "LR")]
        require(all(trace) or not any(trace), "incomplete PID 1 trace")
        fixups = [f"v65 {field}\0".encode() in linked for field in (
            "prefault dyld data", "page CRC", "dyld fixup pages OK", "failed<<8 | mismatch",
            "x16", "task name", "alloc size", "TLS base", "caller offset")]
        require(not any(fixups) or (all(fixups) and all(trace)), "incomplete dyld fixup trace")
        vm_trace = [f"v67 {field}\0".encode() in linked for field in (
            "VM 16K hardware 4K", "cache call", "fcntl errno",
            "43 cache calls returned OK", "map errno", "VM page bytes")]
        require(not any(vm_trace) or (all(vm_trace) and all(fixups)), "incomplete VM page trace")
        if startup:
            startup_trace = {
                "545": "startup disk ready", "546": "cache mmap call", "547": "cache mmap errno",
                "548": "cache storage error", "549": "cache page mismatch",
                "550": "cache I/O syscall", "551": "cache I/O errno",
                "552": "bsdthread_register errno", "553": "kqueue errno",
                "554": "first posix_spawn errno",
            }
            require(all(f"v68 {text}\0".encode() in linked for text in startup_trace.values()),
                    "incomplete indexed startup trace")
            identity_trace = {"555": "cache st_dev", "556": "cache st_ino",
                              "557": "region check errno", "558": "fsgetpath errno"}
            observed = [f"v69 {text}\0".encode() in linked for text in identity_trace.values()]
            if args.name.startswith("v69 ") or any(observed):
                require(all(observed), "incomplete cache identity trace")
                startup_trace.update(identity_trace)
        if startup or args.name.startswith("v67 "):
            require(all(vm_trace), "expected VM and cache call trace")
        if all(vm_trace):
            require(all(addr % 16384 == size % 16384 == 0 for _, addr, size in info["segments"])
                    and info["ramdisk_physical"] % 16384 == 0, "expected 16 KiB segment alignment")
        if args.name.startswith(("v65 ", "v66 ")):
            require(all(fixups), "expected dyld fixup trace")
    if md0:
        mapped = verify_control(boot["ramdisk"], root, tools, command)
    source = "BOOT slice" if args.emmc_root else "md0"
    print(f"Verified {len(info['segments'])} segments, {source}, PID 1, BOOT, installer and ZIP CRC")
    print(f"BOOT {len(image)} bytes SHA-256 {boot_sha}")
    print(f"ZIP SHA-256 {hashlib.sha256(args.package.read_bytes()).hexdigest()}")
    if args.manifest:
        def record(data):
            return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}

        manifest = {
            "device": "SM-A530N", "label": args.name, "boot_args": command,
            "ci_source_commit": args.source_commit, "ci_run_id": args.run_id,
            "filesystem": "MockFS" if md0 else "HFSX" if root[1024:1026] == b"HX" else "HFS+",
            "kernel": record(kernel.read_bytes()), "adt": record(args.adt.read_bytes()),
            "shim": record(boot["kernel"]), "dtbh": record(boot["dt"]),
            "diagnostic": record(args.diag.read_bytes()),
            "payload": record(payload), "boot": record(image),
            "package": record(args.package.read_bytes()), "filename": args.package.name,
        }
        if args.emmc_root:
            manifest.update(boot_slice=record(root), boot_slice_offset_bytes=16 << 20,
                            root_mode="read-only BOOT slice")
            if child:
                manifest["ios_probe_files"] = {
                    name: {"bytes": size, "sha256": sha}
                    for name, (size, sha) in IOS16_FILES.items()
                }
        else:
            manifest["md0"] = record(root)
            if args.pair:
                manifest.update(md0_mapped_bytes=mapped, root_mode="MockFS 20H392 two-file boot",
                                platform="iPhoneOS", minimum="16.0", private=True,
                                read_only_catalog_image_sha256=DIGEST,
                                launchd=manifest.pop("diagnostic"),
                                dyld=record(root[DYLD_OFFSET:DYLD_OFFSET + IOS16_FILES["/usr/lib/dyld"][0]]))
                manifest["initrd_layout"] = {"reserved_start": FDT_START, "reserved_end": FDT_END,
                                             "md0_source": info["ramdisk_source_offset"]}
                if startup:
                    manifest["startup_trace"] = startup_trace
                    manifest.update(root_mode="MockFS 20H392 indexed startup", cache_files=43,
                                    cache_pages=167130, cache_page_bytes=16384, indexed_entries=696)
                if all(vm_trace):
                    manifest["paired_vm"] = {
                        "expected_vm_bytes": 16384, "translation_bytes": 4096,
                        "539": "VM geometry", "540": "first failing cache call number",
                        "541": "first fcntl errno", "542": "43 calls returned OK",
                        "543": "shared region map errno", "544": "VM page bytes at exec",
                    }
                if all(trace):
                    manifest["pid1_trace"] = {
                        "503": "dyld entry", "504": "main header", "505": "EL0 PC", "506": "FAR",
                        "507": "ESR", "508": "EXC code", "509": "SP", "510": "LR",
                    }
                if all(fixups):
                    manifest["dyld_fixups"] = {
                        "511": "prefault", "512-516": "mismatched CRC32 by page",
                        "517": "all five pages matched", "518": "failed<<8 | mismatch",
                        "519-526": "x16 low word", "527": "task name", "528": "alloc size",
                        "529": "TLS base", "530-538": "dyld return offsets",
                    }
                if b"v62 main cache header 16K read\0" in kernel.read_bytes():
                    manifest["secondary_mount"] = {
                        "path": "/dev/a8hx", "read_only": True, "noexec": True,
                        "system_symlink": "/dev/a8hx/System", "cache_read_limit": 16384,
                    }
                    if startup:
                        del manifest["secondary_mount"]["system_symlink"]
                    if b"v63 large kernel cache tail read\0" in kernel.read_bytes():
                        manifest["secondary_mount"]["kernel_cache_tail_limit"] = 655360
            elif args.mockfs:
                manifest.update(md0_mapped_bytes=mapped, root_mode="MockFS diagnostic only",
                                platform="iPhoneOS", minimum="16.0")
                if catalog:
                    manifest.update(read_only_catalog_image_sha256=DIGEST)
                if display_driver(kernel.read_bytes()):
                    manifest["display"] = {
                        "service": "A8Display", "width": 1080, "height": 2220, "stride": 4320,
                        "format": "BGRA", "user_client": False, "probe": "last row readback",
                    }
                    if display_client(kernel.read_bytes()):
                        manifest["display"].update(
                            user_client="IOMobileFramebufferUserClient", read_only=True,
                            selectors={"7": "panel ID", "8": "pixel size", "18": "main display"},
                            entitlement="com.apple.internal.display-params-access-privileged")
                    if full_frame(kernel.read_bytes()):
                        manifest["display"].update(
                            probe="last row and full frame readback", kernel_buffer_stride=4352,
                            kernel_buffer_bytes=((4352 * 2220 + 16383) // 16384) * 16384)
                        manifest["policy_inventory"] = ["Sandbox", "AMFI"]
                if secondary:
                    manifest["secondary_mount"] = {
                        "path": "/dev/a8hx", "read_only": True, "noexec": True,
                        "pid1_reads": ["sbin/launchd", "usr/lib/dyld"],
                        "pid1_read_mapping": "usr/lib/dyld",
                    }
                    if b"A8HX 08\n" in root:
                        manifest["secondary_mount"]["cache_probe"] = {
                            "files": 43, "ranges": 51, "pages": 102, "page_bytes": 4096,
                            "checks": ["descriptor CRC", "subcache UUIDs", "pread vs mmap", "sample CRC"],
                        }
                        if b"A8HX 10\n" in root:
                            manifest["secondary_mount"]["cache_probe"].update(
                                mapping_bytes=16384, required_libraries=36, header_pages=38)
                        if b"A8V 377\n" in root:
                            manifest["secondary_mount"]["cache_probe"]["private_layout"] = {
                                "reservation_bytes": 0xaade4000, "permissions": "read-only",
                                "post_close_range_edges": 102, "segments": 173,
                                "segment_windows": 119, "window_bytes": 16384,
                                "shared_region": "query only",
                            }
                        if b"A8D 378\n" in root:
                            manifest["secondary_mount"]["startup_probe"] = {
                                "policy": "Sandbox registration only", "path": "/dev/a8hx/sbin/launchd",
                                "scratch_bytes": 16384, "mach_vm_bytes": 278528, "guard_bytes": 16384,
                            }
                        if b"A8D 455\n" in root:
                            from check_jackpotlte_target import SPRING_PATH
                            mount = manifest["secondary_mount"]
                            mount["pid1_reads"].append(SPRING_PATH[10:-1].decode("ascii"))
                            mount["startup_probe"].update(
                                task_info="TASK_AUDIT_TOKEN PID via mach_msg2", timeout_ms=1000,
                                task_self="retain initial reference", springboard_crc32="5935144f")
        with args.manifest.open("x", encoding="utf-8") as out:
            json.dump(manifest, out, indent=2)
            out.write("\n")


if __name__ == "__main__":
    main()
