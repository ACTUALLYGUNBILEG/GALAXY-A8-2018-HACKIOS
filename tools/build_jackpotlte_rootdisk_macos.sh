#!/bin/bash
set -euo pipefail
trap 'status=$?; echo "command failed ($status): $BASH_COMMAND" >&2; exit "$status"' ERR

if [[ $# -ne 1 ]]; then
  echo "usage: $0 OUTPUT_DIRECTORY" >&2
  exit 2
fi

mkdir -p "$1"
out_dir="$(cd "$1" && pwd)"
work_dir="$(mktemp -d "${RUNNER_TEMP:-/tmp}/jackpotlte-root.XXXXXX")"
mount_dir="$work_dir/mount"
image="$work_dir/root.dmg"
raw_image="$out_dir/jackpotlte-root.cdr"
mkdir -p "$mount_dir"

hdiutil create -size 8m -fs HFS+ -volname A8XNUROOT \
  -layout NONE -format UDRW -o "$image"
hdiutil attach -nobrowse -readwrite -mountpoint "$mount_dir" "$image"
mkdir -p "$mount_dir/sbin"
sync
hdiutil detach "$mount_dir"

# UDTO exports the flat sector image used by XNU's md0 RAM disk driver.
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
