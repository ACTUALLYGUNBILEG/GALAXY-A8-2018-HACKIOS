# Inserted only for BOOT payloads with rd=a8file. Read-only preflight.
[ "$(getprop ro.twrp.boot)" = 1 ] && [ "$(getprop ro.boot.em.model)" = SM-A530N ] &&
  [ "$DEVICE" = jackpotlte ] || abort "requires SM-A530N TWRP"
A8_ROOT=/data/a8ios16.img
A8_SYS=/sys/class/block/mmcblk0p25
[ "$(cat "$A8_SYS/start")" = 8480768 ] && [ "$(cat "$A8_SYS/size")" = 52576256 ] &&
  grep -qx 'PARTNAME=USERDATA' "$A8_SYS/uevent" || abort "unexpected USERDATA partition"
A8_DEV="$(cat "$A8_SYS/dev")" || abort "cannot identify USERDATA"
awk -v dev="$A8_DEV" -v path="$A8_ROOT" '
  $5 == "/data" {
    count++
    if ($3 == dev && $4 == "/" && $0 ~ / - ext4 /) direct++
  }
  $5 == path { hidden++ }
  END { exit !(count == 1 && direct == 1 && !hidden) }
' /proc/self/mountinfo || abort "need /data mounted directly on p25 as ext4"
[ "$(stat -c '%i %s' /data)" = "2 4096" ] || abort "unsupported /data directory"
[ -f "$A8_ROOT" ] && [ ! -L "$A8_ROOT" ] || abort "missing regular iOS image"
[ "$(stat -c '%a %u %h %s' "$A8_ROOT")" = "400 0 1 __ROOT_BYTES__" ] &&
  [ "$(stat -c '%b' "$A8_ROOT")" -ge __ROOT_SECTORS__ ] || abort "wrong iOS image size, owner, mode or allocation"
ui_print "Verifying the 16 GiB iOS image. This can take several minutes."
A8_SUM="$(sha256sum "$A8_ROOT")" || abort "cannot read iOS image"
[ "$A8_SUM" = "__ROOT_DIGEST__  $A8_ROOT" ] || abort "iOS image SHA-256 mismatch"
ui_print "iOS image verified. Leave /data intact and use a clean TWRP reboot."
