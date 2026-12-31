#!/usr/bin/env python3
"""Package a validated A530N XNU diagnostic BOOT image as a TWRP ZIP."""

from pathlib import Path
import argparse
import hashlib
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BOOT = ROOT / "outputs" / "jackpotlte-xnu-8796.141.3-entry-candidate-v12-fbfix.img"
DEFAULT_OUTPUT = ROOT / "outputs" / "jackpotlte-xnu-v12-fbfix-twrp.zip"
INSTALLER = ROOT / "tools" / "twrp_installer_v12" / "update-binary"
sys.path.insert(0, str(ROOT))
from tools.a530n_boot import arm64_header, parse_boot, parse_dtbh
from tools.check_jackpotlte_recovery import DIGEST, SIZE
from tools.check_jackpotlte_target import CATALOG, CONTROL, PAIR_ARGS, valid_md0_command


def file_root(data):
    payload = parse_boot(data)["ramdisk"]
    args = payload[72:680].split(b"\0", 1)[0].split()
    return b"rd=a8file" in args or b"a8catalog=1" in args


def render_installer(data, name):
    if not name or not all(c.isalnum() or c in " .+-_" for c in name):
        raise SystemExit("invalid candidate label")
    script = INSTALLER.read_text(encoding="utf-8")
    if CONTROL in data:
        args = parse_boot(data)["ramdisk"][72:680].rstrip(b"\0")
        if args == PAIR_ARGS.encode():
            from jackpotlte_pair import check_fdt_gap, check_payload
            check_fdt_gap(parse_boot(data)["ramdisk"])
            check_payload(parse_boot(data)["ramdisk"], data)
        elif not valid_md0_command(data, args):
            raise SystemExit("wrong MockFS diagnostic command")
        anchor = 'ui_print "Writing only BOOT: $TARGET"'
        guard = ('[ "$(getprop ro.twrp.boot)" = 1 ] && [ "$(getprop ro.twrp.fastbootd)" != 1 ] && '
                 '[ "$(getprop ro.boot.em.model)" = SM-A530N ] && [ "$DEVICE" = jackpotlte ] '
                 '|| abort "requires SM-A530N TWRP"')
        if script.count(anchor) != 1:
            raise SystemExit("missing v45 device check anchor")
        script = script.replace(anchor, guard + "\n" + anchor)
    if file_root(data):
        guard = (INSTALLER.with_name("file-root-check.sh").read_text(encoding="utf-8")
                 .replace("__ROOT_DIGEST__", DIGEST).replace("__ROOT_BYTES__", str(SIZE))
                 .replace("__ROOT_SECTORS__", str(SIZE // 512)))
        anchor = 'ui_print "Writing only BOOT: $TARGET"'
        if script.count(anchor) != 1 or "__ROOT_" in guard or DIGEST not in guard:
            raise SystemExit("invalid file-root preflight")
        script = script.replace(anchor, guard + "\n" + anchor)
    return (script.replace("__IMAGE_SHA256__", hashlib.sha256(data).hexdigest())
            .replace("__IMAGE_SIZE__", str(len(data)))
            .replace("__CANDIDATE_NAME__", name))


def validate_image(data: bytes, path: Path) -> None:
    image = parse_boot(data)
    if image["page_size"] != 2048 or image["name"] != "SRPQH21B008KU":
        raise SystemExit(f"{path}: unexpected Samsung BOOT header")
    if len(data) > 32 * 1024 * 1024:
        raise SystemExit(f"{path}: image exceeds the 32 MiB BOOT partition")
    if arm64_header(image["kernel"]) is None:
        raise SystemExit(f"{path}: embedded Samsung kernel has no arm64 Image header")
    _, entries = parse_dtbh(image["dt"])
    if not any(entry[0] == 7885 for entry in entries):
        raise SystemExit(f"{path}: no Exynos 7885 DTBH entry")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--boot", type=Path, default=DEFAULT_BOOT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--name", default="XNU bring-up diagnostic")
    args = parser.parse_args()

    if not args.boot.is_file():
        raise SystemExit(f"BOOT image not found: {args.boot}")
    if not INSTALLER.is_file():
        raise SystemExit(f"TWRP installer not found: {INSTALLER}")

    boot_data = args.boot.read_bytes()
    validate_image(boot_data, args.boot)
    installer = render_installer(boot_data, args.name)
    if "__IMAGE_" in installer or "__CANDIDATE_NAME__" in installer:
        raise SystemExit("installer template has an unresolved value")

    payload = parse_boot(boot_data)["ramdisk"]
    if payload[72:680].rstrip(b"\0") == PAIR_ARGS.encode():
        from jackpotlte_pair import FDT_END, STARTUP_SIZE
        indexed = int.from_bytes(payload[32:40], "little") == FDT_END + STARTUP_SIZE
        note = ("Private loader experiment with the original 20H392 launchd and dyld.\n"
                "The verified 16 GiB /data/a8ios16.img must remain intact. Reboot cleanly.\n"
                "The physical md0 source follows the Samsung FDT gap at initrd +17 MiB.\n"
                "This is a read-only startup experiment. A panic is possible.\n"
                "Photograph 490/491, 297-304, 310-313, 492-501 and any panic.\n"
                "Keep this ZIP private. Restore the v59 BOOT image to resume diagnostics.\n")
        if indexed:
            note += ("Indexed 20H392 startup disk. Cache data is read from the private image.\n"
                     "Photograph 545 (mounted), 546/547 (mmap call and errno), 548/549 (I/O or hash error),\n"
                     "540-544, 550-554, 302-304 and the full panic if present.\n")
            if b"v69 cache st_dev\0" in boot_data:
                note += ("Include 555/556 (cache device and inode) and 557/558 "
                         "(shared region and fsgetpath errors).\n")
        else:
            note += "Only two executables are present on the RAM root.\n"
        if b"v63 large kernel cache tail read\0" in boot_data:
            note += "Stage 502 reports a kernel read of a cache tail larger than 16 KiB.\n"
        if b"v64 dyld entry\0" in boot_data:
            note += ("Photograph 503-504 (dyld entry and main header) and any 505-510 values\n"
                     "(PC, FAR, ESR, exception code, SP and LR) with the complete panic.\n")
        if b"v65 prefault dyld data\0" in boot_data:
            note += ("Capture 511-518 (dyld page checks), 519-526 (trap numbers), 527-529\n"
                     "(allocation inputs and TLS) and 530-538 (dyld caller offsets).\n")
    elif CATALOG in boot_data:
        note = ("Uses the verified /data/a8ios16.img for four read-only file checks.\n"
                "Keep /data intact and use a clean TWRP reboot. MockFS remains root.\n"
                "Only the A8 diagnostic runs. No Apple services are launched.\n")
        if b"v59 full frame readback OK\0" in boot_data:
            note += ("Capture the AMFI inventory (487-489), then 479 and 480-486.\n"
                     "The full-frame test preserves the existing console image.\n")
        if b"v58 IOMobileFramebuffer matched A8\0" in boot_data:
            note += ("v58 tests registry matching after the v57 row transfer. Capture 477 or 478.\n"
                     "A match alone cannot verify access by an entitled client.\n")
        if b"v57 A8Display row readback OK\0" in boot_data:
            note += ("A8Display checks an existing scanout row. The v56 PID 1 stays unchanged.\n"
                     "Capture the v57 result (471-476), v56 results and 270 or a panic.\n")
        if b"v56 a8hx ready for PID 1\0" in boot_data:
            note += ("PID 1 reads SpringBoard without executing it and tests Mach task_info.\n"
                     "Capture 379 or other policy state, 455, 462, 466, 467, 447, 453 and 270.\n"
                     "A heartbeat may follow errors. Photograph both ends of the display.\n")
        elif b"v55 a8hx ready for PID 1\0" in boot_data:
            note += ("Static PID 1 checks startup services after the v54 private mappings.\n"
                     "Capture 370, Sandbox status 378-381, startup stages through 453 and 270.\n"
                     "Include both ends of the screen if the console wraps.\n")
        elif b"v54 a8hx ready for PID 1\0" in boot_data:
            note += ("PID 1 maps 51 cache ranges privately and reads them after closing the files.\n"
                     "Capture the region query (361-364), 365-370 and 270 or the full error line.\n")
        elif b"v53 a8hx ready for PID 1\0" in boot_data:
            note += ("PID 1 samples 43 cache files and checks header pages for 36 libraries.\n"
                     "Capture 358, 357, 359 and 270, or any 339, 353, 360 or 400-444 failure.\n")
        elif b"v52 a8hx ready for PID 1\0" in boot_data:
            note += ("PID 1 checks launchd and dyld, then samples the 43 runtime cache files.\n"
                     "Capture 352, 357 and 270, or the full 339, 353 or 400-443 failure.\n")
        elif b"v51 a8hx ready for PID 1\0" in boot_data:
            note += ("PID 1 reads launchd and compares dyld against a read-only mapping.\n"
                     "Capture 348 through 352 and 270, or the full 339 or 353 failure.\n")
    elif file_root(boot_data):
        note = ("Requires the verified 16 GiB 20H392 regular file at /data/a8ios16.img.\n"
                "Check the ext4 map first. The image is separate and must remain intact.\n"
                "Use a clean TWRP reboot. RAM writes are lost at reset. No fallback root.\n")
    elif CONTROL in boot_data:
        note = ("MockFS RAM disk with the A8 diagnostic PID 1 only.\n"
                "This tests XNU and reads the BOOT header. No Apple userspace or HFSX root.\n")
    elif b"/sbin/a8launchd\0" in boot_data:
        note = ("Private local test with iOS 16.7.16 (20H392) launchd and dyld.\n"
                "Keep this ZIP private. No shared cache or full iOS installation.\n")
    else:
        note = "This is an experimental diagnostic image. A RAM disk may be included.\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.writestr("boot.img", boot_data)
        info = zipfile.ZipInfo("META-INF/com/google/android/update-binary")
        info.external_attr = (0o100755 << 16)
        info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(info, installer.encode("utf-8"))
        archive.writestr(
            "META-INF/com/google/android/updater-script",
            "# updater logic is in update-binary\n",
        )
        archive.writestr(
            "README.txt",
            f"Experimental {args.name} BOOT image for Galaxy A8 2018 SM-A530N (jackpotlte).\n"
            "The installer validates the image and 32 MiB BOOT partition, writes BOOT only,\n"
            "then verifies the written image hash. Keep the TWRP BOOT backup available.\n"
            + note,
        )

    print(args.output)


if __name__ == "__main__":
    main()
