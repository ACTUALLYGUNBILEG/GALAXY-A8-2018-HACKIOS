# Galaxy A8 iOS 16 handoff

## Start here on December 15, 2026

Target **Samsung Galaxy A8 2018 SM-A530N**, `jackpotlte`, Exynos 7885.
The goal is iOS 16.7.16 (20H392) userland with XNU 8796.141.3 using the
A5XELTE donor configuration and A8 overrides. December 31 is a target.
There is no confirmed Apple launchd, iOS service or SpringBoard execution.
The name `/sbin/launchd` in the 8 MiB test root refers to a static diagnostic.

- **Phone baseline.** IMG_1146 and IMG_1145 show [v38](docs/bringup-plan.md#v39-hfsx-lookup-test)
  at 261 and 244. The kernel validated both primary GPT CRCs, found a
  32 MiB BOOT, mounted md0 and exposed the bounded read-only device.
  PID 1 checked selected fields in the first 4096 bytes (269) and wrote
  another heartbeat (270). No installer readback or long uptime evidence.
  [v37](docs/bringup-plan.md#v37-read-only-boot-header-diagnostic) is retired
  after the reproduced console panic. Keep v38 as the comparison build.
- **Next phone test.** [v39](docs/bringup-plan.md#v39-hfsx-lookup-test)
  runs the diagnostic on a case-sensitive 8 MiB HFSX disk. Source
  `0d4b59f`, [CI #67](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49454598693).
  CI also ships an HFS+ control. Use the local HFSX package for this trial.
  [Package and test evidence](docs/bringup-plan.md#v39-package-and-verification)
  includes both TWRP readback lines. BOOT SHA-256 starts `da6c90331dd4934f`.
  No v39 hardware result yet.
- **Full image, host only.** [The 16 GiB 20H392 copies](docs/bringup-plan.md#full-root-checks-on-2026-12-15)
  resolve the root folder count issue without modifying the original.
  The non-journaled copy passed both offline checker builds and the
  simulated storage path at 512 and 4096 byte block sizes. It cannot fit
  in BOOT or the current 512 MiB memory window.

## Next decision

1. Keep a known-good off-device BOOT backup and recovery access. The
   experimental local backup is not a stock restore. The TWRP installer
   replaces BOOT. Record both SHA-256 lines and photograph the full screen.
2. Check the v39 label at 244 and read the wrapped display in execution
   order. After the first heartbeat at 251, look for 271 `v39 HFSX CASE PASS`,
   then 269 and 270. The [decision table](docs/bringup-plan.md#v39-hfsx-lookup-test)
   covers failures. A successful BOOT read alone cannot establish case
   sensitivity. Preserve any panic footer with PC and LR.
3. If all three pass, investigate a read-only root of the correct size.
   The host GPT simulation assumed an exact 16 GiB partition. Confirm
   real geometry and alternate-header placement before a device test.
   A full-root mount and Apple launchd execution are independent goals.
   Keep any deployment decision separate from the diagnostic.

## Code and evidence

- `tools/apply_jackpotlte_bootstrap.py` generates console tracing. Check
  the [linked ARM64 regression test](tools/check_jackpotlte_console.py)
  as well as the [simulated PID 1 tests](tools/check_jackpotlte_diag.py).
- `tools/jackpotlte_emmc.c` implements the read-only device. Probe mode 3
  keeps md0 as root, validates GPT and exposes only the first 4 KiB of BOOT.
  [Host tests](tools/check_jackpotlte_emmc.py) substitute synthetic sectors.
  See [test commands](docs/bringup-plan.md#v39-package-and-verification).
- `tools/apply_jackpotlte_xnu.py` handles provider integration and root
  selection. The diagnostic does not use the full eMMC root path.
- Preserve the staged image and USERDATA. No USERDATA write was authorized
  or performed. Keep firmware, images, TWRP backups, photos, EFS and device
  identifiers out of Git. Report CI builds, local tests, installer readbacks
  and phone observations separately.
- [Bring-up log](docs/bringup-plan.md) and [port map](docs/xnu-8796-port-map.md)
  cover earlier builds, CI setup and platform assumptions.
