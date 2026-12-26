#!/usr/bin/env python3
"""Exercise the repository installer with an isolated regular file on Linux."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from make_twrp_v12_zip import CATALOG, CONTROL, DIGEST, INSTALLER, SIZE, file_root, render_installer, validate_image


def require(ok, reason):
    if not ok:
        raise SystemExit(reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--name", required=True)
    args = parser.parse_args()
    require(all(c.isalnum() or c in " .+-_" for c in args.name), "invalid label")
    with zipfile.ZipFile(args.package) as archive:
        image = archive.read("boot.img")
        validate_image(image, args.package)
        digest = hashlib.sha256(image).hexdigest()
        # Never execute code from the ZIP. Only run this checkout's template,
        # and require the original ZIP to contain that exact installer.
        script = render_installer(image, args.name)
        require(archive.read("META-INF/com/google/android/update-binary") == script.encode(),
                "installer does not match repository template")
        require(archive.testzip() is None, "bad archive CRC")

    guarded = file_root(image)
    cases = [("device", "wrong device"), ("size", "BOOT partition size"),
             ("digest", "image SHA-256 mismatch"), ("corrupt", "readback verification failed"),
             ("valid", "BOOT image verified")]
    if CONTROL in image:
        require(guarded == (CATALOG in image) == ("/data/" in script), "wrong image dependency")
        if not guarded:
            cases.append(("model", "requires SM-A530N"))
        cases.extend([("fastboot", "requires SM-A530N"),
                      ("recovery", "requires SM-A530N"), ("partial", "requires SM-A530N")])
    if guarded:
        require(script.index(DIGEST) < script.index('dd if="$IMG" of="$TARGET"'), "guard too late")
        sample = b"A" * 8192
        script = (script.replace("/sys/class/block/mmcblk0p25", "./p25")
                  .replace("/proc/self/mountinfo", "./mountinfo")
                  .replace("/data/a8ios16.img", "./root.img")
                  .replace("stat -c '%i %s' /data", "echo 2 4096")
                  .replace("400 0 1 " + str(SIZE), f"400 {os.getuid()} 1 {len(sample)}")
                  .replace("-ge " + str(SIZE // 512), "-ge 16")
                  .replace(DIGEST, hashlib.sha256(sample).hexdigest()))
        cases.extend([("model", "requires SM-A530N"), ("geometry", "unexpected USERDATA"),
                      ("mount", "need /data mounted"), ("bind", "need /data mounted"),
                      ("missing", "missing regular"), ("symlink", "missing regular"),
                      ("mode", "wrong iOS image"), ("short", "wrong iOS image"),
                      ("changed", "iOS image SHA-256 mismatch")])
    # Substitute a private file for the recovery environment and block nodes.
    # Keep ZIP extraction, length, digest, copy and readback calculations intact.
    start = script.index("for p in /dev/block/")
    end = script.index("  real=", start)
    script = script[:start] + 'for p in ./BOOT; do\n  [ -f "$p" ] || continue\n' + script[end:]
    script = (script.replace("/dev/block/mmcblk0p12", '"$PWD/BOOT"')
              .replace("/tmp/jackpotlte-xnu-v12.img", "./extracted.img")
              .replace('of="$TARGET" bs=4096', 'of="$TARGET" bs=4096 conv=notrunc')
              .replace('> "/proc/self/fd/$OUTFD"', '>&1')
              .replace("\nsync\n", '\nif [ "$MODE" = corrupt ]; then printf X 1<> ./BOOT; fi\n'))
    require("/dev/block" not in script and "/tmp/" not in script and "\nsync\n" not in script,
            "unexpected recovery path")
    script = """getprop() {
  case "$1" in
    ro.twrp.boot) if [ "$MODE" = recovery ]; then echo 0; else echo 1; fi ;;
    ro.twrp.fastbootd) if [ "$MODE" = fastboot ]; then echo 1; else echo 0; fi ;;
    ro.boot.em.model) if [ "$MODE" = model ]; then echo OTHER; else echo SM-A530N; fi ;;
    *) printf '%s' "$DEVICE_NAME" ;;
  esac
}
blockdev() { wc -c < "$2"; }
""" + script
    subprocess.run(["/bin/sh", "-n", str(INSTALLER)], check=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        target = root / "BOOT"
        package = args.package.resolve()
        damaged = io.BytesIO()
        with zipfile.ZipFile(damaged, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("boot.img", b"X" + image[1:])
        (root / "bad.zip").write_bytes(damaged.getvalue())
        for mode, expected in cases:
            if guarded:
                part = root / "p25"
                part.mkdir(exist_ok=True)
                for key, val in {"dev": "259:17", "uevent": "PARTNAME=USERDATA",
                                 "start": "0" if mode == "geometry" else "8480768",
                                 "size": "52576256"}.items():
                    (part / key).write_text(val + "\n")
                mount = "39 1 259:17 / /data rw - ext4 p25 rw\n"
                if mode == "bind":
                    mount += "40 1 259:17 / ./root.img rw - ext4 p25 rw\n"
                (root / "mountinfo").write_text("" if mode == "mount" else mount)
                staged = root / "root.img"
                staged.unlink(missing_ok=True)
                if mode == "symlink":
                    staged.symlink_to("mountinfo")
                elif mode != "missing":
                    staged.write_bytes(sample[:-1] if mode == "short" else
                                       b"B" * len(sample) if mode == "changed" else sample)
                    staged.chmod(0o666 if mode == "mode" else 0o400)
            before = b"Z" * ((32 << 20) - int(mode == "size"))
            target.write_bytes(before)
            trial = subprocess.run(
                ["/bin/sh", "-c", script, "installer", "3", "1",
                 "bad.zip" if mode == "digest" else str(package)], cwd=root,
                env={"PATH": "/usr/bin:/bin", "MODE": mode,
                     "DEVICE_NAME": {"device": "other", "partial": "jackpotlte2"}.get(mode, "jackpotlte")},
                capture_output=True, text=True, timeout=30)
            require((trial.returncode == 0) == (mode == "valid") and expected in trial.stdout,
                    f"{mode} unexpected result {trial.stdout} {trial.stderr}")
            after = target.read_bytes()
            require(after[len(image):] == before[len(image):], "tail of test file changed")
            if mode == "valid":
                require(after[:len(image)] == image and digest[:32] in trial.stdout and
                        digest[32:] in trial.stdout, "bad copy or missing readback lines")
            elif mode == "corrupt":
                require(after[0:1] == b"X" and after[1:len(image)] == image[1:], "bad corruption control")
            else:
                require(after == before, "preflight failure modified the test file")
            print(f"{mode} OK")


if __name__ == "__main__":
    main()
