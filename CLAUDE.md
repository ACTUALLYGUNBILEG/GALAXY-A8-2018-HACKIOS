# Galaxy A8 iOS 16 handoff

## December 31, 2026

The target is an iOS 16 lock screen on the SM-A530N (`jackpotlte`,
Exynos 7885). The last photographed result is v67. No photo has
established service startup or a SpringBoard frame.

### Current hardware result

**[v68 installed on the SM-A530N](docs/bringup-plan.md#v68-installation).** [Build #104](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52804186309) adds the [indexed startup disk](docs/bringup-plan.md#v68-indexed-startup-disk) and makes all 43 iOS 16.7.16 cache files available through the root filesystem. TWRP verified the 16 GiB image and wrote only BOOT. The independent 32 MiB readback matched. Recovery accepted the reboot. The screen result is pending. Capture 545, 501, 540–543, 546–554, 302–304 and the full panic if present. Service startup and the lock screen remain unverified.

**[v67 passed the first cache signature call](docs/bringup-plan.md#v67-device-result).** The A8 reported 16 KiB VM pages and a successful first signature request. PID 1 still aborted in dyld with no usable cache for libSystem. In a PC trace, the next request was a private read-execute mapping of the main cache header. v68 records the mapping result and keeps the normal XNU validation checks.

**[v66 reached the iOS 16 shared cache](docs/bringup-plan.md#v66-device-result).** The A8 passed all five dyld page checks, made its first system calls and read the cache header. Stage 501 reported a signature request error. With no usable cache, dyld aborted while resolving libSystem for launchd. The [PC test](docs/bringup-plan.md#v67-vm-page-size) found libSystem in the cache and reproduced a page-size mismatch in the kernel’s metadata validator.

**[v65 showed corruption before dyld's first instruction](docs/bringup-plan.md#v65-device-result).** All five page checks failed. In emulation an overlapping Samsung device tree reproduced three CRCs, all nine return offsets, the bad allocation arguments and the [v64 crash](docs/bringup-plan.md#v64-device-result).

**[v63 mapped dyld, then PID 1 died from SIGSEGV](docs/bringup-plan.md#v63-device-result).** On the SM-A530N, XNU successfully loaded the original iOS 16.7.16 executable and its dynamic linker. The console showed no first syscall from launchd before the panic. The [v64 trace](docs/bringup-plan.md#v64-pid-1-fault-trace) records addresses for the next test. SpringBoard and the lock screen remain unverified.

**[v59 passed full-frame readback on the SM-A530N](docs/bringup-plan.md#v59-device-result).** The A8 reported 479, 480 and 270. The static diagnostic also confirmed that the kernel has no registered Sandbox or AMFI policy.

Keep the [verified v59 BOOT files](docs/bringup-plan.md#v59-full-frame-and-policy-inventory) available for recovery.

### v58 hardware result

**[v58 passed panel discovery on the SM-A530N](docs/bringup-plan.md#v58-device-result).** Stages 471, 477 and 270 confirm row readback, an active A8Display match for IOMobileFramebuffer and the diagnostic heartbeat. Apple launchd, SpringBoard and lock-screen rendering remain unverified.

The A8 reported 471, 477 and 270. Keep the
[v57 readback](docs/bringup-plan.md#v57-installation) for rollback.
The [v58 loader trace](docs/bringup-plan.md#v58-loader-trace) reaches
an AMFI query in emulation. The [IOSurface test](docs/bringup-plan.md#v58-iosurface-test-on-the-pc)
validates metadata and a full frame on the PC only. The v58 test used the
static diagnostic and the secondary read-only image.

### v57 hardware result

**[v57 passed the A8 display row check](docs/bringup-plan.md#v57-device-result).** The SM-A530N reported 453, 471 and 270. The kernel started A8Display, transferred an unchanged row and verified the framebuffer bytes. There is no evidence of an iOS compositor or lock screen yet.

Use the [v57 installation record](docs/bringup-plan.md#v57-installation)
and keep `outputs/jackpotlte-v57-boot-32MiB-readback.img` for rollback.
The full partition SHA-256 starts `cad37254a046d720`.

### v56 hardware result

**[v56 passed the startup checks on the SM-A530N](docs/bringup-plan.md#v56-device-result).** The static PID 1 read SpringBoard through EOF, verified its CRC, completed Mach IPC and cleanup, confirmed the launchd path and resumed its heartbeat. The system shared region still returned `ENOMEM` and the kernel reported no registered Sandbox policy. Apple launchd and SpringBoard have yet to run.

[Build #92](docs/bringup-plan.md#v56-build-and-verification) used `3240bec`.
Keep `outputs/jackpotlte-v55-boot-32MiB-readback.img` for rollback.
The installed v56 full partition hash starts `7a43b063243ee081`.
The A8 reached 455, 459, 468 → 462, 466, 467, 445, 447, 453 and 270.
Stage 361 returned ENOMEM and 379 reported the missing Sandbox provider.

The [display dependency check](docs/bringup-plan.md#v56-display-and-launch-jobs-on-the-pc)
used the separate PC image. The phone keeps the older 530-job file.
Track the [system startup requirements](docs/bringup-plan.md#what-remains-for-system-startup)
and preserve the 16 GiB image. Use the A8 panel dimensions and the
existing DECON_F mapping. The donor A5 address is wrong for this phone.

### v55 hardware result

**[v55 reached stage 446 on the SM-A530N](docs/bringup-plan.md#v55-device-result).** The private cache checks passed. The A8 reported no registered Sandbox policy, 4 KiB kernel and 16 KiB user pages, successful TLS restoration and a working guarded allocation. Port cleanup failed before the path test. The static PID 1 resumed its heartbeat. Apple launchd and SpringBoard remain unverified.

[Run #91](docs/bringup-plan.md#v55-build-and-verification) built `b8031a7`.
Keep `outputs/jackpotlte-v55-boot-32MiB-readback.img` for rollback.
Its full digest starts `6ef1673c6e5911fb`. Stage 446 covers either right
and can obscure VM cleanup errors. Do not drop the final task-self send
right. Separate the policy inventory from what the static process can do.

The [PC catalog comparison](docs/bringup-plan.md#v55-launch-configuration-on-the-pc)
matched 537 files on the separate original-launch image. The phone
retains the old file and v55 still uses the project's static PID 1.

### Confirmed v54 baseline

**[v54 passed on the A8](docs/bringup-plan.md#v54-device-result).**
Keep `outputs/jackpotlte-v54-boot-32MiB-readback.img` for rollback.
The full v54 BOOT readback starts `9f5502b92472b19a`.
Use [build #90](docs/bringup-plan.md#v54-build-and-verification)
at `a3a598c` and the local ZIP
`outputs/jackpotlte-xnu-v54-iphoneos-private-cache-twrp.zip`.

IMG_1657 shows 359, 377, 361, 365–370 and 270. All 51 private mappings
survived close and passed the edge and segment checks. Both system
shared-region queries returned ENOMEM. No populated region was observed.

[The dyld trace](docs/bringup-plan.md#early-ios-16-dyld-trace)
reaches a Sandbox call on the **PC** using simulated replies. The
kernel contains the syscall handler. The v55 inventory found no
registered Sandbox provider at the time of the test. Also see
[the remaining root requirements](docs/bringup-plan.md#what-remains-for-system-startup).
Keep the original protection checks and the 16 GiB file intact.

### Confirmed v53 baseline

**[v53 passed on the SM-A530N](docs/bringup-plan.md#v53-device-result).**
IMG_1646 shows 355, 358, 356, 357, 359 and 270 after the display wrapped.
Keep `outputs/jackpotlte-v53-boot-32MiB-readback.img` for rollback.
The [full BOOT readback](docs/bringup-plan.md#v53-installation)
starts `0b50737f0d879e50` and matched again in recovery.

[v53](docs/bringup-plan.md#v53-cache-alignment-and-library-reads)
aligns cache mappings to 16 KiB and unmaps the returned base.
The [screen guide](docs/bringup-plan.md#v53-screen-guide) lists
**358** for main cache cleanup, **356** through member 28, **357**
for all 43 files, **359** for 38 library header pages and **270** for
the independent heartbeat. Capture any 339, 353, 360 or 400–444 line
in full, including the last successful stage.

[Build #89](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52054537289)
passed at `6451b4a`. Use [the verified package](docs/bringup-plan.md#v53-build-and-verification)
at `outputs/jackpotlte-xnu-v53-iphoneos-libraries-twrp.zip`.
The [PC checks](docs/bringup-plan.md#v53-host-checks) exercised the
compiled XNU munmap path at two page sizes and the page slide routine
on 246 pages. The phone reads and compares file contents.
Shared-region setup and Apple launchd execution remain unverified.

### v52 diagnosis

**v52 failed on the main cache.** [IMG_1636](docs/bringup-plan.md#v52-device-result) shows 355, 400 (munmap) and 270. The earlier read and dyld checks passed. The original PC emulator missed the file offset inside a 16 KiB user map. With that behavior it reproduced the device sequence on the second sample.

[v52 installation](docs/bringup-plan.md#v52-installation) used
[build #87](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/51971246257).
The BOOT image SHA-256 starts `45502d9eca500df5` and the full
partition SHA-256 starts `c0f42468133ec8d5`. The local ZIP is
`outputs/jackpotlte-xnu-v52-iphoneos-cache-twrp.zip`.
Its [PC tests](docs/bringup-plan.md#v52-build-and-verification)
covered 43 files and 102 sample pages. The [screen guide](docs/bringup-plan.md#v52-screen-guide)
explains 354–357 and errors 400–443. Stage 270 is independent.
Keep the project’s static PID 1 on md0 and the iOS files read-only.
Shared-region startup requires separate root and platform work.
See [what remains](docs/bringup-plan.md#what-remains-for-system-startup).

### Confirmed v51 baseline

[v51 installation](docs/bringup-plan.md#v51-installation) used
[build #86](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/51935195472).
The full BOOT readback starts with `08228abd9ee33895`. [IMG_1628](docs/bringup-plan.md#v51-device-result)
shows 348, 349, 350, 351, 352 and 270 on the A8. Use the confirmed
v51 BOOT backup at `outputs/jackpotlte-v51-boot-32MiB-readback.img`
for rollback. The v50 fallback is
`outputs/jackpotlte-v50-boot-32MiB-readback.img` with SHA-256
`4b2b94f9bc34ba249771e8dad2d96287f31fa45d5aa167a8aa737d0de8edf033`.

[v51 stage guide](docs/bringup-plan.md#v51-pid-1-reads-and-dyld-mapping).
PID 1 on md0 reads launchd, then compares the dyld read stream with a
read-only mapping. Look for **348, 349, 350, 351, 352 and 270**. On
failure record the full 339 or 353 line, the preceding stage and any
panic. A stop after 351 puts the first mapping accesses in scope.
The probe keeps a8hx mounted after the kernel checks.

[v50 passed on the A8](docs/bringup-plan.md#v50-device-result).
The iPhoneOS kernel mounted a8hx, rejected the wrong case, read all
541,600 launchd bytes, checked three UBC pages and EOF, closed the file
and unmounted. The photos show both 338 and 270. This was a kernel
read before the diagnostic started. v51 adds userspace access.
Keep v50 as a second fallback after v51.

The owner reported **320 HFSX four files PASS and 270 heartbeat** on
[v46](docs/bringup-plan.md#v46-device-result-and-restore) before the wipe.
That establishes that the iPhoneOS kernel read the four expected files
and the static diagnostic continued. The 16 GiB test image was restored
and hashed again on December 23. Use the new layout and BOOT readback.

[v47 passed on the phone](docs/bringup-plan.md#v47-device-result).
IMG_1446 shows 254, 322–327 and 328. IMG_1445 repeats 320 and 328,
then shows 271, 269 and 270. XNU exercised private vnodes for
`sbin/launchd` with sector, page, short-read and EOF checks.

[v48 panicked after 264](docs/bringup-plan.md#v48-device-result).
The catalog passed at 320. The early hard link could overflow the
devfs event log before any devfs mount. The simulator missed that
failure. The v47 backup also predates that panic.

[v49 device result](docs/bringup-plan.md#v49-device-result) on December 26
confirmed 254, 320, 328 and 270. The phone reached 340 then 339
(`v49 devfs lookup failed`) before 341 or 330. Its complete BOOT backup
starts `521b67b40fd736fb`. MockFS only resolves LOOKUP for dev. The linked
regression test reproduced ENOENT for CREATE.
The mounted file is data only. Apple services remain unverified.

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

### v45.1 working baseline

Use [#79](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50443288221),
commit `1a3be79`. The local ZIP SHA-256 starts `5da41cae92b837bd`.
The BOOT readback for the 16,674,832-byte image should start
`ccce35535e2ca05b`. The console still identifies the kernel as v45.

**Do not install the original #78 package** (BOOT `dafc35d2b4cedec6…`).
Its stage 271 test used open, which MockFS rejects even for existing
files. Use the corrected v45.1 diagnostic with access(F_OK). The
[verification notes](docs/bringup-plan.md#v45-package-and-host-verification)
explain the regression. IMG_1282 continues in IMG_1281. After one ENOENT
the second execution returned zero at 310, 311 and 312. The phone passed
271 and 269, then showed 270. The early v44 labels are inherited.

- Start with [v45 build and acceptance checks](docs/bringup-plan.md#v45-iphoneos-build).
  Use the matching kernel, build log and `jackpotlte-diag.mach` from the
  same successful run. Keep one CPU, 4 KiB kernel pages and the 512 MiB window.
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

- [v48 installation](docs/bringup-plan.md#v48-installation) used #82
  at `74ae7a1`. Panicked before 265. Do not use for recovery.
  The BOOT image SHA-256 starts `93c28e3573f97e24`. The full
  partition backup `outputs/jackpotlte-v48-boot-32MiB-readback.img`
  starts `b76aa7ccf6ad6541`. Retain v47 as an additional fallback behind v50.
  The [build and test record](docs/bringup-plan.md#v48-build-and-verification)
  separates simulator results from device observations.

- [Build #81 and installation](docs/bringup-plan.md#v47-build-and-installation)
  used kernel source `6550666` and the same static PID 1 as #80. The
  v47 BOOT image SHA-256 starts with `b55e4627ac74015f`. The restored v46
  and v47 partition backups are `outputs/jackpotlte-v46-restored-boot-32MiB-readback.img`
  and `outputs/jackpotlte-v47-boot-32MiB-readback.img`. Use the December 23
  full hashes when comparing them. The pre-restore backup has a different tail.

- The full verified v45.1 readback is
  `outputs/jackpotlte-v45.1-confirmed-boot-32MiB-readback.img`
  (SHA-256 `fbe1cbe106a53176e48c0c6c2588f54d64596c814ef362d9e68043726574794c`).
  Keep this working iPhoneOS diagnostic and the older v41 backup.
- **The existing 16 GiB test copy has a modified launch cache.** The
  [read-only comparison](docs/bringup-plan.md#launch-configuration-comparison)
  found two omitted jobs and seven changed entries relative to OS.dmg.
  v46 through v55 inspect its catalog during the md0 test. These
  diagnostics do not use the launch configuration.
- **PC only.** `ios16-root-original-launch.img` (SHA-256
  `49ec179382565256769f6d07d017dab006fbb64eaf2309f6eeb195684effbb0b`)
  restores the original cache on a separate copy. All 537 compared
  files match the staging archive. The filesystem passed read-only
  checks. This is a reference for comparison, with no boot or trust
  result. The existing file-root installer expects the old image digest.
- The [program check](docs/bringup-plan.md#launch-job-executables) matched
  520 available binaries. Four paths were absent on both sides and
  fusiond had one required import outside the cache. The [native APFS
  reference](docs/bringup-plan.md#native-apfs-reference) has no snapshots
  and no sealed-volume flag on the base OS volume. Leave both PC images
  off the phone.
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
  The file-root and v46 through v53 installers verify the file.
  The v45 control does not use it.
- Keep firmware, images, Apple binaries, backups, photos and device
  identifiers outside Git. Do not reinstall v44. Confirm owner
  authorization for BOOT tests and retain working TWRP.
