#!/bin/bash
set -euo pipefail
trap 'status=$?; echo "command failed ($status): $BASH_COMMAND" >&2; exit "$status"' ERR

if [[ $# -ne 3 ]]; then
  echo "usage: $0 OUTPUT_DIRECTORY INIT_ASSEMBLY MKINIT_PY" >&2
  exit 2
fi

init_assembly="$2"
mkinit_py="$3"
if [[ ! -f "$init_assembly" || ! -f "$mkinit_py" ]]; then
  echo "diagnostic init source or mkinit.py is missing" >&2
  exit 2
fi

mkdir -p "$1"
out_dir="$(cd "$1" && pwd)"
work_dir="$(mktemp -d "${RUNNER_TEMP:-/tmp}/jackpotlte-root.XXXXXX")"
source_dir="$work_dir/source"
mount_dir="$work_dir/mount"
image="$work_dir/root.dmg"
raw_image="$out_dir/jackpotlte-root.cdr"
mkdir -p "$source_dir/sbin" "$source_dir/dev"
mkdir -p "$mount_dir"

cp "$init_assembly" "$work_dir/diagnostic-init.S"
xcrun clang -target arm64-apple-ios16.0 -DA8_MOCKFS=1 -c \
  "$work_dir/diagnostic-init.S" -o "$work_dir/diagnostic-init.o"
python3 "$(dirname "$0")/mkinit_jackpotlte.py" "$mkinit_py" \
  "$work_dir/diagnostic-init.o" "$source_dir/sbin/launchd"
codesign --verify --strict "$source_dir/sbin/launchd"
PYTHONPATH="$(dirname "$0")" python3 - "$source_dir/sbin/launchd" <<'PY'
from pathlib import Path
import sys
from check_jackpotlte_target import check_control
check_control(Path(sys.argv[1]).read_bytes())
PY
chmod 755 "$source_dir/sbin/launchd"
launchd_sha="$(shasum -a 256 "$source_dir/sbin/launchd" | awk '{print $1}')"
echo "diagnostic_launchd_bytes=$(stat -f %z "$source_dir/sbin/launchd") sha256=$launchd_sha"
# Keep the HFS+ archive for comparison. Only the raw executable is used
# as the payload of the iPhoneOS MockFS diagnostic.
cp "$source_dir/sbin/launchd" "$out_dir/jackpotlte-diag.mach"

# Retain the VFS comparison program as a separate artifact.
xcrun clang -target arm64-apple-ios16.0 -DA8_EMMC_ROOT=1 -c \
  "$work_dir/diagnostic-init.S" -o "$work_dir/emmc-init.o"
python3 "$(dirname "$0")/mkinit_jackpotlte.py" "$mkinit_py" \
  "$work_dir/emmc-init.o" "$out_dir/jackpotlte-emmc-init.mach"
codesign --verify --strict "$out_dir/jackpotlte-emmc-init.mach"

hdiutil create -size 8m -fs HFS+ -volname A8XNUROOT \
  -layout NONE -format UDRW -srcfolder "$source_dir" -o "$image"

hdiutil attach -nobrowse -readonly -mountpoint "$mount_dir" "$image"
test -x "$mount_dir/sbin/launchd"
test -d "$mount_dir/dev"
cmp "$source_dir/sbin/launchd" "$mount_dir/sbin/launchd"
hdiutil detach "$mount_dir"

# UDTO exports a flat HFS+ comparison image. v45 uses the executable above.
hdiutil convert "$image" -format UDTO -o "$out_dir/jackpotlte-root"
if [[ ! -f "$raw_image" && -f "$out_dir/jackpotlte-root" ]]; then
  mv "$out_dir/jackpotlte-root" "$raw_image"
fi
if [[ ! -f "$raw_image" ]]; then
  echo "hdiutil did not create the expected raw HFS+ image: $raw_image" >&2
  ls -la "$out_dir"
  exit 1
fi

python3 - "$raw_image" <<'PY'
from pathlib import Path
import hashlib
import sys

image = Path(sys.argv[1])
with image.open("rb") as stream:
    stream.seek(1024)
    signature = stream.read(2)
if image.stat().st_size != 8 * 1024 * 1024:
    raise SystemExit(f"unexpected root image size: {image.stat().st_size}")
if signature != b"H+":
    raise SystemExit(f"expected HFS+ volume header at byte 1024, got {signature!r}")
digest = hashlib.sha256(image.read_bytes()).hexdigest()
print(f"root_image={image} bytes={image.stat().st_size} hfs_signature={signature.hex()} sha256={digest}")
PY
