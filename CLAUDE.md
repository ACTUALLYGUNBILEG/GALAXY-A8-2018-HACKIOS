# Galaxy A8 iOS 16 handoff

## December 18, 2026

The SM-A530N (`jackpotlte`, Exynos 7885) mounted the full iPhone X
20H392 HFSX copy from eMMC. **v44 panicked while executing launchd.**
The current task is to build XNU 8796.141.3 for iPhoneOS and check
whether PID 1 reaches its first BSD syscall. December 31 is a target.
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

### Next test

- [v45 build and acceptance checks](docs/bringup-plan.md#v45-iphoneos-build)
  use Xcode 16.4 on the macOS runner, A5XELTE machine config, plain arm64
  Cortex-A53 and the iPhoneOS deployment target. Retain one CPU, 4 KiB
  pages, the 512 MiB window and v44 root inputs for comparison.
- Validate the kernel and build.log with
  [check_jackpotlte_target.py](tools/check_jackpotlte_target.py) and the
  BOOT with [check_jackpotlte_file_boot.py](tools/check_jackpotlte_file_boot.py)
  using `--ram --exec-trace --ios-target`. The instruction offsets in
  [check_jackpotlte_ci71.py](tools/check_jackpotlte_ci71.py) are specific
  to the exact listed kernels. A clean build or simulated result cannot
  confirm a phone boot.
- Record stage 313, then the 297/298 attempt and 310, 311, 312 and
  299 results. Capture 300 (first observed PID 1 BSD syscall), 301–303
  (cache), 304 (abort), 306–307 (RAM writes) and 308–309 (remount) if
  present. Photograph the wrapped display including the entire panic.
  A dyld syscall alone cannot establish launchd service startup.
- [The Qualcomm reference](https://github.com/oosexgang/hakios-xnu-kernel)
  reports different SoCs and XNU 12377. Its status is separate from A8
  hardware evidence. See the [port map](docs/xnu-8796-port-map.md).

### Storage and recovery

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
  The installer verifies the file again before writing only BOOT.
- Keep firmware, images, Apple binaries, backups, photos and device
  identifiers outside Git. Do not reinstall v44. Each new BOOT write
  needs the owner's approval for that build. Retain working TWRP.
