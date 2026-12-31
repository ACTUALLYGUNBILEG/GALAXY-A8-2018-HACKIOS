#!/usr/bin/env python3
"""Create a 4 KiB SWEETXNU handoff payload for the Galaxy A8 2018.

The output is a raw payload intended to be supplied as the Samsung boot
ramdisk/initrd to the local jackpotlte EL1 loader. It is not a kernel Image,
Samsung BOOT image, or flashable image by itself.
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
from pathlib import Path

from check_jackpotlte_target import CONTROL, PAIR_ARGS, valid_md0_command, check_control
from mkadt_jackpotlte import reference_tools_path


ROOT = Path(__file__).resolve().parents[1]
PAGE_SIZE = 0x1000
KERNEL_VA_ALIGN = 0x2000000
XNU_RAM_BASE = 0x880000000
XNU_RAM_SIZE = 0x20000000
BOOT_LINE_LENGTH = 608
CMDLINE_OFFSET = 0x48
SEGMENT_TABLE_OFFSET = CMDLINE_OFFSET + BOOT_LINE_LENGTH
LC_SEGMENT_64 = 0x19
LC_UNIXTHREAD = 0x5
LC_DYLD_CHAINED_FIXUPS = 0x80000034
MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPE_ARM64 = 0x0100000C
VM_PROT_EXECUTE = 4
FIXTURE_OFFSET = 16 << 20  # Relative to the Android BOOT header, not the initrd.
FIXTURE_COMMAND = "debug=0x14 cpus=1 keepsyms=1 rd=a8hfsx"


def align(value: int, boundary: int) -> int:
    return (value + boundary - 1) & ~(boundary - 1)


def adt_ram(adt_path: Path, reference_tools: Path) -> tuple[int, int]:
    sys.path.insert(0, str(reference_tools))
    import adt  # type: ignore[import-not-found]

    root, _ = adt.parse(adt_path.read_bytes())
    chosen = next((node for node in root.children
                   if node.prop("name") == b"chosen\0"), None)
    if chosen is None:
        raise SystemExit("ADT has no /chosen node")
    base_blob = chosen.prop("dram-base")
    size_blob = chosen.prop("dram-size")
    if base_blob is None or size_blob is None or len(base_blob) != 8 or len(size_blob) != 8:
        raise SystemExit("ADT /chosen lacks 64-bit dram-base/dram-size")
    return struct.unpack("<Q", base_blob)[0], struct.unpack("<Q", size_blob)[0]


def adt_with_ramdisk(adt_blob: bytes, reference_tools: Path,
                     physical_base: int, size: int) -> bytes:
    sys.path.insert(0, str(reference_tools))
    import adt  # type: ignore[import-not-found]

    root, _ = adt.parse(adt_blob)
    chosen = next((node for node in root.children if node.name == "chosen"), None)
    if chosen is None:
        raise SystemExit("ADT has no /chosen node")
    memory_map = next((node for node in chosen.children
                       if node.name == "memory-map"), None)
    if memory_map is None:
        raise SystemExit("ADT has no /chosen/memory-map node")
    if memory_map.prop("RAMDisk") is not None:
        raise SystemExit("ADT already contains a /chosen/memory-map/RAMDisk property")
    # XNU's IOFindBSDRoot reads two native 64-bit values: physical base, size.
    memory_map.props.append(("RAMDisk", 0, struct.pack("<QQ", physical_base, size)))
    return adt.serialize(root)


def parse_macho(data: bytes) -> dict[str, object]:
    if len(data) < 32:
        raise SystemExit("kernel Mach-O is truncated")
    magic, cpu_type, cpu_subtype, file_type, ncmds, sizeofcmds, flags, _ = \
        struct.unpack_from("<8I", data, 0)
    if magic != MH_MAGIC_64 or cpu_type != CPU_TYPE_ARM64 or file_type != 2:
        raise SystemExit("expected a 64-bit ARM Mach-O executable")
    if 32 + sizeofcmds > len(data):
        raise SystemExit("Mach-O load-command table exceeds the file")

    segments: list[dict[str, int | str]] = []
    entry = None
    offset = 32
    for _ in range(ncmds):
        if offset + 8 > 32 + sizeofcmds:
            raise SystemExit("truncated Mach-O load command")
        command, command_size = struct.unpack_from("<II", data, offset)
        if command_size < 8 or offset + command_size > 32 + sizeofcmds:
            raise SystemExit("invalid Mach-O load-command size")
        if command == LC_SEGMENT_64:
            if command_size < 72:
                raise SystemExit("truncated LC_SEGMENT_64")
            name = data[offset + 8:offset + 24].split(b"\0", 1)[0].decode("ascii", "replace")
            vmaddr, vmsize, fileoff, filesize = struct.unpack_from("<4Q", data, offset + 24)
            initprot = struct.unpack_from("<I", data, offset + 60)[0]
            if fileoff > len(data) or filesize > len(data) - fileoff:
                raise SystemExit(f"{name}: segment file range exceeds the kernel")
            if vmaddr + vmsize < vmaddr:
                raise SystemExit(f"{name}: segment virtual range overflows")
            segments.append({"name": name, "vmaddr": vmaddr, "vmsize": vmsize,
                             "fileoff": fileoff, "filesize": filesize,
                             "initprot": initprot})
        elif command == LC_UNIXTHREAD:
            if command_size < 16 + 33 * 8:
                raise SystemExit("truncated ARM64 LC_UNIXTHREAD")
            flavor, count = struct.unpack_from("<II", data, offset + 8)
            if flavor != 6 or count < 68:
                raise SystemExit("LC_UNIXTHREAD is not ARM_THREAD_STATE64")
            entry = struct.unpack_from("<Q", data, offset + 16 + 32 * 8)[0]
        elif command == LC_DYLD_CHAINED_FIXUPS:
            raise SystemExit(
                "this first A8 payload packer does not apply chained fixups; "
                "rebuild a kernel without LC_DYLD_CHAINED_FIXUPS"
            )
        offset += command_size
    if offset != 32 + sizeofcmds:
        raise SystemExit("Mach-O load-command sizes do not match sizeofcmds")
    if entry is None or not segments:
        raise SystemExit("Mach-O lacks loadable segments or an entry point")

    text = next((segment for segment in segments if segment["name"] == "__TEXT"), None)
    if text is None or text["fileoff"] != 0 or text["vmsize"] == 0:
        raise SystemExit("Mach-O __TEXT segment is missing or malformed")
    if not any(segment["initprot"] & VM_PROT_EXECUTE and
               segment["vmaddr"] <= entry < segment["vmaddr"] + segment["vmsize"]
               for segment in segments):
        raise SystemExit("Mach-O entry point is not in an executable segment")
    return {"cpu_subtype": cpu_subtype & 0xFF, "flags": flags,
            "segments": segments, "entry": entry, "text": text}


def build(kernel_path: Path, adt_path: Path, reference_tools: Path,
          cmdline: str, ramdisk_path: Path | None = None
          ) -> tuple[bytes, dict[str, object]]:
    data = bytearray(kernel_path.read_bytes())
    control = CONTROL in data
    if ("a8pair=" in cmdline and not control) or (control and (
            not valid_md0_command(data, cmdline.encode()) or ramdisk_path is None)):
        raise SystemExit("expected the matching md0 MockFS diagnostic command and RAM disk")
    macho = parse_macho(data)
    segments = [segment for segment in macho["segments"] if segment["vmsize"]]
    text = macho["text"]
    assert isinstance(text, dict)
    if text["name"] != "__TEXT":
        raise SystemExit("first segment must be __TEXT for this loader")
    virt_base = text["vmaddr"] & ~(KERNEL_VA_ALIGN - 1)
    kernel_end = align(max(segment["vmaddr"] + segment["vmsize"]
                           for segment in segments), PAGE_SIZE)
    if kernel_end <= virt_base:
        raise SystemExit("kernel virtual range is invalid")

    for index, segment in enumerate(segments):
        relative = segment["vmaddr"] - virt_base
        if relative < 0 or relative + segment["vmsize"] > XNU_RAM_SIZE:
            raise SystemExit(f"{segment['name']}: segment exceeds the A8 512 MiB window")
        if segment["vmaddr"] % PAGE_SIZE:
            raise SystemExit(f"{segment['name']}: segment start is not 4 KiB aligned")
        for prior in segments[:index]:
            prior_start = prior["vmaddr"]
            prior_end = prior_start + prior["vmsize"]
            if segment["vmaddr"] < prior_end and prior_start < segment["vmaddr"] + segment["vmsize"]:
                raise SystemExit(f"{segment['name']}: virtual segment overlaps {prior['name']}")

    adt_blob = adt_path.read_bytes()
    phys_base, mem_size = adt_ram(adt_path, reference_tools)
    if phys_base != XNU_RAM_BASE or mem_size != XNU_RAM_SIZE:
        raise SystemExit(
            f"expected provisional A8 RAM window {XNU_RAM_BASE:#x}+{XNU_RAM_SIZE:#x}, "
            f"ADT contains {phys_base:#x}+{mem_size:#x}"
        )
    if (macho["entry"] < virt_base or macho["entry"] >= kernel_end or
            kernel_end - virt_base > mem_size):
        raise SystemExit("kernel entry or extent lies outside the selected RAM window")

    payload_segments: list[tuple[int, int, bytes]] = []
    for segment in segments:
        start = segment["fileoff"]
        end = start + segment["filesize"]
        payload_segments.append((segment["vmaddr"], segment["vmsize"], data[start:end]))

    ramdisk_info = None
    if ramdisk_path is not None:
        ramdisk = ramdisk_path.read_bytes()
        if not ramdisk:
            raise SystemExit("root RAM disk image is empty")
        if cmdline == PAIR_ARGS:
            from jackpotlte_pair import check_disk
            check_disk(ramdisk, data)
        elif control:
            check_control(ramdisk)
        ramdisk_va = kernel_end
        ramdisk_size = align(len(ramdisk), PAGE_SIZE)
        ramdisk_pa = phys_base + (ramdisk_va - virt_base)
        ramdisk_offset = ramdisk_va - virt_base
        if ramdisk_va % PAGE_SIZE or ramdisk_size > mem_size - ramdisk_offset:
            raise SystemExit("root RAM disk exceeds the selected A8 RAM window")
        adt_blob = adt_with_ramdisk(adt_blob, reference_tools, ramdisk_pa, ramdisk_size)
        payload_segments.append((ramdisk_va, ramdisk_size, ramdisk))
        kernel_end = ramdisk_va + ramdisk_size
        ramdisk_info = (ramdisk_va, ramdisk_pa, ramdisk_size)

    required = (kernel_end - virt_base) + len(adt_blob) + PAGE_SIZE * 2
    if required > mem_size:
        raise SystemExit("kernel, ADT, and boot arguments do not fit in the RAM window")

    output = bytearray(SEGMENT_TABLE_OFFSET + 32 * len(payload_segments))
    table: list[tuple[int, int, int, int]] = []
    for index, (vmaddr, vmsize, segment_data) in enumerate(payload_segments):
        if cmdline == PAIR_ARGS and index == len(payload_segments) - 1:
            from jackpotlte_pair import pair_source_offset
            output.extend(bytes(pair_source_offset(len(output)) - len(output)))
        file_offset = len(output)
        output.extend(segment_data)
        output.extend(b"\0" * (-len(output) & 0xF))
        table.append((vmaddr, vmsize, file_offset, len(segment_data)))

    adt_offset = len(output)
    output.extend(adt_blob)
    output.extend(b"\0" * (-len(output) & 0xF))
    struct.pack_into("<8sII", output, 0, b"SWEETXNU", 1, len(table))
    struct.pack_into("<7Q", output, 0x10, virt_base, macho["entry"], adt_offset,
                     len(adt_blob), kernel_end, phys_base, mem_size)
    encoded_cmdline = cmdline.encode("ascii", "strict")[:BOOT_LINE_LENGTH - 1]
    output[CMDLINE_OFFSET:CMDLINE_OFFSET + len(encoded_cmdline)] = encoded_cmdline
    for index, segment in enumerate(table):
        struct.pack_into("<4Q", output, SEGMENT_TABLE_OFFSET + 32 * index, *segment)

    info: dict[str, object] = {
        "virtual_base": virt_base,
        "entry": macho["entry"],
        "kernel_end": kernel_end,
        "physical_base": phys_base,
        "memory_size": mem_size,
        "adt_size": len(adt_blob),
        "payload_size": len(output),
        "segments": [(segment["name"], segment["vmaddr"], segment["vmsize"])
                     for segment in segments],
    }
    if ramdisk_info is not None:
        ramdisk_va, ramdisk_pa, ramdisk_size = ramdisk_info
        info["ramdisk_virtual"] = ramdisk_va
        info["ramdisk_physical"] = ramdisk_pa
        info["ramdisk_size"] = ramdisk_size
        info["segments"].append(("__RAMDISK", ramdisk_va, ramdisk_size))
    if cmdline == PAIR_ARGS:
        from jackpotlte_pair import check_fdt_gap
        check_fdt_gap(output)
        info["ramdisk_source_offset"] = table[-1][2]
    return bytes(output), info


def build_fixture_payload(kernel: Path, adt: Path, reference_tools: Path, base_path: Path,
                          fixture_path: Path, diagnostic: Path) -> tuple[bytes, dict[str, object]]:
    """Append an HFSX disk outside the loader's segment table and ADT."""
    from a530n_boot import TARGET_BOARD, TARGET_PAGE_SIZE, parse_boot
    from inspect_jackpotlte_hfsx import inspect

    base = parse_boot(base_path.read_bytes())
    page = base["page_size"]
    if base["name"] != TARGET_BOARD or page != TARGET_PAGE_SIZE:
        raise SystemExit("expected SM-A530N base BOOT")
    child = b"/sbin/a8launchd\0" in diagnostic.read_bytes()
    version = b"v41" if child else b"v40"
    layout = (3, 5, 4096, 2048) if child else (1, 3, 4096, 2048)
    if (b"RAMDisk" in adt.read_bytes() or
            version + b" eMMC HFSX 8 MiB root selected\0" not in kernel.read_bytes()):
        raise SystemExit("need a matching eMMC kernel and an ADT without a RAMDisk")
    if fixture_path.stat().st_size != 8 << 20:
        raise SystemExit("expected an 8 MiB test volume")
    root = fixture_path.read_bytes()
    if (root[1024:1032] != bytes.fromhex("4858 0005 80000100") or
            struct.unpack_from(">4I", root, 1056) != layout or
            b"A8 VFS TEXT 4K PASS\n" not in diagnostic.read_bytes()):
        raise SystemExit("unexpected eMMC fixture header or PID 1")
    try:
        inspect(fixture_path, diagnostic)
    except ValueError as exc:
        raise SystemExit(f"invalid HFSX fixture: {exc}") from exc
    payload, info = build(kernel, adt, reference_tools, FIXTURE_COMMAND)
    start = page + align(len(base["kernel"]), page)
    gap = FIXTURE_OFFSET - start - len(payload)
    if gap < 0:
        raise SystemExit("SWEETXNU payload would overlap the HFSX root")
    payload += bytes(gap) + root
    info.update(payload_size=len(payload), boot_slice_offset=FIXTURE_OFFSET, boot_slice_gap=gap)
    return payload, info


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("adt", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--reference-tools", type=Path,
                        help="directory containing the donor adt.py helper")
    parser.add_argument("--cmdline")
    parser.add_argument("--emmc-fixture", type=Path, help="8 MiB HFSX disk at BOOT + 16 MiB")
    parser.add_argument("--base-boot", type=Path, help="BOOT with the exact loader to package")
    parser.add_argument("--emmc-init", type=Path, help="CI jackpotlte-emmc-init.mach")
    parser.add_argument("--ramdisk", type=Path,
                        help="raw root image (v45 uses jackpotlte-diag.mach), selects rd=md0")
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("output already exists; choose a new payload path")
    reference_tools = reference_tools_path(args.reference_tools)
    if args.emmc_fixture or args.base_boot or args.emmc_init:
        if (not all((args.emmc_fixture, args.base_boot, args.emmc_init)) or
                args.ramdisk or args.cmdline is not None):
            parser.error("use --emmc-fixture, --base-boot and --emmc-init together without --ramdisk or --cmdline")
        payload, info = build_fixture_payload(args.kernel, args.adt, reference_tools, args.base_boot,
                                              args.emmc_fixture, args.emmc_init)
    else:
        cmdline = "debug=0x14 cpus=1 keepsyms=1" if args.cmdline is None else args.cmdline
        if args.ramdisk and not any(part.startswith("rd=") for part in cmdline.split()):
            cmdline = f"{cmdline} rd=md0".strip()
        payload, info = build(args.kernel, args.adt, reference_tools, cmdline, args.ramdisk)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("xb") as stream:
        stream.write(payload)
    for key, value in info.items():
        if key != "segments":
            print(f"{key}={value:#x}" if isinstance(value, int) else f"{key}={value}")
    for name, vmaddr, vmsize in info["segments"]:
        print(f"segment={name} vmaddr={vmaddr:#x} vmsize={vmsize:#x}")
    print("format=raw SWEETXNU v1; Samsung ramdisk carries kernel payload and optional root image")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
