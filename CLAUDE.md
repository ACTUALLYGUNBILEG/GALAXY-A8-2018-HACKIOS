# Galaxy A8 iOS 16 handoff

## Start here on December 17, 2026

Target **Samsung Galaxy A8 2018 SM-A530N**, `jackpotlte`, Exynos 7885.
The goal is iOS 16.7.16 (20H392) userland with XNU 8796.141.3 using the
A5XELTE donor configuration and A8 overrides. December 31 is a target.
There is no confirmed Apple launchd, iOS service or SpringBoard execution.
The name `/sbin/launchd` in the 8 MiB test root refers to a static diagnostic.

- **Phone baseline.** [v40](docs/bringup-plan.md#v40-device-result)
  booted the static diagnostic from a read-only 8 MiB HFSX slice at
  BOOT + 16 MiB. IMG_1150 and IMG_1151 show the v40 label, case pass
  (271) and resumed heartbeat (270). The old formatter silently drops
  stages above 271, so the file comparison at 280 remains unknown.
  A later recovery readback matched all 26,048,528 bytes of the v40
  BOOT image. The full 32 MiB partition was backed up separately and
  verified. Measured uptime and repeat count remain unknown.
  Keep [v39](docs/bringup-plan.md#v39-device-result) as the md0 control.
- **Ready for a phone test.** [v41](docs/bringup-plan.md#v41-ios-loader-trial)
  shows the missing stages and keeps the same BOOT slice. After both
  tests pass the static PID 1 forks a child that tries to exec the
  original iOS launchd as `/sbin/a8launchd` with `/usr/lib/dyld`.
  The shared cache and system libraries are absent. Expect early failure.
  [Run #69](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49540062069)
  produced the kernel and eMMC init at `a04428e`. The private ZIP is
  `outputs/jackpotlte-xnu-v41-emmc-root-twrp.zip`.
  Expected BOOT SHA-256 starts `b9b812b4cdbbbe9e`.
  Keep the ZIP and Apple binaries local. No v41 phone evidence yet.
- **Full image, host only.** [v42](docs/bringup-plan.md#v42-file-backed-ios-root)
  uses `rd=a8file` for one read-only HFSX file inside ext4 on p25.
  [Run #71](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49787560385)
  at `d31e894` supports the measured 512-byte inodes. The previous
  revision supported only 256. The compiled ARM64 reader passed a
  129-extent host test. The host-only BOOT hash starts `d27d31ffcb286019`.
  This mode would start the original Apple `/sbin/launchd` as PID 1.
  There is no diagnostic parent and no fallback if the image is absent.
  **Keep v42 off the phone until the full file is in place and verified.**
  [The 16 GiB 20H392 copies](docs/bringup-plan.md#full-root-checks-on-2026-12-15)
  include the non-journaled `ios16-root-ro-test.img` used for this mode.
  The kernel checks a header pair and CRC. Verify the whole image separately.

## Next decision

1. Keep a known-good off-device BOOT backup and recovery access. The
   experimental local backup is not a stock restore. The TWRP installer
   replaces BOOT. Record both SHA-256 lines and photograph the full screen.
2. Read the [v41 stage table](docs/bringup-plan.md#v41-ios-loader-trial).
   Require 271 and 280 with PASS. Record 281–290 in screen order,
   including the text and any panic with PC/LR. The screen wraps.
   A successful 284 means dyld mapped, 285 reports the exec result,
   and 286 traces a BSD syscall under the new name. An independent
   [dyld test](tools/check_jackpotlte_dyld.py) reached mprotect in
   emulation. Neither observation establishes launchd service startup.
3. The [read-only survey](tools/check_jackpotlte_recovery.py) confirmed
   TWRP, SM-A530N, direct ext4 on p25 and 22.79 GiB available on December 17.
   `/data/a8ios16.img` was absent. Obtain approval before adding the
   16 GiB regular file. Preserve /data and its current filesystem.
   The mounted journal flag is expected in this snapshot. Boot requires
   a clean unmount. Never clear that flag on disk. Never write the raw
   image over USERDATA. See the [survey and stage table](docs/bringup-plan.md#v42-file-backed-ios-root).
4. Verify the cache and loader separately. Stage 298 can mean dyld mapped,
   299 reports exec, 300 identifies a BSD syscall and 303 gives a cache
   mapping result. No one of these confirms Apple service startup or UI.

## Code and evidence

- `tools/apply_jackpotlte_bootstrap.py` generates console tracing. Check
  the [linked ARM64 regression test](tools/check_jackpotlte_console.py)
  as well as the [simulated PID 1 tests](tools/check_jackpotlte_diag.py).
- `tools/jackpotlte_emmc.c` implements the read-only device. Probe mode 3
  keeps md0 as root, validates GPT and exposes only the first 4 KiB of BOOT.
  The v40 and v41 roots use the validated BOOT slice. [C tests](tools/check_jackpotlte_emmc.py)
  exercise the full slice and [ARM64 tests](tools/check_jackpotlte_root.py)
  exercise the linked root selector. Both simulate hardware.
- `tools/apply_jackpotlte_xnu.py` handles provider integration and root
  selection. For v40 and v41, `tools/mkpayload_jackpotlte.py` places the
  volume after the ADT. v42 carries only the kernel and ADT in its payload. [Rebuild and verify](docs/bringup-plan.md#v41-package-and-verification)
  before interpreting a new image.
- Preserve the staged image and USERDATA. No USERDATA write was authorized
  or performed. Keep firmware, images, TWRP backups, photos, EFS and device
  identifiers out of Git. Report CI builds, local tests, installer readbacks
  and phone observations separately.
- [Bring-up log](docs/bringup-plan.md) and [port map](docs/xnu-8796-port-map.md)
  cover earlier builds, CI setup and platform assumptions.
