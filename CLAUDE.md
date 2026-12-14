# Galaxy A8 iOS 16 handoff

## Start here on December 15, 2026

Target **Samsung Galaxy A8 2018 SM-A530N**, `jackpotlte`, Exynos 7885.
The goal is iOS 16.7.16 (20H392) userland with XNU 8796.141.3 using the
A5XELTE donor configuration and A8 overrides. December 31 is a target.
There is no confirmed Apple launchd, iOS service or SpringBoard execution.
The name `/sbin/launchd` in the 8 MiB test root refers to a static diagnostic.

- **Best demonstrated milestone.** IMG_0939 from the reported v34 trial shows
  the first console open, write and PID 1 heartbeat through stage 251.
  Stage 249 is absent. No BOOT readback hash was captured.
- **Latest phone result.** The user confirmed v37 for IMG_1129 and IMG_1130.
  Devfs mounted at 254. The first PID 1 console open then panicked after
  243. PC `0xfffffff007a776d8` and LR `0xfffffff0074a4060` match the linked
  run #65 kernel and the emulator reproduction. The photos do not settle
  the eMMC result. No v37 readback hash was supplied. Skip v37.
- **Current candidate.** [v38](docs/bringup-plan.md#v38-pid-1-console-fix)
  fixes the null length pointer in the ARM64 `copyinstr` trace and repeats
  the early probe result at PID 1. Source commit `ac4c436`, [CI #66](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49335240891).
  The build and 33 host cases passed. The [local ZIP and hashes](docs/bringup-plan.md#v38-package-and-hashes)
  are separate from the CI archive. Expect BOOT SHA-256 starting `c5592a5bad9c5ef2`.
  No v38 phone trial yet.

## Next decision

1. Keep a restorable off-device BOOT backup and recovery access. The
   experimental local backup is not a stock restore. The TWRP ZIP replaces
   BOOT. Record the installer's two SHA-256 lines and photograph the whole
   display. Markers can wrap, so read their labels in execution order.
2. Look for `244 v38`, a successful 245, then the repeated 265 or 266.
   A 266 label gives the setup error. The [hardware checklist](docs/bringup-plan.md#v38-hardware-check)
   separates setup, open, transfer and content failures. Require both
   269 `PID 1 BOOT 4K PASS` and 270 `PID 1 heartbeat resumed`.
3. After that baseline, test the small HFSX md0 fixture separately. The
   [16 GiB staged image](docs/bringup-plan.md#independent-read-only-check-on-2026-12-14)
   passed structural checks and read-only guest inspection. An offline
   journal check still warns. It cannot fit in BOOT or the 512 MiB window.
   Full-root storage and Apple launchd execution remain open.

## Code and evidence

- `tools/apply_jackpotlte_bootstrap.py` generates console tracing. Check
  the [linked ARM64 regression test](tools/check_jackpotlte_console.py)
  as well as the [simulated PID 1 tests](tools/check_jackpotlte_diag.py).
- `tools/jackpotlte_emmc.c` implements the read-only device. Probe mode 3
  keeps md0 as root, validates GPT and exposes only the first 4 KiB of BOOT.
  [Host tests](tools/check_jackpotlte_emmc.py) substitute synthetic sectors.
  See [test commands](docs/bringup-plan.md#v38-host-verification).
- `tools/apply_jackpotlte_xnu.py` handles provider integration and root
  selection. The diagnostic does not use the full eMMC root path.
- Preserve the staged image and USERDATA. No USERDATA write was authorized
  or performed. Keep firmware, images, TWRP backups, photos, EFS and device
  identifiers out of Git. Report CI builds, local tests, installer readbacks
  and phone observations separately.
- [Bring-up log](docs/bringup-plan.md) and [port map](docs/xnu-8796-port-map.md)
  cover earlier builds, CI setup and platform assumptions.
