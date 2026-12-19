# Galaxy A8 iOS 16 handoff

## December 19, 2026

The SM-A530N (`jackpotlte`, Exynos 7885) mounted the full iPhone X
20H392 HFSX copy from eMMC. **v44 panicked while executing launchd.**
[Build #79](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50443288221)
linked iPhoneOS-targeted XNU 8796.141.3. The local v45.1 package pairs it
with the project's static PID 1 on MockFS. It cannot mount the HFSX copy.
December 31 is a target.
There is no device evidence of Apple services or SpringBoard running.

### Read the evidence first

1. [v44 trace, hashes and reproduction](docs/bringup-plan.md#v44-full-root-exec-trace).
   IMG_1243 continues into IMG_1242. Stage 305 allocated a RAM overlay,
   296 selected the volatile root, 278 and 189 confirmed read and mount,
   and 254 confirmed devfs. One ENOENT is consistent with the DEVELOPMENT
   launchd search order. The next attempt mapped dyld (298), returned
   zero at 310 and panicked before 311. The v42 and v43 strings are
   inherited. Stage numbers wrap and are not chronological.
2. The panic was `unexpected SIGKILL of launchd (CS_KILLED)`, namespace
   9, code 0xe. XNU defines that pair as `EXEC_EXIT_REASON_WRONG_PLATFORM`.
   Build #73's compiler log and kernel LC_BUILD_VERSION both say macOS
   15.5. The original launchd, dyld and SpringBoard in the HFSX file
   target iOS 16.7. See the [source references](docs/bringup-plan.md#reading-the-photos).
   Do not diagnose a signature failure from CS_KILLED alone.
3. [v41](docs/bringup-plan.md#v41-device-result) is the recovery baseline.
   A static diagnostic PID 1 on an 8 MiB BOOT slice passed 271 and 280.
   Its child mapped dyld, returned EACCES, and was signaled and reaped.
   The parent kept running. That test has no panic reason or shared cache.

### v45.1 diagnostic

Use [#79](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50443288221),
commit `1a3be79`. The local ZIP SHA-256 starts `5da41cae92b837bd`.
The BOOT readback for the 16,674,832-byte image should start
`ccce35535e2ca05b`. The console still identifies the kernel as v45.

**Do not install the original #78 package** (BOOT `dafc35d2b4cedec6…`).
Its stage 271 test used open, which MockFS rejects even for existing
files. Use the corrected v45.1 diagnostic with access(F_OK). The
[verification notes](docs/bringup-plan.md#v45-package-and-host-verification)
explain the regression. Device execution remains unconfirmed.

- Start with [v45 build and acceptance checks](docs/bringup-plan.md#v45-iphoneos-build).
  Use the matching kernel, build log and `jackpotlte-diag.mach` from the
  same successful run. Keep one CPU, 4 KiB pages and the 512 MiB window.
  MockFS exposes the raw diagnostic as `/sbin/launchd`. The HFS+ archive
  and eMMC diagnostic in CI are comparison files only.
- Use [the target check](tools/check_jackpotlte_target.py) and
  [package verification](tools/check_jackpotlte_package.py) with `--mockfs`.
  Old file-root commands and fixed offsets from CI #71 do not apply.
  Keep the upstream UBC, shared-region and root authentication checks.
- Look for 313 with **md0 control**, a zero activation at 310, 311 and
  312 returning zero, 251 heartbeat, 271 MockFS lookup PASS, 269 BOOT 4K
  PASS and 270 heartbeat resuming. Record the exact last messages and any
  panic. A successful control establishes XNU plus our own test process.
- A separate full-root build needs an iPhoneOS-compatible filesystem with
  the required protection and authentication services. Only then look for
  297–298, 299 success, 300 first Apple PID 1 syscall, 301–303 cache,
  304 abort, 306–307 RAM writes and 308–309 remount. A dyld syscall alone
  cannot establish launchd service startup.
- [The Qualcomm reference](https://github.com/oosexgang/hakios-xnu-kernel)
  reports different SoCs and XNU 12377. Its status is separate from A8
  hardware evidence. See the [port map](docs/xnu-8796-port-map.md).

### Storage and recovery

- **The existing 16 GiB test copy has a modified launch cache.** The
  [read-only comparison](docs/bringup-plan.md#launch-configuration-comparison)
  found two omitted jobs and seven changed entries relative to OS.dmg.
  Preserve this copy as v44 evidence. The md0 test does not read it.
- **PC only.** `ios16-root-original-launch.img` (SHA-256
  `49ec179382565256769f6d07d017dab006fbb64eaf2309f6eeb195684effbb0b`)
  restores the original cache on a separate copy. All 537 compared
  files match the staging archive. The filesystem passed read-only
  checks. This is a reference for comparison, with no boot or trust
  result. The existing file-root installer expects the old image digest.
- The v44 BOOT and staged image were independently rehashed in TWRP
  after the panic. Preserve the off-device 32 MiB
  `outputs/jackpotlte-v41-confirmed-boot-32MiB-readback.img`
  (SHA-256 `31e281aab2d96e84f65a19caf8c1f90c782d1afb09dec9f7a55704a2e39b45ca`).
  It restores the v41 diagnostic. Stock recovery is a separate issue.
- Keep the existing root-owned mode 0400 file `/data/a8ios16.img`,
  exactly 17,179,869,184 bytes. The [v42 reader](docs/bringup-plan.md#v42-file-backed-ios-root)
  requires clean direct ext4 on p25. Never overwrite p25, clear journal
  flags, format /data, or delete the staged image as a troubleshooting step.
  The [v43 overlay](docs/bringup-plan.md#v43-volatile-ios-root) holds up
  to 16 MiB of changes in RAM. No device remount or write is confirmed.
- [Recovery verification](tools/check_jackpotlte_recovery.py) with
  `--verify` checks the complete file. [Layout verification](tools/check_jackpotlte_layout.py)
  samples the map with the linked kernel on the PC. Its default mode
  models unmount in memory. `--unmounted` requires real clean metadata.
  Only the file-root installer checks that file. The v45 control does
  not use it.
- Keep firmware, images, Apple binaries, backups, photos and device
  identifiers outside Git. Do not reinstall v44. Each new BOOT write
  needs the owner's approval for that build. Retain working TWRP.
