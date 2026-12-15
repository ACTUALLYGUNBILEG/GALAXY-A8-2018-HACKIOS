# Galaxy A8 iOS 16 handoff

## Start here on December 15, 2026

Target **Samsung Galaxy A8 2018 SM-A530N**, `jackpotlte`, Exynos 7885.
The goal is iOS 16.7.16 (20H392) userland with XNU 8796.141.3 using the
A5XELTE donor configuration and A8 overrides. December 31 is a target.
There is no confirmed Apple launchd, iOS service or SpringBoard execution.
The name `/sbin/launchd` in the 8 MiB test root refers to a static diagnostic.

- **Phone baseline.** [v39](docs/bringup-plan.md#v39-device-result) passed.
  IMG_1149 shows v39 at 261, both primary GPT CRC checks and a 32 MiB
  BOOT. IMG_1148 shows v39 at 244, a heartbeat at 251, HFSX case pass
  at 271, the BOOT read at 267–269 and resumed heartbeat at 270. The
  tester reports reliability. No measured uptime, boot count or installer
  readback was supplied. Keep v39 as the md0 control. Avoid v37, which
  has a [reproduced console panic](docs/bringup-plan.md#v37-read-only-boot-header-diagnostic).
- **Ready for a phone test.** [v40](docs/bringup-plan.md#v40-emmc-root-trial)
  uses `rd=a8hfsx`. The plan is to mount a fixed read-only 8 MiB slice
  at BOOT + 16 MiB and start the static PID 1 from it. No md0 fallback.
  [CI #68](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49458667625)
  built the kernel and `jackpotlte-emmc-init.mach` at `3fc0f49`.
  The [verified local package](docs/bringup-plan.md#v40-package-and-verification)
  is `outputs/jackpotlte-xnu-v40-emmc-root-twrp.zip`. Its BOOT hash
  starts `a1ad5f4d34fa5bca`. The ordinary CI disk uses a different PID 1.
  No v40 device result yet.
- **Full image, host only.** [The 16 GiB 20H392 copies](docs/bringup-plan.md#full-root-checks-on-2026-12-15)
  resolve the root folder count issue without modifying the original.
  The non-journaled copy passed both offline checker builds and the
  simulated storage path at 512 and 4096 byte block sizes. It cannot fit
  in BOOT or the current 512 MiB memory window.

## Next decision

1. Keep a known-good off-device BOOT backup and recovery access. The
   experimental local backup is not a stock restore. The TWRP installer
   replaces BOOT. Record both SHA-256 lines and photograph the full screen.
2. Check the [v40 stage table](docs/bringup-plan.md#v40-emmc-root-trial).
   Root selection (275) and first read (278) precede mount success (189).
   After console open (244–245), require 271 `v40 HFSX CASE PASS`,
   280 `PID 1 root file 4K PASS` and 270 `PID 1 heartbeat resumed`.
   The screen wraps and 270 can follow a failed test. Record exact
   messages, especially 274, 276, 279 and any panic with PC and LR.
3. After a pass, confirm exact storage geometry before planning a full
   root. The host simulation assumed 16 GiB. A larger block device
   places its end beyond the alternate HFSX header. Keep deployment
   separate from geometry checks and preserve USERDATA. A full-root
   mount, Apple launchd startup and SpringBoard are distinct milestones.

## Code and evidence

- `tools/apply_jackpotlte_bootstrap.py` generates console tracing. Check
  the [linked ARM64 regression test](tools/check_jackpotlte_console.py)
  as well as the [simulated PID 1 tests](tools/check_jackpotlte_diag.py).
- `tools/jackpotlte_emmc.c` implements the read-only device. Probe mode 3
  keeps md0 as root, validates GPT and exposes only the first 4 KiB of BOOT.
  The v40 root instead uses the validated BOOT slice. [C tests](tools/check_jackpotlte_emmc.py)
  exercise the full slice and [ARM64 tests](tools/check_jackpotlte_root.py)
  exercise the linked root selector. Both simulate hardware.
- `tools/apply_jackpotlte_xnu.py` handles provider integration and root
  selection. `tools/mkpayload_jackpotlte.py` places the volume after the
  ADT, outside the loader's segment table. [Rebuild and verify](docs/bringup-plan.md#v40-package-and-verification)
  before interpreting a new image.
- Preserve the staged image and USERDATA. No USERDATA write was authorized
  or performed. Keep firmware, images, TWRP backups, photos, EFS and device
  identifiers out of Git. Report CI builds, local tests, installer readbacks
  and phone observations separately.
- [Bring-up log](docs/bringup-plan.md) and [port map](docs/xnu-8796-port-map.md)
  cover earlier builds, CI setup and platform assumptions.
