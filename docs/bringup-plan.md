# SM-A530N bring-up plan

Start with [v69 device result](#v69-device-result), [v69 installation](#v69-installation), [v69 cache identity](#v69-cache-identity), [v68 device result](#v68-device-result), [v68 indexed startup disk](#v68-indexed-startup-disk), [v67 VM page size](#v67-vm-page-size), [v66 device result](#v66-device-result), [v66 Samsung FDT gap](#v66-samsung-fdt-gap), [v65 device result](#v65-device-result), [v65 dyld fixup pages](#v65-dyld-fixup-pages), [v64 device result](#v64-device-result), [v64 PID 1 fault trace](#v64-pid-1-fault-trace), [v63 device result](#v63-device-result), [v63 installation](#v63-installation), [v63 cache reads](#v63-cache-reads), [v62 cache lookup](#v62-cache-lookup), [v61 filesystem statistics](#v61-filesystem-statistics), the [v60 loader trial](#v60-loader-trial), [v59 device result](#v59-device-result), [Ignition trace](#v59-ignition-trace-on-the-pc), [v58 device result](#v58-device-result), [v58 installation](#v58-installation), [v58 screen guide](#v58-screen-guide), [v58 panel queries](#v58-panel-queries), [IOSurface test](#v58-iosurface-test-on-the-pc), [v58 loader trace](#v58-loader-trace), [v57 device result](#v57-device-result), [v57 installation](#v57-installation), [v57 screen guide](#v57-screen-guide), [v57 display service](#v57-a8-display-service), [v56 device result](#v56-device-result), [v56 screen guide](#v56-screen-guide), [v56 installation](#v56-installation), [display and launch jobs](#v56-display-and-launch-jobs-on-the-pc), [v55 hardware result](#v55-device-result), [v55 screen guide](#v55-screen-guide), [v55 installation](#v55-installation), [v55 build](#v55-build-and-verification), [v54 hardware result](#v54-device-result), [v54 screen guide](#v54-screen-guide), [v54 installation](#v54-installation), [PC dyld trace](#early-ios-16-dyld-trace), [v53 device result](#v53-device-result), [v53 screen guide](#v53-screen-guide), [v53 host checks](#v53-host-checks), [v52 device result](#v52-device-result), [v52 runtime cache survey](#v52-runtime-cache-survey), the [v51 phone result](#v51-device-result), [v51 userspace reads](#v51-pid-1-reads-and-dyld-mapping), the [v50 phone result](#v50-device-result), [v50 paging](#v50-devfs-and-unified-buffer-cache), the [v49 phone result](#v49-device-result), [v48 panic](#v48-device-result), [v47 phone result](#v47-device-result), [v46 catalog probe](#v46-read-only-hfsx-catalog-probe), [v45.1 phone result](#v451-device-result) and [v44 launchd panic](#v44-full-root-exec-trace). The [v42 storage design](#v42-file-backed-ios-root) and [v43 RAM overlay](#v43-volatile-ios-root) explain the full-root path. Earlier sections record historical trials.

## Scope and confidence

Target only the **Samsung Galaxy A8 (2018), SM-A530N**. The upstream Linux board file is for the SM-A530F and uses the compatible strings `samsung,jackpotlte` and `samsung,exynos7885`. A public LineageOS device tree explicitly describes the SM-A530N as `jackpotlte`. This makes `jackpotlte` a good working codename, but does not prove that every F variant device-tree value applies to the Korean N variant.

The Korean `jackpotlte_kor_07` Samsung kernel device tree describes eight CPUs: six Cortex-A53 cores and two Cortex-A73 cores, exposed through PSCI. Its MPIDRs are `0x100`–`0x103`, `0x200`–`0x201`, `0x0`, and `0x1`; the probe records the booting core instead of assuming which one starts. The same source identifies eMMC, a 32 MiB BOOT image, an S6E3FA7 1080×2220 MIPI command-mode panel, DECON_F at `0x14860000`, and a 20 MiB framebuffer handover range at `0xEC000000`. Confirm these values against the live SM-A530N handoff before using them for XNU.

## Milestones

### 0. Build the handoff probe — live boot confirmed

- Build `shim/jackpotlte/probe.Image`, a freestanding AArch64 image that captures EL, SCTLR, MIDR, MPIDR, CPU feature registers, timer values, and the FDT pointer.
- Draw the captured values into the framebuffer handover region and request one DECON update using the Exynos 7885 register definitions.
- The probe was flashed and reached its diagnostic screen. It does not write storage or alter PMU reset state; it waits forever after drawing, so a forced restart is needed to leave it.
- The supplied BOOT image's rev07 DTB identifies the Korean JACKPOTLTE board and Exynos 7885. The 256-byte Samsung OEM signature was removed when creating the unsigned candidate. Its packed header, ramdisk, and DTBH were read back successfully.
- The live handoff values are recorded below. The probe confirms a usable display path and the user has returned to TWRP after restarting. It does not confirm XNU execution or interrupt delivery.
- Probe v2 added a bounded parser for FDT RAM banks, ran on-device, and returned to TWRP. It reported three live banks; the third is twice the size listed in the packaged rev07 DTB.
- Probe v3 added FDT reservation-map and `/reserved-memory` parsing, but boot-looped on-device. The user can still enter TWRP. Withdraw v3 until the failure is diagnosed; return to v2 or restore the saved BOOT image first.
- Probe v3.1 replaces the struct copy that pulled in a 130 KB compiler-runtime expansion and adds a pre-parse framebuffer checkpoint. Its 18 KB image uses the same ramdisk and DTBH as v2; it has now completed FDT parsing on-device and displayed 11 reservation ranges.

### 1. Establish a device evidence bundle

- Record the exact model, Android build, bootloader version/state, and storage layout.
- Save and verify full partition backups before any write; keep them outside this repository.
- Capture the live device tree, boot image metadata, kernel command line, framebuffer handoff, and relevant Samsung kernel source release.
- Identify which A530N components differ from A530F (board revision, panel/touch, modem, partition map, boot-image format, and secure-boot policy).
- Keep serial numbers, EFS, calibration data, and other device-unique material private.

### 2. Complete the loader and recovery measurements

- The user reports TWRP 3.7.1_12 is available. BOOT is `/dev/block/mmcblk0p12`, 33,554,432 bytes. A read-only readback from an earlier session is saved at `outputs/jackpotlte-current-boot-twrp.img` with SHA-256 `3FA84CA087577CD0BE001F38694BEDCA6412B3AA1964B2BAD172FF3CCEC45E17`.
- The readback is an experimental BOOT state. The separately supplied `boot.img` has byte-identical ramdisk and DTBH data, while its kernel differs because the readback contains a probe. This strongly ties it to the installed BOOT, though the exact firmware build is unknown. The latest host ADB check found no attached device. The user confirms a TWRP BOOT backup was completed to microSD or USB OTG before the first XNU candidate; it restores the previous experimental state, not stock firmware.
- Compare the captured live reservation list with the packaged tree, then identify a persistent log route.
- BOOT size is confirmed at 32 MiB; the bootloader accepted and executed the unsigned probe. Formal unlock state still needs documentation.
- Do not invent partition numbers from the S8 or A5 projects.

### 3. Boot a single XNU core

- Start from a 4 KiB-capable arm64 XNU configuration, then add an A8-specific machine configuration.
- The initial ADT exists at `outputs/jackpotlte-entry.adt`; `tools/apply_jackpotlte_xnu.py` applies the first A8 overrides to the prepared A5XELTE-derived XNU tree. This remains donor-config plumbing, not a finished `jackpotlte` machine config.
- XNU 8796.141.3 links to a Mach-O kernel in the WSL environment, but HakiOS exits with post-link symbol-set/export checker errors. Candidate v1 at `outputs/jackpotlte-xnu-8796.141.3-entry-candidate.img` was flashed and boot-looped at the Samsung logo. Offline inspection found its unnecessary compiler-runtime import, a likely but unproven cause.
- Candidate v2 at `outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v2.img` reached all five early XNU markers, including `arm_init_jump`, then stayed at the Samsung splash. Candidate v3 clears the provisional 512 MiB XNU window, explicitly selects SP_EL1, and adds loader exception reporting; its photo shows `HANDOFF TO XNU`, but no XNU C-stage output. Candidate v4 at `outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v4-fbfix.img` passed the Samsung splash and stopped at a black screen with one fixed bright pixel. Source review found the A8 console disabled at stage 7 and the donor final-framebuffer map excluded by the `A5XELTE` guard.
- Candidate v5 at `outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v5-persistent-fb.img` contains aliases for the 20 MiB framebuffer and DECON window through final TTBR1. On-device it reached stage 7 and panicked at `arm_vm_init.c:1857`: the chosen alias lies below `gVirtBase`, so the root L1 entry had not been created by the existing `init_ptpages(gVirtBase, ...)` call.
- Candidate v6 at `outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v6-l1-fb.img` calls `init_ptpages` for the alias's L1 span before validating/filling its L2 entries. The user reports that it reached XNU stage 20, `kprintf startup complete`, confirming early VM setup and console initialization. This is a kernel milestone, not a completed startup or iOS boot.
- Candidate v7 at `outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v7-bootstrap-diag.img` reached stage 33 (`kernel_bootstrap entered`); the user's photo shows stages 20–33 and no panic text.
- Candidate v8 at `outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v8-bootstrap-vm-diag.img` is 15,398,928 bytes with SHA-256 `6125C43515FA5E2CE08FEB00FEFA65FEE52F2C85CF52994F5353D1A449D7F90F`. It adds markers around page-bucket allocation, `pmap_startup`, and VM bootstrap return; later markers continue through stage 70. Package inspection confirms a valid A530N DTBH and a size below the 32 MiB BOOT partition limit. The file is copied to `F:\jackpotlte-xnu-v8-bootstrap-vm-diag.img`.
- The latest v8 photo shows stage 42, `vm page bucket locks initialized`. The next operation is `pmap_startup`; the photo alone does not show whether the phone is still working or has stalled.
- Candidate v9 at `outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v9-bootstrap-pmap-diag.img` is 15,398,928 bytes with SHA-256 `DDD5103DDAEF6DE44461D08751284840EFC336CBAA3E7DDC38B45A2D9A5404B2`. It inserts stages 43–54 around page sizing, vm_pages allocation, frame initialization, free-list release, and pmap return, then shifts later VM/startup markers through stage 82. Package inspection confirms five Exynos 7885 DTBH entries and the 32 MiB BOOT limit. It is copied to `F:\jackpotlte-xnu-v9-bootstrap-pmap-diag.img`.
- The v9 Mach-O contains the new markers. The WSL build log still reports HakiOS's donor IORPC export-check errors after linking; the diagnostic build also disables `SWEET_HFS` because the donor integration expects macOS target headers. V9 remains a kernel diagnostic, not a usable filesystem or iOS install.
- The v9 on-device photos show stages 68–79, then `Kernel data abort` at PC `0xfffffff0078f86c4` with FAR `0x28`. Symbolication maps the PC to `SHA1Init`, called from `IOPlatformExpertDevice::generatePlatformUUID` during IOKit startup. The SHA-1 wrapper reads `g_crypto_funcs->ccsha1_di` at offset `0x28`; the diagnostic kernel has no crypto provider registered at this point, so that table is null.
- Candidate v10 at `outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v10-crypto-uuid-guard.img` guards the optional UUID derivation on `crypto_init`. It is 15,398,928 bytes with SHA-256 `9AC86C6A9F420BD913E1CB9A33A90021393B041F6C2597BE23F00946948918E8`, passes offline BOOT/DTBH/partition-size inspection, and is copied to `F:\jackpotlte-xnu-v10-crypto-uuid-guard.img`. Its build emitted a Mach-O, but the WSL wrapper still exits on the donor IORPC export checks. On-device it passed the earlier UUID panic and reached stage 82 before a CPU 0 startup timeout.

- The user tested v10 and the latest photo shows stages 68–82 followed by `SWEET CPU: cpu=0 startup timeout (reset/MMU/GIC/SGI1)` at `SweetCPU.cpp:166`. This is a CPU bring-up failure, after VM startup and IOKit had progressed beyond the previous UUID panic.
- Candidate v11 at `outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v11-singlecore-signal-bootstrap.img` is 15,398,928 bytes with SHA-256 `1520DA3B38FF78C9806E42CAF4E7A3058C1F72E2638C201E8275C5BB03EC2260`. It preserves the validated A530N DTBH and loader, with a single-core CPU-signal initialization diagnostic. The intended source change in `work/xnu-8796.141.3/iokit/Kernel/arm/SweetCPU.cpp` calls XNU's `cpu_signal_handler()` locally for the already-running boot CPU, avoiding an early SGI before interrupt initialization. Since the current Windows/WSL environment has no Apple Xcode linker or SDK, the artifact was produced by a guarded one-instruction patch to the v10 Mach-O; it is not a clean rebuild. `tools/patch_v10_bootcpu_signal.py` verifies the exact input hash and expected instruction before patching. This workaround does not prove GIC SGI delivery, and v11 is an experimental BOOT diagnostic, not an iOS install image.
- The v11 package passes offline inspection: five Exynos 7885 DTBH entries, 2,048-byte page size, preserved 37,440-byte Samsung loader image, 14,474,800-byte ramdisk, 16-byte `SEANDROIDENFORCE` marker, and total image size below the 32 MiB BOOT limit.
- The user tested v11. Its photo shows XNU reaching BSD initialization and panicking at `pthread_shims.c:318`: `pthread kernel extension not loaded (function table is NULL)`. Source inspection found the built-in Apple libpthread provider is present but its provider sources are gated by `ARM64_BOARD_CONFIG_SWEET`, leaving the table null in the A5XELTE-configured build. `tools/apply_jackpotlte_xnu.py` now enables the provider, its BSD header include paths, and the matching 56-byte `ksyn_waitq_element` layout in the CI-prepared source. GitHub Actions run [42771897514](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/42771897514) cleanly builds the XNU kernel and uploads `jackpotlte-xnu-kernel` (73,587,821 bytes; seven-day retention). This artifact has not been downloaded locally, packaged as Samsung BOOT, or tested on-device.
- Candidate v12 (`outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v12-pthread-provider.img`, 17,192,976 bytes, SHA-256 `2cd53d95863631da2a8fa474af316fe6e5357dbd8ccafbc850c76390be5b96b7`) was written to BOOT by TWRP and verified by readback. The user reports that boot reached `HANDOFF TO XNU` and stopped without visible XNU stage text.
- Candidate v12-fbfix (`outputs/jackpotlte-xnu-8796.141.3-entry-candidate-v12-fbfix.img`, 17,192,976 bytes, SHA-256 `e8915590c5e03a906675eace2fa71b512c6a8c5d7cd27000fca243d02ddbc8fd`) was installed through a TWRP ZIP with a matching BOOT readback hash. The user reports the screen goes black with one bright pixel after the Samsung splash. Binary inspection found the kernel lacked the A8 early-stage strings and final framebuffer mapping code: GitHub Actions had built without running `tools/apply_jackpotlte_bootstrap.py`. The CI workflow now applies that patch before the next kernel build. The v12-fbfix image should not be described as containing those source changes.

The candidates preserve the v4 loader and its validated A530N DTBH, remove the Samsung OEM signature, and assume a live FDT `linux,initrd-start/end` range plus the provisional `0x880000000+0x20000000` XNU RAM window. Do not treat them as known-good install or recovery images. At the time of v34, v26 was the last image confirmed by readback. The v34 photo shows stages 243–251. BSD init returned to AST, diagnostic PID 1 opened `/dev/console`, wrote to it, entered a sleep call and successfully wrote a heartbeat. Stage 249 is absent. The stage labels match v34, which the user reports installing, but its BOOT readback hash was not captured; the exact image is unverified. This is diagnostic PID 1, not iOS 16 userland. Keep device trials BOOT-only, and retain the verified TWRP backup on removable storage.
- Bring up exception vectors, memory regions, early allocator, serial/framebuffer diagnostics, GIC interrupt delivery, and the physical/architected timer.
- Boot only the primary core first. Test the provisional high-RAM window before allocator use; do not assume the lower banks or all 2 GiB of RAM2 are free.
- Keep logging persistent so panics can be collected after returning to recovery.

### 4. Add CPU and basic I/O support

- Bring up secondary Cortex-A53 and Cortex-A73 cores through the boot firmware's PSCI path, validating cluster power and coherency separately.
- Probe storage and partition mapping from device evidence; choose a read-only diagnostic root before considering a writable filesystem. Linux's [Galaxy A8 eMMC bring-up patch set](https://lkml.rescloud.iu.edu/2206.0/01202.html) reports reliable reads and writes and a postmarketOS boot, while adding Exynos7885 FSYS/TREX clocks and the board's eMMC device-tree setup. It notes that Samsung's runtime pin-drive setup mattered and lv3 worked best on jackpotlte. Use this as hardware evidence, not proof of the XNU path. Run #61 compiled a read-only eMMC provider, but it has not been device-tested. The v38 package below checks the first 4 KiB of BOOT through the read-only block provider.
- Identify the panel controller, display engine, touch controller, regulators, and GPIOs from the exact A530N device tree and kernel sources.
- Present a basic framebuffer and input events before attempting iOS userland.

### 5. Reach an iOS diagnostic shell, then GUI

- Diagnostic PID 1 console output and heartbeat are now visible (IMG_0939, reported v34). Use the Galaxy S8 project's iPhone X 20H392 workflow as the root-image starting point: extract `OS.dmg`, `SystemOS.dmg`, `AppOS.dmg`, and `DeviceTree.d22ap.im4p` from user-supplied firmware, then build a 16 GiB case-sensitive HFS+ root image. That reference port reports the same 20H392 userland reaching the lock screen from HFS+; this validates the compatibility-root strategy, not the A8 image or its boot path. The A8 staging image has not been mounted on the phone.
- IMG_0939 shows a diagnostic heartbeat from a reported v34 trial without a BOOT readback hash. The v37 trace panicked during the first console open. The [v38 console fix](#v38-pid-1-console-fix) is the next hardware check.
- Use user-supplied Apple firmware; do not check IPSW contents, extracted system images, or proprietary binaries into the repository.
- Start with launchd and diagnostics. Add display services, backboardd, and SpringBoard incrementally, recording logs and known failures.
- Track security stubs, unavailable services, and nonfunctional hardware plainly. A booting UI is not evidence of a secure or daily-usable phone.

## Reference reuse map

| Reference | Useful for | Must be re-derived for SM-A530N |
| --- | --- | --- |
| [ios-galaxy-s8](https://github.com/Floppikrob/ios-galaxy-s8) | Samsung S-Boot loader shape, XNU patch/build workflow, Apple Device Tree generation, persistent logging, Exynos debugging methods | Exynos 8895 MMIO, memory map, CPU startup, GIC/timer wiring, UFS, display/touch drivers, partition numbers |
| [ios-a5xelte `herolte` branch](https://github.com/wardevsa/ios-a5xelte/tree/herolte) | Stage-0 handoff probe and Samsung BOOT image packaging flow; its board is Galaxy S7 / Exynos 8890 | Exynos 8890 MMIO, memory map, CPU startup, display/touch drivers, partition numbers |
| [A5XELTE base](https://github.com/orhunnx/ios-a5xelte) | 4 KiB XNU lineage, Samsung boot packaging, evidence discipline | Exynos 7580 peripheral map, CPU topology, clocks, display/touch implementation, install layout |
| [Linux Exynos 7885 DTS](https://github.com/torvalds/linux/blob/master/arch/arm64/boot/dts/exynos/exynos7885.dtsi) | Public SoC topology and initial generic node descriptions | Samsung firmware behavior and gaps not represented in upstream Linux DTS |
| [Linux `jackpotlte` DTS](https://github.com/torvalds/linux/blob/master/arch/arm64/boot/dts/exynos/exynos7885-jackpotlte.dts) | Initial A8 board-level node references | File is identified as SM-A530F; compare every value with the SM-A530N captures |
| [SM-A530N LineageOS tree](https://github.com/MacBookPro34-comma-7/android_device_samsung_jackpotlte) | Confirms a public device tree targeting SM-A530N and points to common 7885 kernel/device sources | Android device-tree settings are not a ready-made XNU platform description |

## iOS 16 target and port choice

The intended system is the experimental **iOS 16.7.16 (20H392) iPhone X userland** over an **XNU 8796** kernel adapted for the SM-A530N. The cited Galaxy S7 and S8 projects report this XNU/userland combination booting on real Samsung Exynos phones, so the project target is feasible in principle. Their status reports are project evidence, not proof that their images work on the A8.

| Source | Reuse for this port | Must be replaced or checked |
| --- | --- | --- |
| [`ios-a5xelte` `herolte` branch](https://github.com/wardevsa/ios-a5xelte/tree/herolte) | Primary process reference: Samsung S-Boot loader in BOOT, XNU 8796 setup, diagnostics, and the underlying A5XELTE Exynos/eMMC bring-up | `herolte` is Exynos 8890 and uses UFS; the embedded A5XELTE path is Exynos 7580. Neither is Exynos 7885 |
| [`ios-galaxy-s8`](https://github.com/Floppikrob/ios-galaxy-s8) | Samsung S-Boot → loader → XNU handoff, iPhone X iOS 16.7.16 userland, recovery-based logging, 4 KiB XNU setup | Exynos 8895 SoC, CPU/PMU startup, memory/carve-outs, UFS, touch and panel are different |
| [`ios-v60`](https://github.com/ch1tmdgus/ios-v60) | Recent example of carrying an iOS 16/XNU port to another board and validating GUI/touch on hardware | Snapdragon 865; little A8 hardware code transfers |
| [`hakios-xnu-kernel`](https://github.com/oosexgang/hakios-xnu-kernel) | Compare its documented separation of host tests, software rendering and device evidence | Its README reports Snapdragon 780G and XNU 12377.121.6. The A8 uses Exynos 7885, eMMC and XNU 8796.141.3. |
| [`pixelios-kernel`](https://github.com/PixOS-Project/pixelios-kernel) | Clear shared-kernel / SoC / device-tree structure, memory captures, and staged hardware gates | Tensor G1 with fastboot, UFS, and Pixel boot flow; not an A8 donor |
| [`hackiosx.dev`](https://hackiosx.dev/) | Porting sequence, source map, and examples of real iOS userland running on Android hardware | HackiOS's UEFI path targets a Snapdragon 778G device; use its Samsung-specific guidance only where applicable |

The most transferable combination is therefore the Samsung Exynos loader/XNU work from `herolte`/S8, the eMMC lessons from A5XELTE, and a new `jackpotlte` device layer. The live v2 probe proved that S-Boot executes our image and preserves the display handoff. Probe v3 boot-looped. Probe v3.1 has now completed FDT parsing on-device and captured 11 live reservation ranges. The iOS root filesystem and its licensing/security work come only after single-core XNU, memory ownership, interrupts/timer, storage, display, and touch are understood.

## Hardware evidence ledger

| Item | Current value | Evidence / next check |
| --- | --- | --- |
| Target model | SM-A530N | User-provided target; confirm on device download mode and system properties |
| Working codename | `jackpotlte` | SM-A530N community device tree; verify live device identity |
| SoC family | Exynos 7885 | Upstream A8 board description; verify exact Korean variant |
| CPU topology | 6× Cortex-A53 + 2× Cortex-A73 in upstream DTS | Capture live DT/firmware data; verify MPIDRs, boot core, cluster power/coherency |
| RAM banks | Live v2 reports `0x80000000+0x3DA00000`, `0xC0000000+0x40000000`, and `0x880000000+0x80000000` | Live screenshot; packaged rev07 DTB lists only `0x40000000` for the third bank. Use the live values provisionally and capture live reservations before XNU allocation |
| Reserved memory | v3.1 displayed 11 live ranges; the full list is below. All end at or below `0x100000000`; none overlaps RAM2 at `0x880000000+0x80000000` | User photo of live FDT parser; compare with the packaged DTB before XNU allocator use |
| Probe image address | v1 `0x40134000`; v2 `0x80148000`; v3.1 `0x800F4000` | User-photo observations. v1 is outside the live banks; v2/v3.1 are inside live RAM0. Treat load placement as variable |
| Page granule supported by boot firmware / XNU config | Live `ID_AA64MMFR0_EL1=0x1122`; TGran4 field is 0 (4 KiB supported) | Use a 4 KiB XNU page configuration; validate XNU translation setup |
| GIC and timer routing | Exynos 7885 DTS: GICD `0x12301000`, GICC `0x12302000`; `CNTFRQ_EL0=0x18CBA80` (26 MHz). Mainline DTS says virtual timer PPI 11 is not wired; physical timer PPI 14 / INTID 30 is the initial candidate | Probe only read the counter. GIC mapping and interrupt delivery remain untested on this phone |
| Storage type/controller | eMMC via Exynos DW-MMC at `0x13500000` in Korean kernel tree | Verify on device and against stock image |
| BOOT partition | `/dev/block/mmcblk0p12`, 33,554,432 bytes (32 MiB) | Read from live TWRP; Samsung BOOT image packaging must respect this limit |
| Display engine | DECON_F baseline `0x14860000`; live trigger register before update was `0x1290` | Probe rendered on screen after requesting the shadow update; exact panel timing still needs validation |
| Panel and resolution | S6E3FA7, 1080×2220 in the Korean kernel DTS | Confirm panel revision and live scanout mode |
| Framebuffer handover | Probe rendered through candidate base `0xEC000000` using 1080×2220×4 stride | Visible overlay confirms this write/scanout path; verify format and full buffer extent before adding graphics |
| Touch controller and rail sequence | Unknown for this target | Identify from A530N DT/kernel and verify with input probes |
| Bootloader unlock and temporary boot options | Unsigned probe candidate loaded from BOOT and executed; TWRP is available | Current chain accepts this candidate; record formal unlock state and whether any temporary path exists |
| Recovery path | TWRP 3.7.1_12 is live; ADB reports product `twrp_jackpotlte` | TWRP remains available. Current BOOT readback is saved locally, but is experimental; stock restore has not been verified |

## Initial exit criteria

The diagnostic boot, live RAM-map, and reservation-parse milestones are complete: v1, v2, and v3.1 reached their screens. XNU candidate v4 passed the Samsung splash, then reached a black screen with one fixed bright pixel. V5 reached stages 1–7 and panicked when `sweet_early_map_final` found no valid table descriptor at the alias VA's L1 index. V6 fixed the L1 table issue and reached stage 20; v7 reached stage 33; v8 reached stage 42; and v9 passed stage 79 before an IOKit platform-UUID SHA-1 panic. V10 skipped that optional calculation and reached stage 82 before the CPU 0 startup timeout. V11 passed the timeout but panicked during BSD initialization because the pthread provider's function table remained null. V12 fixed the pthread-provider issue sufficiently to reach the XNU handoff in the custom loader, but no kernel stage text was visible. V12-fbfix was an earlier verified BOOT trial; v16 later stalled at its loading bar. TWRP remains available and a BOOT backup exists. Probe v3 boot-looped and must not be flashed again. A verified stock restore, GIC interrupt delivery, and allocator-safe memory ownership remain unresolved.

## Live probe observations

### Historical v26 panic diagnosis

The read-only device hash matches the v26 BOOT image. Its photos show stages 208–211 returned, `vfs_mountroot` succeeded, `VFS_ROOT` completed, and BSD init returned. The kernel then panicked at stage 107 while entering `vm_pageout`: data abort at PC `0xfffffff0077d5a60`, LR `0xfffffff0077d4c64`, FAR `0x1a0`. Symbolizing with the exact run-36 kernel maps PC to `accelerate_entitlement_queries`, called from `ubc_cs_blob_add` during code-signature handling. That function dereferences `amfi->OSEntitlements.adjustContextWithoutMonitor`; the A5XELTE build left `amfi` null because `sweet_amfi.c` only registered its provider under the SWEET board guard. The HFS root mount is confirmed; the diagnostic PID 1 heartbeat is not visible.

The newer verbose photos (IMG_0906–0908) add `bsd_utaskbootstrap`, `pal_kernel_announce`, and `mountroot_post_hook` returning; stage 204 reports `bsd_init complete`, stage 101 reports `BSD init returned`, and stages 102–106 run before the last visible marker, stage 107 `entering vm_pageout`. The user reports that the phone stayed on XNU text and that no diagnostic PID 1 heartbeat appeared. The photos do not identify which kernel produced them, so the v27 result is still unconfirmed.

Stage 107 is printed by the bootstrap thread immediately before its non-returning `vm_pageout()` loop. PID 1 is launched by `bsdinit_task()` on a separate thread, so stage 107 alone does not tell us whether that task ran. Candidate v29 now prints stages 232–240 across `bsdinit_task()`, `load_init_program()`, and `execve()`. Stage 232 confirms the init task started; stage 237 confirms `load_init_program()` began; stage 238 reports scratch-page allocation; stage 239 marks entry to `execve()`; stage 240 means that `execve()` returned with an error. If all init paths fail, XNU's existing panic reports the path and `errno`. Repeated 239/240 pairs can occur while the kernel tries its development and standard launchd paths. If stage 239 appears without stage 240 or the PID 1 heartbeat, the task may have stopped inside `execve()`; capture the complete screen and confirm the BOOT readback hash.

The v29 diagnostic kernel was built successfully by [GitHub Actions run 47539687379](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/47539687379) from commit `fddae6748ef147a17ef321f49c9d428480cdb9a5`. The local TWRP package is `outputs/jackpotlte-xnu-v29-pid1-trace-twrp.zip` (6,360,092 bytes; SHA-256 `69a3104d7b3166c0518226a0c30aea3de81fc60ebcae91b88799ed8fb489c357`). Its BOOT image is 25,616,400 bytes (SHA-256 `a468e527158694536343885234985926f468478a59952d3ce80cfcd0f2717cff`), below the 32 MiB partition limit. Static package inspection confirmed the SM-A530N board name, five Exynos 7885 DTBH entries, byte-for-byte agreement between the ZIP's `boot.img` and the candidate, and the installer's BOOT-only target and readback hash check. V29 has not yet been installed or tested on-device; it contains a diagnostic PID 1, not the iOS 16 userland.

V27 enables the existing no-entitlements AMFI provider for `ARM64_BOARD_CONFIG_A5XELTE` in `tools/apply_jackpotlte_xnu.py`. It preserves code-signature checks and grants no entitlements. The new startup markers are diagnostics; they do not by themselves establish a successful iOS boot.

### A8 eMMC controller and GPT read probe

The SM-A530N bring-up ADT now describes the Exynos 7885 embedded-MMC host at `0x13500000` with a `0x2000`-byte register window. The Samsung A8 device DTS enables `dwmmc0` as a non-removable 8-bit eMMC host; mainline Exynos 7885 DTS independently confirms the controller base, interrupt, and host type. The Samsung vendor DTS also lists a separate command-queue window, but the initial XNU probe deliberately does not touch it.

`jackpotlte_dwmmc_probe()` is inactive by default. `emmcprobe=1` maps the ADT-described controller and reads only `VERID`, `HCON`, `CTRL`, `PWREN`, `CLKENA`, `CTYPE`, and `STATUS`.

`emmcprobe=2` runs that preflight and then attempts read-only `CMD17` reads of GPT LBA 1 and the primary partition-entry sectors. The probe checks the GPT CRCs and reports the selected `SYSTEM` or `USERDATA` partition (`emmcpart=SYSTEM` by default). The host FIFO is reset and controller interrupt/status registers are changed for the PIO transfer; the code sends no eMMC write command and does not register a block device or select eMMC as root. Keep `rd=md0`, so the known diagnostic HFS RAM disk remains the root. The existing `--cmdline` payload builder can add these opt-in arguments without changing the default image.

GitHub Actions [run 47633415799](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/47633415799) built the v31 kernel successfully from commit `feee7972ecee893e8283ff8fc209e0c80adbea10`. The kernel SHA-256 is `f072c9f68dbe87af2ef8631381ffa4a0805160e8cff0becd7d6666a88b48b7a4`. The TWRP package is `outputs/jackpotlte-xnu-v31-emmc-gpt-final-twrp.zip` (6,361,661 bytes; SHA-256 `962afc46a9f686ae9ffcd325acc8f557f0b88db8be8afd3833a92e4aa7205e90`). Its BOOT image is `outputs/jackpotlte-xnu-v31-emmc-gpt-final.img` (25,634,832 bytes; SHA-256 `eea00bae7b03c951260df2ed0189723f1e944731c02cd87794d0e59683a6c4ed`), below the 33,554,432-byte partition limit. Static checks confirmed the kernel contains the new eMMC/GPT messages, the candidate preserves the validated loader and Exynos 7885 DTBH, the command line is `debug=0x14 cpus=1 keepsyms=1 emmcprobe=2 emmcpart=SYSTEM rd=md0`, and the TWRP installer writes BOOT only and verifies the readback hash. The HFS+ diagnostic root remains selected. V31 has not been tested on the phone; keep an eMMC root path deferred until its read-only A530N GPT scan succeeds.

The earlier IMG_0906–0908 verbose photos are not tied to a kernel hash; their stage 107 marker is printed immediately before the non-returning `vm_pageout()` loop and does not by itself show whether PID 1 started. V29's markers 232–240 identify progress inside `bsdinit_task()`, `load_init_program()`, and `execve()`. Those earlier photos do not show those labels, so they do not confirm that the v29 trace candidate was installed.

The v32 source candidate adds a one-shot trace around the actual `bsd_ast()` gate that calls `bsdinit_task()`: stage 241 means the BSD init gate was reached, 242 means the call is starting, and 243 means it returned. The display filter now permits stages through 260. The lower-numbered 232–240 markers then report progress inside `bsdinit_task()`, `load_init_program()`, and `execve()`; follow the labels rather than assuming every stage number increases in execution order. The user reports seeing stage 243, then XNU text or a black screen, without the PID 1 heartbeat; the installed BOOT readback hash is unconfirmed. The next candidate adds one-shot PID 1 syscall markers: 244/245 bracket `/dev/console` open and its result; 246/247 bracket the first console write and its result; 248/249 bracket the first five-second `select()` wait; 250/251 bracket the first heartbeat write and its result. These isolate console-open failure from a stuck write or sleep without changing the root device or touching eMMC.

Source review of the exact XNU 8796.141.3 tree narrows that handoff: `bsdinit_task()` calls `load_init_program(p)`, and `load_init_program()` panics if all init paths fail but returns after a successful `execve`. Thus, if the stage-243 photo came from the intended v32 image, it is evidence that the init image load/exec path reported success and the BSD AST hook returned. It still does not prove that the new userspace image executed its first syscall. The raw arm64 syscall numbers in `sweet-init.S` are valid: XNU reads the number directly from `x16`, and the open/write/select entries forward to the instrumented `*_nocancel` handlers.

GitHub Actions [run 47635466532](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/47635466532) built v32 successfully from commit `c56f0833ecfa8458e441d81864b7623e5bbbefec`. The CI kernel SHA-256 is `3c1d50b8e7886cb4356581efcbc0b4715a6eabda05e2b5cbf086c00813dea96e`. The local TWRP package is `outputs/jackpotlte-xnu-v32-ast-gate-final-twrp.zip` (6,361,609 bytes; SHA-256 `69232b202c7301f51a2e984119fc13bb5576f5a5281cdb51bc7c363f441147fd`). Its BOOT image is `outputs/jackpotlte-xnu-v32-ast-gate-final.img` (25,634,832 bytes; SHA-256 `ed670c1f27a981b4dbbcd60788ac3a914af115ee41c7f4c14cc4f360a6b80113`), below the 32 MiB BOOT partition limit. Static package checks confirmed the v32 markers, ZIP integrity, preserved Samsung loader and Exynos 7885 DTBH, exact payload inclusion, and BOOT-only installer/readback hash check. The command line is `debug=0x14 cpus=1 keepsyms=1 rd=md0`; the optional eMMC probe is disabled to isolate the PID 1 handoff, and the HFS+ diagnostic RAM disk remains root. The user reports stage 243 from a boot but did not confirm the installed image readback hash; the diagnostic heartbeat remains absent.

GitHub Actions [run 46](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/47639680156) built v33 successfully from commit `5db6c9a9ffba54c100ee13de1f03d26211f13d13`. Its CI XNU kernel SHA-256 is `c194a8017996661f8ab140ff1939c0a85921ca74a7733ce465cc2d9e1f6fcf6b`; the raw SWEETXNU payload with HFS+ diagnostic root is 24,709,200 bytes (SHA-256 `0e1c8e6f6091698d3f6340b028676961febba1ebb5755a9c48da6c0e27844e55`). The local TWRP package is `outputs/jackpotlte-xnu-v33-pid1-console-twrp.zip` (6,361,539 bytes; SHA-256 `b945108d3352d0b52089cd1e94b66086868566907440d53a21046ee8a1751d1b`). Its BOOT image is `outputs/jackpotlte-xnu-v33-pid1-console.img` (25,634,832 bytes; SHA-256 `78b796b9f0c3fa33db24e69d83d54c8276a79d85cf54af61b2f406adea52d963`), below the 32 MiB BOOT partition limit. Static checks confirmed ZIP integrity, exact inclusion of the BOOT image, the expected SM-A530N board and five Exynos 7885 DTBH entries, and a BOOT-only installer with readback hash verification. New device photos show the matching PID 1 console-open markers at stages 244–245, with the open failing. The photos do not include a BOOT readback hash, so the installed image identity remains unconfirmed. V33 is a diagnostic image, not iOS 16 userland.

Values transcribed from the user's device photos of the diagnostic screen:

| Field | Observed value | Interpretation |
| --- | --- | --- |
| CurrentEL | `1` | S-Boot entered the probe at EL1 |
| SCTLR_EL1 | `0x30C5183E` | MMU enable bit is clear; instruction and data cache enable bits are set |
| MIDR_EL1 | `0x410FD034` | ARM Cortex-A53, revision r0p4 |
| MPIDR_EL1 | `0x80000100` | Affinity fields identify A53 cluster 1, core 0 (`0x100`) |
| ID_AA64MMFR0_EL1 | `0x1122` | TGran4 field is 0; 4 KiB granule supported |
| ID_AA64PFR0_EL1 | `0x2222` | Captured as baseline CPU feature data |
| ID_AA64ISAR0_EL1 | `0x11120` | Captured as baseline CPU feature data |
| CNTFRQ_EL0 | `0x18CBA80` | 26 MHz architected counter frequency |
| FDT | `0x8A000000`, valid, size `0x2B200` | Live firmware device tree is present at the handoff register |
| Live RAM0 | `0x80000000+0x3DA00000` | v2/v3.1 FDT parser; bank begins at 2 GiB and is just under 1 GiB long |
| Live RAM1 | `0xC0000000+0x40000000` | v2/v3.1 FDT parser; 1 GiB bank |
| Live RAM2 | `0x880000000+0x80000000` | v2/v3.1 FDT parser; 2 GiB bank, twice the static rev07 value |
| Probe image address | v1 `0x40134000`; v2 `0x80148000`; v3.1 `0x800F4000` | Runtime addresses reported at each image entry; v2/v3.1 lie in live RAM0 |
| Live reserved ranges | 11 entries below | v3.1 parsed FDT reserve-map and `/reserved-memory`; photo shows `RSV COUNT: 0xB` |
| Framebuffer | `0xEC000000` | Probe overlay is visible using this candidate framebuffer base |
| DECON trigger register | v2 `0x1290` before its update; v3.1 `0x1281` after the earlier pre-parse display flush | The reads occur at different points in the display sequence; do not treat them as contradictory |
| Recovery | TWRP reached after v1/v2 runs; v3.1 currently waits on its diagnostic screen | Restart to TWRP before another flash |

The diagnostic screen proves the image was loaded and executed, the FDT parser
completed, and the framebuffer/DECON update path works well enough to show
text. The 11 ranges shown by v3.1 are:

| FDT range | Base + size | Notes |
| --- | --- | --- |
| FDT reserve-map | `0xE0000000+0x00D00000` | Ends at `0xE0D00000` |
| Framebuffer | `0xEC000000+0x01400000` | Matches the Korean rev07 tree |
| DRAM test | `0x80002000+0x2000` | Low RAM0 carve-out |
| Modem interface | `0xF5400000+0x08800000` | Ends at `0xFDC00000` |
| CP RAM logging | `0xFDC00000+0x02000000` | Ends at `0xFFC00000` |
| GNSS interface | `0xFFC00000+0x00400000` | Ends at 4 GiB |
| Secure debug | `0x80000000+0x1000` | Low RAM0 carve-out |
| TIMA | `0xB8000000+0x00200000` | Within RAM0 |
| Secure log | `0xC0000000+0x80000` | At RAM1 base |
| Wi-Fi/BT interface | `0xE9000000+0x00400000` | Ends at `0xE9400000` |
| ABOX reserved memory | `0xE9400000+0x00400000` | Ends at `0xE9800000` |

No listed range overlaps live RAM2 at `0x880000000+0x80000000`. A conservative
first XNU experiment can reserve only the first 512 MiB of that bank
(`0x880000000+0x20000000`) for a single-core allocator, leaving the rest unused.
This is a candidate layout, not proof the bank is physically safe or directly
addressable by this XNU configuration; verify address-width handling and add an
early read/write memory test before general allocation. The probe does not
initialize GIC interrupts, program a timer interrupt, test secondary CPUs, read
storage, enter XNU, or implement an automatic reboot to recovery.

### PID 1 console and heartbeat confirmed

The reported v34 photo (IMG_0939.jpeg) shows stage 243 (`bsdinit_task returned to
AST`), stages 244–245 (`/dev/console` open succeeded), stages 246–247 (first
console write succeeded), stage 248 (first sleep entered), and stages 250–251
(PID 1 heartbeat write succeeded). This confirms that the diagnostic PID 1
task is running and can use the console. It is a meaningful boot milestone,
but it does not show iOS 16 userland or a graphical interface.

GitHub Actions [run 50](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/47658943563)
built commit 90f1a99 successfully. The CI build now creates and checks /dev
in its HFS+ root image, and the XNU compile passed. Kernel SHA-256:
44f4235501758cb0773ff4b849e291e856d712620f853d0c9db4babb3a1ef86e. Root
image SHA-256: 90cc949088668b3df3194eb9eda622c02011ea38bf575afa96bb0781978be766.

The local TWRP package is outputs/jackpotlte-xnu-v34-devfs-twrp.zip (6,361,798
bytes; SHA-256 b46046ba187f3aa1aa3d8faaca46f256c47ee3e7b1cc53e8e815a95616f2d38e).
It contains the verified 25,634,832-byte BOOT image, SHA-256
cfd6338365721689440fd23823feab679e9dc17e9f0cdc79b6048a5836f502c6. ZIP CRC
and embedded BOOT hash checks passed. The BOOT remains below the 32 MiB
partition limit. The diagnostic trace can report devfs mount success, ENOENT,
ENOTDIR, or another error at stages 254–257 while retaining PID 1 markers
244–251. IMG_0939 does not show stages 254–257, and no BOOT readback
hash was captured, so the photo cannot prove which exact package produced it.
Record the TWRP BOOT readback SHA-256 on the next install. This package remains
an XNU bring-up diagnostic, not iOS 16 userland.

### Clean PR build status (2026-12-12)

PR runs 51–53 failed before Xcode because the stage-211 trace patch relied on
brace context that changed with the donor patch stack. The patch now anchors on
the unique memory-root section heading. Run
[54](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48968689372)
passed clean source preparation, Xcode selection, and diagnostic root-disk
construction, then was cancelled during dependency setup when the next commit
arrived. Run
[55](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48970690472)
passed those same steps but remained in dependency setup and did not reach XNU
compilation before this workflow correction. The current workflow checks only
the command-line tools needed for CI and adjusts the pinned helper to skip its
interactive `gum` and `xcodes` checks after Xcode and `MACOS_VERSION` are set.
Run [56](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48971263280)
passed source prep, Xcode selection, root-disk creation, dependency verification,
and helper configuration, then failed before XNU compilation: Apple's macOS
13.5 KDK package installer reported an extraction error. Its 12,513-byte
artifact contains no kernel. The workflow now expands the KDK package payload
and stages the expected `.kdk` bundle directly, with a `System.kext` check.
This workaround remained unverified until run #61 below passed KDK setup and compiled XNU.

The first workaround push failed before creating a job in
[run 57](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48972598205):
the multiline replacement text was under-indented in the workflow YAML. No
KDK extraction or XNU compilation ran. A later source revision corrected the indentation; run #58 below reached helper parsing.

Run
[58](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48972972776)
passed source prep, Xcode selection, root-disk creation, dependency verification,
and helper configuration, then failed parsing the generated `dxb/build.sh` at
line 491 before `choose_xnu()` ran because the replacement lacked a trailing
newline. Run
[59](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48973673083)
passed source prep and helper parsing, entered `choose_xnu()`, and attempted
`pkgutil --expand-full`, but failed with `File exists`: the expansion
destination was the already-created directory returned by `mktemp -d`. The KDK
bundle was not staged and XNU compilation did not run; the artifact contains no
kernel. Commit `a4cd861` expanded into a new child directory. Run
[60](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48974741087)
confirmed package expansion, but the expected `.kdk` directory name was not in
the expanded tree. KDK staging and XNU compilation did not run; its artifact
contains no kernel. Commit `a1b11c2` changed discovery to find `System.kext` inside the expanded KDK package and derive the bundle root. Run #61 confirmed KDK setup, `Build XNU 8796`, kernel artifact collection, and upload for commit `a1b11c26a69a049767a2fc3c4e56fa55789c2752`. GitHub reports artifact `jackpotlte-xnu-kernel` at 73,699,431 bytes with archive digest `sha256:c9452895dda9b1583f287ffbcd8d07ce4726fb0d4fbe4f5146d9ed5a48090c14`; it expires 2026-12-19. The extracted `kernel.development.a5xelte` is 16,332,784 bytes, SHA-256 `8e98bb32cccfcc9f093972b508358d5f6928e8cc0192840491e0fa95d68364a5`, matching the artifact's `SHA256SUMS`. Mach-O inspection identifies a 64-bit ARM executable (`cputype 0x0100000c`, 26 load commands). Its strings/symbols include the A8 CMD17 GPT probe, read-only `/dev/emmcroot0` provider/root hooks, and XNU's `/sbin/launchd` load path; those markers prove only that code was compiled. The artifact also contains `jackpotlte-root.cdr` (8,388,608 bytes) and `build.log` (111,806,683 bytes). The build log ends with `done building xnu` and `build.sh exit status: 0`, with non-fatal compiler/tool warnings. Run #61 confirms a clean CI compile, not a tested package or device behavior.

PR run [#62](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48977790845) later completed successfully for documentation-only commit `31625198109c5787eb95d8cdbcaffe6f6ee7b43b`; the source files match run #61. It uploaded a second artifact (73,797,073 bytes; archive digest `sha256:b30b62f2b25b2e086775ac4fa1a3b8782c307b14d271a914a334cb7cc0dbf802`, expires 2026-12-19). The v36 package below uses the already-inspected run #61 artifact.

### v35: read-only USERDATA GPT probe

The local package is `outputs/jackpotlte-xnu-v35-userdata-gpt-twrp.zip`
(6,361,790 bytes; SHA-256
`1b8862f459b3635cc6fccd149ebea6ddf3571710e992d7dab5a6473a00df3cad`). Its
embedded BOOT image is 25,634,832 bytes (SHA-256
`ac334e50ee50a6796eca0a1da06b2a2332f4d16eb31f624a96ce81db72dc8eed`), below
the 32 MiB BOOT limit. It reuses the v34 XNU kernel and diagnostic HFS+ RAM
disk, with command line `debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=2
emmcpart=USERDATA`. The probe reads the GPT header and primary partition
entries with CMD17, validates CRCs, and reports USERDATA's starting LBA and
sector count. Controller FIFO/status registers are used for PIO; the probe
does not send an eMMC write command, expose a block device, select eMMC as
root, or modify USERDATA. The TWRP ZIP writes BOOT only and checks the BOOT
readback hash. The v35 artifact has not been installed or device-tested.

The newer v36 package used the run #61 kernel. Both were GPT-only tests.

### v36: run #61 kernel, read-only USERDATA GPT probe

The local ignored candidate is `outputs/jackpotlte-xnu-v36-ci61-emmc-probe-twrp.zip`
(6,361,997 bytes; SHA-256
`79fb71e8fb4c4afafccf712f3ea58407e6cdfde134e911ec0539b0113b172ef2`). It
contains BOOT image `outputs/jackpotlte-xnu-v36-ci61-emmc-probe.img` (25,634,832
bytes; SHA-256
`212db787038c1124dffc8dc84c63dac43ec45aec4be1c08de057d38704db01f2`), below
the 32 MiB partition limit. The package embeds this same BOOT hash and its TWRP
installer checks the written image size and readback SHA-256. The installer
targets BOOT (`/dev/block/mmcblk0p12` or a by-name BOOT path); it does not write
USERDATA.

The image uses the run #61 ARM64 XNU kernel and 8 MiB diagnostic root disk,
the v28 eMMC ADT, and the v34 Samsung loader/header/DTBH. The command line is
`debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=2 emmcpart=USERDATA`. This
leaves the diagnostic RAM disk as root. Probe mode 2 uses CMD17 reads for the
GPT header and entries, checks CRCs, and prints the selected partition's LBA
and sector count. It does not issue an eMMC write command, expose/select the
eMMC root device, mount USERDATA, or modify it. Payload SHA-256 is
`ad60b12e27f28b28c77439e813e80b7923356e208cc677003dcf60aed0522ab5`; diagnostic
root disk SHA-256 is
`236b99aea5c3c63cf20058d66cb085b924b9c1f0aeea7da29bfb8d7d44533a4d`.

This candidate was built locally from the run #61 artifact and validated by
the repository's image/ZIP builders. It has not been installed or device-tested.
The untested v36 GPT-only package was superseded by v37.

### v37 read-only BOOT header diagnostic

**Retired after a confirmed v37 trial.** The console trace panicked before
stage 244. See the [v38 diagnosis](#v38-pid-1-console-fix). The remaining
v37 information documents the old build and intended test sequence.

[Run #63](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48979853682)
passed on the earlier source. [Run #64](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48982655495)
compiled an intermediate test that could loop at its own return instruction
after either result. The kernel also treated write number four as a heartbeat,
which could misidentify the storage message. Do not use that build for v37.

[Run #65](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49275107279)
built XNU 8796.141.3 at `1952752c983567a316b2b1b7c8cd35e489960031`.
The archive matched GitHub's digest and the kernel matched `SHA256SUMS`.
The build log ended with exit status 0. The CI artifact expires December 21.
The local TWRP ZIP is separate from the GitHub Actions artifact.

| Item | Bytes | SHA-256 |
| --- | ---: | --- |
| CI archive 16744814397 | 73,832,123 | `4878484a0dc868d794e81d2f442316b27c7dcd1a1a293c2086af9f00e0567ed0` |
| `kernel.development.a5xelte` | 16,333,000 | `afd29da28231233962133f386da1dfdd46cafa528efc1e0618f4f51763bfcd04` |
| `jackpotlte-root.cdr` | 8,388,608 | `6c9526601a1521f6269449ee3198bb5d3cdc1a3e86d9f5c95ac1d2ac84c345c2` |
| Diagnostic PID 1 | 16,635 | `020bf899536782004f71871c884521573047ec4cc04fad80e38440715292e26b` |
| SWEETXNU payload | 24,710,496 | `559473ca2e1cdd74631a152b0aef04ab32d682e869ade4aab7323003809b8c26` |
| BOOT image | 25,634,832 | `7a3eee917c6ecf7621d5eaa4ea786aa39e0e17ff35f5f977a8ff5b96d9163efd` |
| `outputs/jackpotlte-xnu-v37-boot-read-twrp.zip` | 6,363,276 | `61caf07661d19c5dcee829a3aaa78721a5a3f4b0c45c51bba8a8e6f4683ae8f5` |

The local package uses the v34 shim and DTBH, the v28 eMMC ADT and the
run #65 kernel and md0. Its exact command line is
`debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT`.

#### What the phone should show

| Marker | Interpretation |
| --- | --- |
| 261–262 | The v37 probe starts, maps the controller and attempts the GPT header read. |
| 263–265 | The GPT header and entry CRCs pass, BOOT is 32 MiB, and the 4 KiB read-only node is ready at 265. |
| 266 | Setup failed. Record the label and preceding marker. An open failure is expected if the node is missing. |
| 244–251 | Diagnostic console activity and first heartbeat before opening the block node. |
| 267–268 | The BSD driver attempts the read. Read the result text at 268. |
| 269 | Look for `PID 1 BOOT 4K PASS`, `OPEN FAIL`, `READ FAIL`, `DATA MISMATCH` or a result-write failure. |
| 270 | `PID 1 heartbeat resumed` confirms the loop continued after a result, including failure. |

The GPT test runs during setconf, before the lower-numbered PID 1 stages.
Only a 269 PASS with a successful 270 confirms both the content check and
continued activity. If the display stops, capture the whole screen including
any panic and the last new label. For 266, investigate the controller or
partition scan before changing filesystem code. For 265 followed by OPEN FAIL,
check devfs and block open. A mismatch calls for checking partition selection,
sector order and FIFO access. No filesystem mount is attempted on eMMC.

The installer **replaces BOOT** on jackpotlte. It requires a 32 MiB
`/dev/block/mmcblk0p12`, verifies the ZIP's image and reads back exactly
25,634,832 bytes after writing. Compare the two displayed hash lines joined
together with the BOOT row above. A whole-partition digest will include the
remaining bytes and is a different measurement. Retain a restorable BOOT
backup off the phone and access to TWRP before considering a trial. This
package does not require wiping or modifying USERDATA.

The running kernel uses CMD17 reads and changes host PIO control registers.
The diagnostic exposes only the first 4 KiB of BOOT via `/dev/emmcroot0`
(mode 0400), with no raw character node or eMMC root selection. PID 1 checks
the Android magic, page size, padded board name and ARM64 shim signature
in the returned buffer. These fields identify the expected layout. The
readback hash is still required to identify the exact build.

#### Host checks

The extracted ZIP passed CRC and installer checks. BOOT matched the packed
image, its ID was recomputed, and the shim and DTBH matched v34. The payload
contained the expected arguments, the entire CI RAM disk and one byte-exact
copy of the locally assembled Mach-O. The kernel contained the new screen
labels. The checks below use no phone.

- `python tools/check_jackpotlte_diag.py <diagnostic-mach-o> <boot.img>`
  uses Unicorn 2.1.4 with simulated Darwin system calls. All nine cases
  reported the expected result and two further heartbeats. Cases cover
  success, missing node, short read, read error and five corrupted fields.
- `python tools/check_jackpotlte_emmc.py` uses a C compiler (`CC` can be
  `zig cc`) and ten synthetic GPT fixtures. It exercises the actual parser
  and block strategy with simulated sector I/O, including CRC failures,
  invalid bounds, duplicate names, read errors, write rejection and overflow.
  It cannot exercise the real controller, kernel scheduling or TWRP.

The next step after verified hardware reads is a small disposable HFSX
fixture on a non-destructive storage path. The 16 GiB iOS image cannot fit
in the 32 MiB BOOT partition or the 512 MiB kernel RAM window.

### v38 PID 1 console fix

**December 15, 2026.** The user confirmed that IMG_1129 and IMG_1130 came
from v37. There is no independent BOOT readback hash for this trial.
IMG_1130 shows root selection, a successful devfs mount (254), BSD init
completion (204), entry to `vm_pageout` (107) and the init path. IMG_1129
shows stages 238–240, 243 and a kernel data abort. No storage outcome can
be read from these photos. The framebuffer wraps, and the numbers identify
code paths rather than elapsed time.

#### Why v37 stopped before 244

| Evidence | Match in the linked run #65 kernel |
| --- | --- |
| PC `0xfffffff007a776d8` | `_copyinstr + 0x18` executes `str xzr, [x3]`. |
| LR `0xfffffff0074a4060` | `_open_nocancel + 0x70`, just after the call at `0xfffffff0074a405c`. The caller sets `x3` to zero at `0xfffffff0074a4058`. |
| ESR `0x96000045`, FAR `0`, `x3 = 0` | The store through the null length pointer faults before any path comparison. |
| `x0 = 0x1000005c4`, `x2 = 13` | The diagnostic's `/dev/console` string at offset `0x5c4`, including its terminator. |

The [ARM64 implementation](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/osfmk/arm64/copyio.c#L310-L332)
clears the output length before validating the user address. The v37 trace in
`tools/apply_jackpotlte_bootstrap.py` passed NULL there. Earlier host tests
stubbed every system call, so they could exercise PID 1 but missed the kernel
bug. Do not retest v37.

[Run #66](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49335240891)
uses source `ac4c436a4e85d44fde10703dcf1e66232bdaf7c2`. The new trace passes a writable
`size_t`, checks the returned length and exact path, and runs only for PID 1
with `rd=md0`. Stage 244 includes `v38`. The driver saves the setup result
during `setconf` and displays 265 or 266 again at the first diagnostic write.
The repeat performs no additional storage I/O. A 266 label now distinguishes
host mapping, power, clock, transfer, timeout, GPT validation and node errors.

#### v38 package and hashes

Run #66 passed and uploaded the kernel and diagnostic disk. The archive
digest matched GitHub and the kernel matched the enclosed `SHA256SUMS`.
The local installer was built separately. See the [subsequent phone result](#v39-hfsx-lookup-test).

| Item | Bytes | SHA-256 |
| --- | ---: | --- |
| CI archive 16782428517 | 73,542,432 | `a66e7186f830855742e70f0e1bb50bc0d526024eb6f5466ce4bbdaebdafe2900` |
| `kernel.development.a5xelte` | 16,333,112 | `97938d0f9ccd7e17f10f15b34047db37d611afa8e5bec8725bb1d68073154886` |
| `jackpotlte-root.cdr` | 8,388,608 | `4496d1d1d66968ba0109d68b96e00f8db5435977425ad852a717ad89f44953bc` |
| Diagnostic PID 1 | 16,635 | `020bf899536782004f71871c884521573047ec4cc04fad80e38440715292e26b` |
| SWEETXNU payload | 24,710,608 | `1682068536f5d4e6fbecbe7b3cd6a2abaa5c809f197addf11954afc2e5854757` |
| BOOT image | 25,634,832 | `c5592a5bad9c5ef26d262b373c4aa43d4e229bdeff06a6529c36bf6cc56b7f45` |
| `outputs/jackpotlte-xnu-v38-openfix-twrp.zip` | 6,363,487 | `488296044935e4cddb61bd0d6f067a90f6b975029a038aed9dec9dbec512d563` |

#### v38 hardware check

The local test keeps the v34 shim and DTBH, v28 ADT, HFS+ diagnostic root
and v37 PID 1 program. Boot arguments remain
`debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT`.
The installer **replaces BOOT**. Keep recovery access and a restorable
off-device BOOT backup. The local experimental backup is not stock firmware.
No USERDATA write or wipe is needed. Capture both lines of the installer's
BOOT readback hash and a full-screen photo after at least two heartbeat
intervals. The installer hashes the written image length only.

| Observation | What to check next |
| --- | --- |
| 243 then a panic | Capture PC, LR, ESR, FAR and registers together with the readback. Symbolicate against that exact kernel. |
| 244 `v38 PID 1 console open entered` and successful 245 | The console trace got past the v37 fault and the open succeeded. |
| 265 or 266 between 245 and 246 | 265 means the bounded block node was registered. For 266 record the full setup error, even if 270 later appears. |
| 247 and 251 success | Diagnostic console and initial heartbeat work. This precedes the storage read. |
| 265 then 269 OPEN FAIL | Check devfs visibility and block open. For READ FAIL, record 267 and 268 if present. For DATA MISMATCH check sector order and the header fields. |
| 269 `PID 1 BOOT 4K PASS` and 270 `PID 1 heartbeat resumed` | The diagnostic recognized the expected BOOT layout and continued after the read. A heartbeat by itself is insufficient. |

The diagnostic checks selected fields within the 4 KiB buffer. Only the
installer's full readback identifies the BOOT image. Neither check proves
an HFSX mount from eMMC or Apple userland execution.

#### v38 host verification

Run with Python assertions enabled and Unicorn 2.1.4 for the first three
commands. Supply the unpacked development kernels, the static diagnostic
Mach-O and the locally packed BOOT image. The parser reads the Mach-O symbol
table and slides addresses into emulator memory. It never patches a kernel.

```sh
python tools/check_jackpotlte_console.py "$KERNEL65" --reproduce-v37
python tools/check_jackpotlte_console.py "$KERNEL66"
python tools/check_jackpotlte_diag.py "$DIAG" "$BOOT38"
python tools/check_jackpotlte_emmc.py
```

The first command reproduces the exact fault PC, return address and null
argument. The second executes the linked open wrapper with simulated VFS
operations, including the real ARM64 `copyinstr` and `_bcopyinstr`. It also exercises
the compiled write markers. Process identity, boot arguments, VM validation,
write completion, stored probe status and the screen are simulated. The last
two commands exercise the diagnostic and C parser/strategy separately.
All 33 host cases passed, covering nine open scenarios, five write scenarios,
nine PID 1 paths and ten synthetic disk cases. At `0xfffffff0074a445c` the
new caller uses `mov x3, sp` before the call at `0xfffffff0074a4464`.
The simulated console open produced 244 and 245. Simulated storage outcomes
included PASS, OPEN FAIL, READ FAIL, DATA MISMATCH and a short result write.
These simulations omit hardware timing, MMIO, real VFS behavior and the
recovery installer. See the [v38 phone observations](#v39-hfsx-lookup-test).

The [package checker](../tools/check_jackpotlte_package.py) rebuilt the
payload from the exact CI inputs, compared all 11 segments including md0
and verified the BOOT ID, shim, DTBH, ZIP CRCs and installer template.
With the pinned donor tools available under `work/references/s8`, run

```sh
python tools/check_jackpotlte_package.py outputs/jackpotlte-xnu-v38-openfix-twrp.zip outputs/jackpotlte-ci66 outputs/jackpotlte-xnu-v34-devfs.img outputs/jackpotlte-v28-emmc.adt outputs/v37-diag-init.mach --name 'v38 A530N PID 1 open fix HFS+'
```

The original 8 MiB HFSX experiment, `jackpotlte-v38-hfsx-checked.cdr`,
was separate from the photographed v38 HFS+ root. Retire that fixture.
The stricter inspector found the same absent root folder count as on the
16 GiB image. [The builder](../tools/build_jackpotlte_hfsx_fixture.py) now
sets it on a private copy before verifying the completed disk.

### v39 HFSX lookup test

**Phone evidence from December 15.** IMG_1146 identifies v38 at 261.
Stages 263 and 264 show successful CRC checks for the primary GPT header
and entries and detection of a 32 MiB BOOT. Stage 265 reports the bounded
read-only node ready. The RAM disk root mounted and 254 confirms devfs.
IMG_1145 shows v38 at 244, console success at 245 and 247, heartbeat at
251, a block read at 267–268, `PID 1 BOOT 4K PASS` at 269 and
`PID 1 heartbeat resumed` at 270. This clears the photographed v37
fault. The two 239/240 pairs give no errno. The photographs contain no
installer hash or sustained timing measurement. PID 1 is the test binary.

**v39 comparison trial.** Keep the v38 package available for comparison.
The v39 TWRP ZIP replaces BOOT on the SM-A530N. Keep recovery access
and a known-good off-device BOOT backup. No data wipe or USERDATA write.
Record both installer hash lines and photograph the display after the
second heartbeat. The framebuffer wraps. Look for labels in this order.

| Stage | Expected result | If it differs |
| --- | --- | --- |
| 261 | The version label says v39 | Check BOOT readback before diagnosing the new disk. |
| 188–195, 254 | RAM disk mounts, root vnode and devfs work | Capture the mount error or panic, including PC/LR. |
| 244, 245, 247, 251 | v39 console label, open, write and first heartbeat | Record the last successful call. |
| 271 | `v39 HFSX CASE PASS` | `CASE FOLDED` means both names opened. `EXACT FAIL` means the correct name failed. `LOOKUP ERROR` means an exact-name close error or an unexpected variant errno. A report write failure leaves the case result unknown. |
| 269, 270 | `PID 1 BOOT 4K PASS`, then `PID 1 heartbeat resumed` | Check the [v38 storage labels](#v38-hardware-check) even if 271 passed. |

PID 1 opens `/sbin/launchd` read-only, closes it, then expects
`/sbin/Launchd` to fail with ENOENT. It continues to the unchanged BOOT
test on all reported outcomes. The separate HFS+ CI control should fold
the names. The local HFSX fixture has catalog key comparison type 0xbc
as used by the [Apple implementation](https://github.com/apple-oss-distributions/hfs/blob/31d5ec238dfab485e78a9a30b8b92d13e8914f03/core/hfs_vfsutils.c#L414-L425).
Both roots use the same static executable. Neither contains iOS.

#### v39 package and verification

[Build #67](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49454598693)
passed at `0d4b59f22e8d1501bbdc8997355b54b231841587`. The archive digest
matches GitHub and the kernel matches the enclosed `SHA256SUMS`. The
static PID 1 built locally matches the CI executable byte for byte.
The local TWRP ZIP uses the v34 loader and DTBH, v28 ADT, v39 kernel
and the separate HFSX md0. See the [v39 device result](#v39-device-result).

| Item | Bytes | SHA-256 |
| --- | ---: | --- |
| `CI archive 16839989707` | 73,704,258 | `24540ebf9028acf2c519ef77df0a59377a53a6308fbfca9ec5e9d427f135f125` |
| `kernel.development.a5xelte` | 16,333,112 | `0da390bc9b1b1d3ed78bd36f67965f880a84c73716cde0d66e4e4776cf04a989` |
| `jackpotlte-diag.mach` | 16,635 | `b81ba2ed9dd7a12a54faeee6ca326c56657e195bb70b09e6091b00a5bc9f5cc6` |
| `jackpotlte-v39-hfsx.cdr` | 8,388,608 | `9938320a517c31aebb6f4bd61c1503764f7cd20863247165b914eb8843512c6a` |
| `jackpotlte-xnu-v39-hfsx.payload` | 24,710,608 | `d6b3265c1101f9ea2f67cae182c23775feda6246040189a1326cfc9268406f25` |
| `jackpotlte-xnu-v39-hfsx.img` | 25,634,832 | `da6c90331dd4934f3b0c91464ce137bbb9399dc5d7a8eb5de87a871566640ca7` |
| `jackpotlte-xnu-v39-hfsx-twrp.zip` | 6,363,329 | `5c99de3e690ec07ec730a0f51242e14361e35555b6b4ff8332640e247d6b439e` |

**Hardware readback.** The expected TWRP lines for this exact BOOT are

```text
da6c90331dd4934f3b0c91464ce137bb
b9399dc5d7a8eb5de87a871566640ca7
```

**Build locally.** Unpack the CI archive in `outputs/jackpotlte-ci67`.
On Linux with hfsprogs, guestfish and Python, create a new disk and
copy the CI executable into the location used by the checks. With the
pinned S8 reference tools under `work/references/s8`, use the same
v34 and v28 inputs as v38. Use a fresh output directory layout or
unused candidate names. Creation times and volume IDs can change the
disk, BOOT and ZIP hashes on rebuild. Use that build's own manifest.

```sh
cp -n outputs/jackpotlte-ci67/jackpotlte-diag.mach outputs/v39-diag-init.mach
python3 tools/build_jackpotlte_hfsx_fixture.py outputs/v39-diag-init.mach outputs/jackpotlte-v39-hfsx.cdr
python3 tools/mkpayload_jackpotlte.py \
  outputs/jackpotlte-ci67/kernel.development.a5xelte \
  outputs/jackpotlte-v28-emmc.adt \
  outputs/jackpotlte-xnu-v39-hfsx.payload \
  --cmdline 'debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT' \
  --ramdisk outputs/jackpotlte-v39-hfsx.cdr
python3 tools/a530n_boot.py pack \
  outputs/jackpotlte-xnu-v34-devfs.img \
  outputs/jackpotlte-xnu-v34-devfs-loader.img \
  outputs/jackpotlte-xnu-v39-hfsx.img \
  --ramdisk outputs/jackpotlte-xnu-v39-hfsx.payload
python3 tools/make_twrp_v12_zip.py \
  --boot outputs/jackpotlte-xnu-v39-hfsx.img \
  --output outputs/jackpotlte-xnu-v39-hfsx-twrp.zip \
  --name 'v39 A530N HFSX case test'
python3 tools/check_jackpotlte_package.py \
  outputs/jackpotlte-xnu-v39-hfsx-twrp.zip \
  outputs/jackpotlte-ci67 \
  outputs/jackpotlte-xnu-v34-devfs.img \
  outputs/jackpotlte-v28-emmc.adt \
  outputs/v39-diag-init.mach \
  --name 'v39 A530N HFSX case test' \
  --hfsx outputs/jackpotlte-v39-hfsx.cdr \
  --source-commit 0d4b59f22e8d1501bbdc8997355b54b231841587 \
  --run-id 49454598693 \
  --manifest outputs/jackpotlte-xnu-v39-hfsx.json
```

**Host checks.** With Unicorn 2.1.4 and assertions enabled, run

```sh
python3 tools/check_jackpotlte_console.py outputs/jackpotlte-ci67/kernel.development.a5xelte
python3 tools/check_jackpotlte_diag.py outputs/v39-diag-init.mach outputs/jackpotlte-xnu-v39-hfsx.img
python3 tools/check_jackpotlte_hfsx.py outputs/jackpotlte-v39-hfsx.cdr outputs/v39-diag-init.mach
python3 tools/check_jackpotlte_emmc.py
python3 tools/check_jackpotlte_installer.py outputs/jackpotlte-xnu-v39-hfsx-twrp.zip \
  --name 'v39 A530N HFSX case test'
```

- All 20 linked console cases, 13 PID 1 cases and 10 synthetic disk
  cases passed. They simulate dependencies including the VFS, syscalls
  and storage. They do not exercise the phone's HFS driver.
- Guestfish mounted each disk read-only. Both spellings opened on the
  HFS+ control. Only the exact spelling opened on HFSX. The diagnostic
  hashes were identical. The fixture tests detected damaged fields,
  a changed catalog comparison mode and an altered executable.
- The package checker verified all 11 segments, the full BOOT header,
  padding, BOOT ID, installer and ZIP CRCs. It rejected the HFS+ control
  supplied as HFSX and two repacked samples with a changed header byte
  or a changed padding byte. The original v38 package still passed.
- The Linux [installer simulation](../tools/check_jackpotlte_installer.py)
  passed five cases. It substitutes a temporary regular file and mock
  recovery properties, keeps the tail intact with `conv=notrunc`, and
  runs the matching repository template. Wrong device, wrong size and
  bad image hash stopped before the test copy. Injected corruption
  failed readback. A good copy printed the two expected lines. This
  leaves TWRP, real block discovery and boot behavior untested.
- The local `outputs/jackpotlte-xnu-v39-hfsx.json` records nine component
  digests and sizes. Run and commit are supplied to the checker. Compare
  both with GitHub's artifact metadata before using an unfamiliar build.

#### v39 device result

**December 15, 2026.** IMG_1149 identifies v39 at 261. Stages 263–265
confirm both GPT checks and the bounded BOOT node. Stages 189 and 254
confirm the root mount and devfs. IMG_1148 identifies v39 at 244 and
shows 251, 271 `v39 HFSX CASE PASS`, 267–268, 269 `PID 1 BOOT 4K PASS`
and 270 `PID 1 heartbeat resumed`. This demonstrates case-sensitive
lookup on the HFSX RAM disk and a separate read of BOOT. The tester
reports reliable operation. The photos provide no boot count, uptime
measurement or installer hash. They do not show an eMMC root mount.

The v39 disk starts at BOOT byte 16,358,736, which is 336 bytes into
a 512-byte sector. Keep v39 as a control. The v40 image intentionally
aligns the disk at a different offset.

#### Reference port

The [Renoir image notes](https://github.com/oosexgang/hakios-xnu-kernel/blob/e0a081abc507a8856b09576efbfb901dfc7497de/Documentation/images.md)
inspired the local JSON manifest. Record the build commit, boot arguments
and component digests alongside the package. Verify the actual bytes with
the package checker. The reference's UEFI packaging and Qualcomm hardware
differ from the A8's Samsung BOOT and Exynos loader.
The [Renoir boot log](https://github.com/oosexgang/hakios-xnu-kernel/blob/e0a081abc507a8856b09576efbfb901dfc7497de/Documentation/darwin26-boot.md)
reports Apple launchd treating `rd=md0` as restore mode. That observation
comes from another Darwin release. Check this independently when testing
20H392. The current A8 static PID 1 does not run Apple launchd.

### v40 eMMC root trial

**Mounted on the phone.** See [device evidence and a display limitation](#v40-device-result).
This test asks whether XNU can mount
HFSX using the A8 block driver and run PID 1 from that filesystem.
v39 mounted md0 and read the BOOT header separately. v40 uses
`debug=0x14 cpus=1 keepsyms=1 rd=a8hfsx` and has no md0 fallback.
The diagnostic at `/sbin/launchd` is a static test executable. The
16 GiB iOS 16.7.16 filesystem remains on the host.

**Before testing on the SM-A530N**, keep working TWRP recovery and a
known-good BOOT backup off the phone. The installer **writes BOOT**
and checks the image-length readback on the 32 MiB mmcblk0p12.
Read-only describes the XNU driver. This trial needs no data wipe,
repartitioning or USERDATA write. Keep the v39 control available.
Record both TWRP lines and the full screen, including any panic PC/LR.
The expected readback for this exact local BOOT is

```text
a1ad5f4d34fa5bca4c0d660b3eb59d29
da42867c243ec0ed68e2bec29caaaa1b
```

The framebuffer wraps. Read by message and call order. The table
records the messages the kernel requests. **v40 hides 272–280.**
Only v41 or later can display those results. A resumed heartbeat
can follow a failed check.

| Stage | Expected evidence | How to interpret a stop or error |
| --- | --- | --- |
| 272 | `v40 locating read-only BOOT slice` | Hidden on v40. If present alone on v41, check the controller mapping, partition slot and GPT. |
| 273, 274 | BOOT GPT OK, then `HFSX primary and alternate headers OK` | A header read failure and a header mismatch have separate labels. Check the exact image before changing the driver. |
| 275 | `v40 eMMC HFSX 8 MiB root selected` | Registration succeeded. This message repeats on the first PID 1 console write. |
| 188, 277, 278, 189 | Mount starts, first root read starts and succeeds, mount returns successfully | Record stage 279 for a rejected write, out-of-range read or I/O error. Stage 276 reports a mount failure and errno category. |
| 254, 244–245, 247, 251 | devfs, v40 eMMC console open, console write and heartbeat | A stop after mount and before 244 points to the path through devfs, exec or the first console call. |
| 271 | `v40 HFSX CASE PASS` | The [v39 lookup outcomes](#v39-hfsx-lookup-test) still apply. |
| 280 | `PID 1 root file 4K PASS` | Capture any open failure, read failure, mismatch or failed report. Stage 269 belongs to the BOOT header test. |
| 270 | `PID 1 heartbeat resumed` | A further heartbeat write succeeded. The display stops logging repeated ticks. |

The [payload builder](../tools/mkpayload_jackpotlte.py) puts the disk
at bytes [16 MiB, 24 MiB) relative to the **start of BOOT**. The Android
initrd carries the bytes after the ADT with zero padding. No SWEETXNU
segment maps them and the ADT has no RAMDisk property. The
[loader](../shim/jackpotlte/xnu_loader.c) copies the segments and ADT.
A `RAMDisk device check complete` marker only records that the check ran.

The [driver](../tools/jackpotlte_emmc.c) checks the primary GPT header
and entry array CRCs, BOOT at slot 12 and its size of 65,536 sectors.
It checks matching HFSX headers at sectors 2 and 16,382 relative to the
slice, then publishes a root-only block node for 16,384 sectors. This
mode has no raw character node. The [diagnostic](../shim/jackpotlte/diag-init.S)
reopens its own file using VFS and compares the first 4096 bytes against
the page containing the running code. That read may be cached.
After a pass, verify actual storage geometry and the alternate header
location before planning a [full root trial](#full-root-checks-on-2026-12-15).

#### v40 package and verification

[CI #68](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49458667625)
passed at `3fc0f49d3914876459756078d865718e83cfdda2`. GitHub's archive
digest matched the download and the kernel matched `SHA256SUMS`.
The locally assembled eMMC PID 1 matched the CI executable byte for byte.
Use the eMMC executable for this test. The CI HFS+ disk contains
the earlier BOOT-header diagnostic.

| Item | Bytes | SHA-256 |
| --- | ---: | --- |
| `CI archive 16842433315` | 73,749,504 | `9fdffe13f8db8b031f363a09cdd39f482ecc66c5f01ee04a1251dad5c10353ad` |
| `kernel.development.a5xelte` | 16,333,344 | `c4f111cba9bbd630c7dd58976c25374d17d3d5955100bc025a9baf6af4377fde` |
| `jackpotlte-emmc-init.mach` | 16,635 | `793c92e0058e2b637233c47e41667d66193795522748347a3a1a01f954f971cf` |
| `jackpotlte-v40-hfsx.cdr` | 8,388,608 | `c902dd2ed2a4c8367b8c9663e3c696ef5106b7f5cc17e1fbe2c7f184e38f7a41` |
| `jackpotlte-xnu-v40-emmc-root.payload` | 25,124,864 | `64b882003141fcf2f5c29317f1e7168d99ab4b593ad7d27d2b8ace85f64b3a4c` |
| `jackpotlte-xnu-v40-emmc-root.img` | 26,048,528 | `a1ad5f4d34fa5bca4c0d660b3eb59d29da42867c243ec0ed68e2bec29caaaa1b` |
| `jackpotlte-xnu-v40-emmc-root-twrp.zip` | 6,364,047 | `13316685422b453c5a68aad8c640e50b2f8e43d1630128037fa491f932d804ea` |

Use the same Linux dependencies and reference tools as the
[v39 build](#v39-package-and-verification), plus a C compiler and
Unicorn 2.1.4 for tests. Unpack the CI files under `outputs/jackpotlte-ci68`.
Use fresh output names when rebuilding. Creation times and volume IDs
can change the digests. Check the new manifest against that build.

```sh
set -eu
ci=outputs/jackpotlte-ci68
kernel=$ci/kernel.development.a5xelte
init=$ci/jackpotlte-emmc-init.mach
disk=outputs/jackpotlte-v40-hfsx.cdr
base=outputs/jackpotlte-xnu-v34-devfs.img
adt=outputs/jackpotlte-v28-emmc.adt
out=outputs/jackpotlte-xnu-v40-emmc-root
label='v40 A530N read-only eMMC HFSX root'

python3 tools/build_jackpotlte_hfsx_fixture.py "$init" "$disk"
python3 tools/mkpayload_jackpotlte.py "$kernel" "$adt" "$out.payload" \
  --emmc-fixture "$disk" --base-boot "$base" --emmc-init "$init"
python3 tools/a530n_boot.py pack "$base" outputs/jackpotlte-xnu-v34-devfs-loader.img \
  "$out.img" --ramdisk "$out.payload"
python3 tools/make_twrp_v12_zip.py --boot "$out.img" --output "$out-twrp.zip" --name "$label"
python3 tools/check_jackpotlte_package.py "$out-twrp.zip" "$ci" "$base" "$adt" "$init" \
  --name "$label" --hfsx "$disk" --emmc-root \
  --source-commit 3fc0f49d3914876459756078d865718e83cfdda2 \
  --run-id 49458667625 --manifest "$out.json"
python3 tools/check_jackpotlte_emmc.py --boot "$out.img"
python3 tools/check_jackpotlte_root.py "$kernel" "$out.img"
python3 tools/check_jackpotlte_console.py "$kernel"
python3 tools/check_jackpotlte_diag.py "$init" "$out.img"
python3 tools/check_jackpotlte_hfsx.py "$disk" "$init"
python3 tools/check_jackpotlte_installer.py "$out-twrp.zip" --name "$label"
```

**Host results on December 15**

- The package check passed on Windows and Linux. It rebuilt all ten
  segments and checked the ADT, padding, disk placement, BOOT, installer
  and ZIP. All nine manifest digests matched. The v39 package still passed.
  Read-only guestfish inspection of the slice extracted from the ZIP
  found the exact name, rejected the case variant and matched the CI hash.
- The C harness passed ten existing cases and twelve BOOT slice cases.
  Four full passes matched independent reads, using 4 KiB and 64 KiB
  requests at 512 and 4096 byte block sizes. Negative cases include bad
  headers, GPT errors, timeouts, boundary crossings and write refusal.
- The [ARM64 test](../tools/check_jackpotlte_root.py) ran the linked
  root selector and first strategy read. The valid path reached
  272–275 and 277–278. Wrong GPT slot, bad entries CRC, mismatched
  alternate header, failed node creation and bad ADT registers stopped
  before publication. The test substitutes sector reads and kernel services.
- The v40 kernel passed 32 simulated console cases, including md0
  regressions. The v40 diagnostic passed 11 syscall cases including
  corruption at bytes 0, 2048 and 4095. The v39 regressions passed
  20 console and 13 diagnostic cases. The HFSX corruption tests and five
  installer simulations passed. All installer writes targeted temporary
  regular files. The tests exclude real eMMC timing, XNU HFS mount
  behavior, recovery and a full boot.

### v40 device result

**December 15, 2026.** IMG_1151 shows root selection (206–207),
mount (188–189), root vnode setup (192–193), devfs and BSD startup.
The wrapped screen in IMG_1150 and IMG_1151 identifies `v40 eMMC`
at 244 and shows the console opening and writing, heartbeat (251),
`v40 HFSX CASE PASS` (271) and `PID 1 heartbeat resumed` (270).
Together with the absence of an md0 fallback in this build, that is
evidence of the static PID 1 running from the eMMC-backed HFSX volume.
The tester reports reliable operation. The photos do not measure uptime
or repeat count. A [later TWRP readback](#measured-recovery-layout)
independently matched the v40 image.

**The 4 KiB comparison is unresolved.** The linked v40 `sweet_early_mark`
returns for stages above 271. This hid 272–280, including the driver
messages and both the good and bad outcomes of the file check. Either
outcome permits 270. The earlier console tests intercepted calls before
the range check. The [new regression test](../tools/check_jackpotlte_console.py)
also runs the compiled formatter, captures the characters and checks row
advance with a simulated framebuffer and display registers. It reproduces
the cutoff in the kernel from run #68.

### v41 iOS loader trial

**Question for the phone** — Can the mounted volume supply a dynamic
Mach-O and its interpreter, and can the new image issue a BSD syscall?
Keep `rd=a8hfsx` and the same read-only 8 MiB BOOT slice. The HFSX header
now describes three regular files and five folders excluding the root.
The static [PID 1](../shim/jackpotlte/diag-init.S) stays at `/sbin/launchd`.
Only if both checks pass does it fork once. Its child calls `execve` on
`/sbin/a8launchd` with a single argument and an empty environment.
The parent polls `wait4(WNOHANG)` on later heartbeats and retries EINTR.
An exec error exits the child with 127. The parent reports exit versus
signal without printing a numeric status. The kernel traces the first 64
PID 1 writes at most, so a late exit may be invisible.

The private test uses the unmodified arm64 launchd and dyld from the
staged iPhone10,6 iOS 16.7.16 (20H392) root. The [builder](../tools/build_jackpotlte_hfsx_fixture.py)
and [inspector](../tools/inspect_jackpotlte_hfsx.py) check their sizes
and SHA-256 digests. The executable requests `/usr/lib/dyld`,
`/usr/lib/libSystem.B.dylib` and `/usr/lib/libobjc.A.dylib`. The last
two and the 3,330,359,296-byte cache set are absent. Early failure is
expected. The child has a different PID and path from normal launchd.
Even a successful exec cannot establish launchd service startup or
SpringBoard. Keep the inputs, root, payload, BOOT and ZIP private.

| Stage | What to look for | What the evidence supports |
| --- | --- | --- |
| 272–275, 277–278 | v41 BOOT selection and first strategy read | Use the [root table](#v40-emmc-root-trial) with v41 labels. Capture 274, 276 or 279 errors. |
| 189, 244–245, 251 | Mount returns successfully, v41 console opens and heartbeat succeeds | The static parent is running. |
| 271, 280 | `v41 HFSX CASE PASS`, then `PID 1 root file 4K PASS` | Both tests passed. On failure record the message and expect no fork. The 4 KiB read can be cached. |
| 281 | `PID 1 fork succeeded` or failure | Parent's fork result. Child messages may appear first. |
| 282 | `v41 child execve entered` | The child entered the exec syscall. |
| 283, 284 | `child load_dylinker entered` and mapping result | A successful mapping alone does not prove the interpreter ran. |
| 285 | `child execve returned success` or errno category | Check the exact error and any later exit. |
| 286 | `a8launchd first BSD syscall` | A BSD syscall reached XNU under the new process name. The marker does not identify the syscall. |
| 287, 288 | Shared region check or shared cache map request | Entry into a syscall. Neither confirms an available cache. |
| 289 | `child abort_with_payload entered` | The child requested an abort. Record earlier messages too. |
| 270, 290 | Resumed heartbeat and child exited, signaled or wait failed | The parent can stay alive after the child fails. The screen wraps and repeated ticks are quiet. |

Capture the full screen after roughly 20 seconds, including the lines
above and below the wrap. A panic needs the message and PC/LR. A stop
before 282 calls for checking the parent tests and fork. After 285 success
without 286, check the user entry point, initial stack, commpage and
exception path. After 286, use the cache and child outcome to decide
what to test next. Preserve USERDATA. A larger storage trial requires
independent geometry checks and separate authorization.

#### v41 device result

On December 17, IMG_1191 and IMG_1192 showed the same v41 trace. Read
the wrapped screen from 208 through 237, then continue at 238 at the top.
The two views do not establish two separate boots.

- 272–275, 277–278, 189 and 254 show BOOT selection, a successful first
  read, root mount and devfs. The v41 diagnostic PID 1 reached the console.
- 271 and 280 both passed. The parent forked (281). The child entered
  exec (282) and the kernel mapped dyld (283–284).
- 285 read `child execve EACCES`. At 270 the parent resumed its
  heartbeat. At 290 it reported `child signaled and reaped`. The signal
  number is unknown. There is no 286 or evidence that dyld issued a
  syscall. Neither a missing cache nor a specific policy failure is
  established by these messages.
- TWRP readback of the first 26,048,528 bytes matched the v41 BOOT
  digest below. The separate off-device backup
  `outputs/jackpotlte-v41-confirmed-boot-32MiB-readback.img` matched the
  phone's full 33,554,432-byte BOOT SHA-256
  `31e281aab2d96e84f65a19caf8c1f90c782d1afb09dec9f7a55704a2e39b45ca`.
  This backup restores a diagnostic environment.

#### v41 package and verification

[Run #69](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49540062069)
built commit `a04428ecec0c1321154bc842e22507d2df2f9417`. The downloaded
archive matched GitHub's SHA-256 `3cc01819aa6732cad9c3e54b89fcd906dbdff2e42561d793362c2e694d396d5a`.
The kernel matched `SHA256SUMS`. The local init matched the eMMC CI
binary byte for byte. The ordinary CI disk uses a different init.
The full iOS volume remains separate. See the [device result](#v41-device-result).

The local TWRP ZIP replaces BOOT on the **SM-A530N**. Keep a known-good
off-device BOOT backup and working recovery. The installer checks the
device codename, BOOT path, size, image hash and image-length readback.
It does not wipe or install the full root. Keep the package private.
Capture both readback lines for this build.

```text
b9b812b4cdbbbe9ece2be87de23f71be
3c500cd4b6d7359850ee09a79f96a1ee
```

| Local file | Bytes | SHA-256 |
| --- | ---: | --- |
| `kernel.development.a5xelte` | 16,333,640 | `64c10da7a85a75858466a460ad7263954104161be00b2cc6f71928f24e80c6ab` |
| `v41-emmc-init.mach` | 16,635 | `4f00d2bd1b93d9ef1ae1e8dc5c99aadd79261f17aa80ee62e1135f5d489532a0` |
| `/sbin/a8launchd` | 541,600 | `12370e5ee35bf28ae479b6c4b4455f4f4693ab803e37c5eb3032537c18cac61c` |
| `/usr/lib/dyld` | 922,912 | `5806834564fe6462ae981d0915d612b1eb2f6f168822b5d278bee56254933757` |
| `jackpotlte-v41-hfsx.cdr` | 8,388,608 | `f35d46df28f2047d8a71e70abfd300181c5460984bcfd1289cd769e513404b6c` |
| `jackpotlte-xnu-v41-emmc-root.payload` | 25,124,864 | `7aed667dcc42026cfa75c5fc1e615d1b40a398e2cfc5fe6116b0882859a8bed1` |
| `jackpotlte-xnu-v41-emmc-root.img` | 26,048,528 | `b9b812b4cdbbbe9ece2be87de23f71be3c500cd4b6d7359850ee09a79f96a1ee` |
| `jackpotlte-xnu-v41-emmc-root-twrp.zip` | 6,888,584 | `98aa7b2d0106c8d18a5a2bf965443fae573ad9db434682c0156ccab72e13d11c` |

**December 16 host checks** — Windows and Linux rebuilt the ten payload
segments and checked the BOOT layout and ZIP. A read-only Linux guest
mount of the slice extracted from the ZIP matched all three hashes
and rejected the case variant. Altering either iOS executable failed
inspection. The C storage harness passed 22 cases. The linked ARM64
root selector passed six. All five installer simulations used temporary
files. No test wrote a phone partition.

The linked renderer accepted 270–290 and 999 and rejected 1000.
The exec wrapper preserved nine simulated results for each of four
process and root combinations. The diagnostic passed 17 simulated
syscall scenarios. The [loader test](../tools/check_jackpotlte_dyld.py)
ran the two local Mach-O files with dyld at two addresses, a synthetic
stack and a zeroed commpage. At both addresses the first trap was
`mprotect` for dyld's `__DATA_CONST` at offset `0x6798`. The emulator
stopped at the trap. This does not test XNU's real exec or page mappings.

To reproduce with fresh output paths, use the same host prerequisites
as v40. Supply the local `launchd` and `dyld` under `work/v41`.
The filesystem and ZIP metadata can change on rebuild. Use that
build's own manifest for the readback.

```sh
set -eu
ci=outputs/jackpotlte-ci69
kernel=$ci/kernel.development.a5xelte
init=$ci/jackpotlte-emmc-init.mach
disk=outputs/jackpotlte-v41-hfsx.cdr
base=outputs/jackpotlte-xnu-v34-devfs.img
adt=outputs/jackpotlte-v28-emmc.adt
out=outputs/jackpotlte-xnu-v41-emmc-root
label='v41 A530N private iOS 16 loader test'

python3 tools/build_jackpotlte_hfsx_fixture.py "$init" "$disk" --ios-bin work/v41
python3 tools/check_jackpotlte_dyld.py work/v41
python3 tools/mkpayload_jackpotlte.py "$kernel" "$adt" "$out.payload" \
  --emmc-fixture "$disk" --base-boot "$base" --emmc-init "$init"
python3 tools/a530n_boot.py pack "$base" outputs/jackpotlte-xnu-v34-devfs-loader.img \
  "$out.img" --ramdisk "$out.payload"
python3 tools/make_twrp_v12_zip.py --boot "$out.img" --output "$out-twrp.zip" --name "$label"
python3 tools/check_jackpotlte_package.py "$out-twrp.zip" "$ci" "$base" "$adt" "$init" \
  --name "$label" --hfsx "$disk" --emmc-root \
  --source-commit a04428ecec0c1321154bc842e22507d2df2f9417 \
  --run-id 49540062069 --manifest "$out.json"
python3 tools/check_jackpotlte_emmc.py --boot "$out.img"
python3 tools/check_jackpotlte_root.py "$kernel" "$out.img"
python3 tools/check_jackpotlte_console.py "$kernel"
python3 tools/check_jackpotlte_diag.py "$init" "$out.img"
python3 tools/check_jackpotlte_hfsx.py "$disk" "$init"
python3 tools/check_jackpotlte_installer.py "$out-twrp.zip" --name "$label"
```

### v42 file-backed iOS root

**December 17, 2026. Host-tested only.** The v42 snapshot below predates
the [verified file transfer and v44 trial](#v44-full-root-exec-trace).

#### Measured recovery layout

TWRP on the SM-A530N reported `jackpotlte`. The primary GPT header and
entry-array CRCs matched. Recovery readback of the first 26,048,528 bytes
of BOOT matched v40 SHA-256
`a1ad5f4d34fa5bca4c0d660b3eb59d29da42867c243ec0ed68e2bec29caaaa1b`.
The full partition was backed up locally as
`outputs/jackpotlte-v40-confirmed-boot-32MiB-readback.img` and checked
against an independent device-side hash. This restores an experimental
diagnostic environment. The original Samsung system is a separate recovery concern.

| Measurement | Read-only observation |
| --- | --- |
| BOOT | p12, LBA 145408–210943 inclusive, 33,554,432 bytes |
| USERDATA | p25, LBA 8480768–61057023 inclusive, 26,919,043,072 bytes |
| Mounted /data | Direct ext4, 6,572,032 blocks of 4096 bytes, 512-byte inodes, 8,176 inodes per group |
| Root directory | Inode 2, one 4096-byte extent, extents flag, no index or encryption flag |
| Available using statfs | 24,473,038,848 bytes (22.79 GiB) before staging |
| Image | `/data/a8ios16.img` absent. No partition write or file transfer performed. |

The [recovery survey](../tools/check_jackpotlte_recovery.py) reads only
from a single USB TWRP device. It checks the model, mount, partition, size,
geometry, superblock, group descriptor, root inode and free space.
`--verify` additionally requires the file and hashes it in recovery.
This check does not prove its extents are supported or that /data will
be clean at the next boot. The December 17 mounted snapshot had
`RECOVER` set. Running the linked selector on the PC with actual GPT and
superblock bytes rejected it at 292. A separate in-memory simulation
of clean unmount using the same directory metadata reached 293 and
reported the absent file. Neither test booted v42 or modified the phone.

#### Storage design

The [driver](../tools/jackpotlte_emmc.c) selects `rd=a8file` explicitly.
Its [ext4 reader](../tools/jackpotlte_ext4.h) locates one regular file
named `a8ios16.img` under the **root of the ext4 volume**. In recovery
that path is `/data/a8ios16.img`. The directory must remain a single
linear 4 KiB block. The file must be unencrypted, root-owned, single-link,
without group or other write permissions, exactly 16 GiB and fully
allocated. The reader accepts 256- and 512-byte inodes. Its extent
tree limits are depth two, 64 nodes and 2,048 initialized runs. It
rejects holes, overlapping physical ranges and unsupported metadata.
See the kernel documentation on [extent trees](https://www.kernel.org/doc/html/latest/filesystems/ext4/ifork.html)
and [metadata checksums](https://www.kernel.org/doc/html/latest/filesystems/ext4/checksums.html).

XNU exposes only the file as a read-only block device. There is no raw
character node, RAM disk fallback, ext4 mount or journal replay in this
mode. A selection error leads to a kernel panic. The reader checks
the HFSX header pair and header CRC32 `cffb4548`. This cannot authenticate
file contents. It does not check all allocation bitmaps or prove every
extent is disjoint from filesystem metadata. Use only a trusted clean
filesystem and independently verify the exact file SHA-256.

The [non-journaled test copy](#full-root-checks-on-2026-12-15) was later
staged as one regular file. **Never flash the raw HFSX file over p25,
format /data or clear journal flags.** A boot requires a verified image
and a clean unmount. A first full mount still leaves the single-core, 512 MiB memory
window, writable runtime paths, launch policy, graphics and input to test.

#### Build and host evidence

[Run #71](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49787560385)
built `d31e8946aaa2ed7b3a226f8f619d2e90f0ec3121`. It supersedes the
cancelled run #70, whose code assumed 256-byte inodes. The local BOOT
has ten kernel segments and the existing eMMC ADT, with no embedded
filesystem or installer.

| Item | Bytes | SHA-256 |
| --- | ---: | --- |
| CI archive | 73,660,381 | `a400847c0350cbaf659a4ae16cc9a05d1aa29210ed831160e3f39416da273cf4` |
| `kernel.development.a5xelte` | 16,334,264 | `94ff1eedd0a4f2d7b5136da5eb98daa95723dcc0fdd7c149d65b588fbbc4c9c5` |
| `jackpotlte-xnu-v42-ios-file.img` | 17,248,272 | `d27d31ffcb286019d2ec75a08fc656a3e8853730109c5ea6a078e3551a5ab621` |
| Required `ios16-root-ro-test.img` | 17,179,869,184 | `8d6c7cc54a795e6b730bd58a1b056948a0edd6869cf73522332ba29153deec32` |

- A temporary ext4 file matched the phone's block count, inode size and
  inodes per group. A Linux guest placed the HFSX file at the volume root
  as mode 0400, then unmounted it. All five read-only e2fsck passes succeeded.
- The C harness ran with AddressSanitizer and UndefinedBehaviorSanitizer.
  All 41,660 distinct pages matched at both logical block sizes (666,560
  sector reads). It rejected the wrong GPT slot, dirty or recovery-required
  ext4, damaged metadata and headers, timeout, invalid extents, writes and
  out-of-range reads.
- The linked ARM64 selector ran in Unicorn with a synthetic GPT at the
  measured start LBA. It read 259 pages across all 129 extents. Streaming
  all 16 GiB in logical order through the resulting extent map matched
  the source digest. Eight negative cases covered GPT, alternate header,
  node creation, MMIO configuration, filesystem state and the missing
  image. With valid checksums, a journal requiring recovery stopped at
  stage 292 and an absent filename produced `a8ios16.img missing` at 293.
  Hardware I/O, full XNU VFS and scheduling are outside this simulation.
- The [HFSX inspector](../tools/inspect_jackpotlte_hfsx.py) verified the
  SystemOS symlink, both hard-link paths per cache member, architecture,
  UUIDs and aggregate size of 44 files (3,330,359,296 bytes). It found
  libSystem and libobjc paths in the main cache. This uses Apple's
  [dyld cache format](https://github.com/apple-oss-distributions/dyld/blob/main/include/mach-o/dyld_cache_format.h).
  In-memory tests rejected a mismatched hard link and a changed subcache
  UUID. The checks do not establish that the cache will map on this kernel.
- The [BOOT verifier](../tools/check_jackpotlte_file_boot.py) rejected a
  v41 image given v42 inputs. In-memory changes to the ID, header, shim,
  payload and footer also failed verification.
- With a synthetic stack and commpage, real dyld reached the mprotect
  trap at two slide addresses for both executable names. Separate tests
  ran the linked formatter, 54 simulated exec outcomes and selected
  [CI #71 instruction sequences](../tools/check_jackpotlte_ci71.py)
  for root mode dispatch, loader results and syscall markers.

#### What a future v42 phone test needs to show

The full volume supplies Apple's `/sbin/launchd` as PID 1. Expect no
diagnostic parent heartbeat. Record the full wrapped screen in time order.

| Stages | Meaning |
| --- | --- |
| 291–293 | Locate p25, check clean ext4, then look up the image. Record the exact success or failure string. |
| 294–296 | Parse all extents, check both HFSX headers, then register the read-only block device. |
| 277–279, 189 | First root I/O and any later error. Only 189 confirms that vfs_mountroot succeeded. |
| 297–299 | Enter dyld load, report mapping result, then report exec return. Mapping alone does not prove execution. |
| 300 | First observed BSD syscall from PID 1 named launchd. The text distinguishes mprotect. |
| 301–303 | Shared region check, cache mapping request and its return status. Keep the errno label. |
| 304 | PID 1 entered abort_with_payload. Capture prior errors, panic text and PC/LR. |

#### Reproduce the offline checks

Use a fresh output basename. Set `root` to the unmodified local test
copy and `outer` to a disposable, clean ext4 **regular file** with a fully
allocated copy at its root. The temporary volume is not shipped. The
ARM64 tests need Unicorn and the donor ADT parser. The linked tests require the exact CI #71, #72 or #73 kernel digest
because instruction positions are specific to the build.

```sh
set -eu
ci=outputs/jackpotlte-ci71
kernel=$ci/kernel.development.a5xelte
base=outputs/jackpotlte-xnu-v34-devfs.img
adt=outputs/jackpotlte-v28-emmc.adt
out=outputs/jackpotlte-xnu-v42-ios-file
python3 tools/mkpayload_jackpotlte.py "$kernel" "$adt" "$out.payload" \
  --cmdline 'debug=0x14 cpus=1 keepsyms=1 rd=a8file'
python3 tools/a530n_boot.py pack "$base" outputs/jackpotlte-xnu-v34-devfs-loader.img \
  "$out.img" --ramdisk "$out.payload"
python3 tools/check_jackpotlte_file_boot.py "$out.img" "$ci" "$base" "$adt" --manifest "$out.json"
python3 tools/check_jackpotlte_console.py "$kernel"
python3 tools/check_jackpotlte_ci71.py "$kernel"
python3 tools/check_jackpotlte_dyld.py work/v41
python3 tools/test_jackpotlte_recovery.py
python3 tools/inspect_jackpotlte_hfsx.py "$root" --ios-cache
python3 tools/check_jackpotlte_emmc.py --root "$root" --outer "$outer" \
  --boot outputs/jackpotlte-xnu-v41-emmc-root.img
python3 tools/check_jackpotlte_root.py "$kernel" "$out.img" --outer "$outer" --root "$root" --full-hash
```

### v43 volatile iOS root

**December 17, 2026. Host tests only.** The [A5 reference](https://github.com/Floppikrob/ios-galaxy-s8/blob/04b41729e89f702261e5599dbe3677e8ee5f5ee3/A5XELTE_PROGRESS.md#L73-L75)
reported a launchd boot task failure when HFS refused a read-write
remount. The A8 has no matching panic yet. Treat that report as a
reason to test writable runtime paths independently. Keep v42 as a
read-only control. The [v42 prerequisites](#measured-recovery-layout)
apply to both versions. See [v44](#v44-full-root-exec-trace) for the later
staging and recovery checks.

#### What changes in v43

The [A8 block driver](../tools/jackpotlte_emmc.c) supports an opt-in
RAM overlay with `rd=a8file a8ram=1`. It still issues only reads to
the physical eMMC. Boot requires the same checked ext4 file, headers
and block map. The XNU root starts read-only. HFS can request a
read-write upgrade through the ordinary mount path. The driver
reports writable media through `DKIOCISWRITABLE`, which [Apple HFS
checks during mount](https://github.com/apple-oss-distributions/hfs/blob/31d5ec238dfab485e78a9a30b8b92d13e8914f03/core/hfs_vfsops.c#L1307-L1312).
The file-backed device has no raw character node.

The driver reserves 17,039,364 bytes before registration, including the
index and 32,768 sectors of 512 bytes. An unavailable allocation fails
selection. Each unique modified sector takes one slot. The strategy
mutex serializes lookup and updates. A request can write at most 64 KiB.
It checks bounds, checks space for all new sectors, and reads any short
tail before updating RAM. A failed request leaves its earlier sectors
unchanged. Overwrites of existing slots still work at capacity. A full
overlay returns `ENOSPC`. There is no eviction or writeback to the
underlying file. Sync completes in RAM. **All changes disappear at
restart**, including new files, settings and logs. The free-space value
reported by HFS is unrelated to available RAM slots. Running out of
slots can stop boot. The limit is an experimental choice within the
current 512 MiB XNU memory window.

| Marker | Interpretation |
| --- | --- |
| 291–295 | The shared v42 reader checks the image. The first line still says v42. |
| 305 | RAM allocation succeeded or failed. Capture the text. |
| 296 | Require `v43 volatile iOS root selected` for this test. The v42 message means read-only mode. |
| 306 | The first successful root write reached RAM. It does not identify the caller. |
| 307 | A RAM write failed. Record whether full, invalid range or another error. |
| 308–309 | XNU entered a root read-write update at VFS_MOUNT and reported its return status. A failure before VFS_MOUNT can omit both markers. |

The existing [loader markers](#what-a-future-v42-phone-test-needs-to-show)
still apply. Capture screen order, including any wrap. A completed
remount is separate from launchd jobs, display output and touch.

#### HFSX and RAM tests

- A disposable ext4 volume used the measured block count and inode
  geometry. Its mode 0400 image occupied 133 extents and passed all
  five read-only e2fsck phases on the outer filesystem.
- The [host C harness](../tools/check_jackpotlte_emmc.py) passed under
  AddressSanitizer and UndefinedBehaviorSanitizer. It checked 41,660
  pages twice at 512 and 4096 bytes per logical block. RAM tests cover
  collisions, partial writes, short-tail I/O failure, multi-sector
  out-of-space rollback, overwrite at capacity, bounds and reset.
- The [guest test](../tools/check_jackpotlte_ram_mount.py) ran the same
  strategy and extent reader against an ext4 regular file opened read-only.
  An isolated Linux guest mounted the HFSX volume read-only, remounted
  read-write, wrote a file under `/private/var/tmp`, synced, unmounted
  and read it back on a new mount. The overlay held 65 sectors. A fresh
  process mounted the same source with zero dirty sectors and no test
  file. The launchd and dyld SHA-256 values matched in both runs.
  This used the Linux HFS+ driver, a synthetic GPT and simulated eMMC.
  It did not run XNU, the Apple executables or phone hardware.

[Run #72](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49847822625)
at `5c2d99f` produced the v43 kernel with SHA-256
`585689e2859bb470c39f82891fc1c57dbec2511a348f9f35315e84e8725432fc`.
The local host-only BOOT SHA-256 was
`ade5d37a6d1099e5c8d8050f59d3619a83e48435e594c4c2997d5a5074bb3a27`.

### v44 full root exec trace

**December 18, 2026. Device result.** The SM-A530N mounted the 16 GiB
HFSX image and mapped the dynamic linker for Apple's launchd. XNU then
panicked during PID 1 exec. No successful exec return, first userspace
syscall, cache mapping, services or SpringBoard have been observed.

#### Reading the photos

IMG_1243 and IMG_1242 show consecutive portions of a wrapped console.
Read the labels in execution order. The v42 and v43 strings identify
reused code in the v44 kernel. The photos establish one trace.

| Stage or message | Observation |
| --- | --- |
| 291–295 | ext4, the file inode, the 16 GiB extent map and both 20H392 HFSX headers passed. |
| 305 then 296 | The RAM overlay was allocated and the volatile root selected. No 306 write or 308–309 remount is visible. |
| 277–278, 189, 254, 204 | The first read, root mount, devfs and BSD initialization succeeded. |
| 107, 241–242, 232–239 | The bootstrap thread entered pageout and PID 1 reached its first exec attempt. |
| 310 ENOENT, 299 ENOENT, 240 | First attempt returned. A DEVELOPMENT kernel [tries the internal launchd name first](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/kern/kern_exec.c#L6834-L6842). The path itself was not printed. |
| 239, 297, 298, 310 returned zero | The next attempt mapped dyld. Image activation returned zero, which alone cannot prove exec succeeded. |
| `unexpected SIGKILL of launchd (CS_KILLED)` | The panic reports `namespace 9 code 0xe description none`. No second 299, 311 or 312 is visible. |

In XNU 8796.141.3, namespace 9 is [OS_REASON_EXEC](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/sys/reason.h#L90-L96).
Code 14 is [EXEC_EXIT_REASON_WRONG_PLATFORM](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/sys/reason.h#L244-L258).
The [platform check](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/kern/kern_exec.c#L7389-L7428)
is specific to the macOS target. The [PID 1 signal path](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/kern/kern_sig.c#L2056-L2074)
can panic before `process_signature` returns and emits 311. The panic
identifies a platform mismatch. It does not establish a bad signature,
missing shared cache or the reason for the earlier v41 child EACCES.

Two independent checks agree. The #73 `kern_exec.c` compile command
included `-mmacosx-version-min=15.5 -DXNU_TARGET_OS_OSX -DXNU_PLATFORM_MacOSX`.
Its linked arm64 kernel has LC_BUILD_VERSION platform 1, minimum 15.5.
The local full HFSX image's launchd, dyld and SpringBoard each report
platform 2, minimum iOS 16.7, SDK 16.7.3. The first two binaries match
the original 20H392 file digests. The [HFSX inspector](../tools/inspect_jackpotlte_hfsx.py)
checks those values and the 44 cache files with `--ios-cache`.

#### Transfer and readback

On December 17, TWRP received one regular file at `/data/a8ios16.img`
on the existing p25 ext4 filesystem. It was root-owned, mode 0400,
with one link. Recovery reported 7,286,276,096 bytes available after
the copy. The installer checked the full file digest again before
writing BOOT. Neither the installation nor the kernel requires a raw
write of the HFSX image to USERDATA.

[Run #73](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/49971202875)
built `0e260ca008bb2887b3b21b5b5a39fd330609bc02`. The boot arguments were
`debug=0x14 cpus=1 keepsyms=1 rd=a8file a8ram=1`.

| Object | Bytes | SHA-256 |
| --- | ---: | --- |
| CI archive | 73,915,654 | `e7751869a9d088b259c422f77f80b5e3e70129353949aa3f29bfe00860af85cb` |
| Kernel | 16,350,848 | `55f96e0f7498268c5dca728686d7fd6143a9b37fc3e4408af833c094282b6907` |
| Local TWRP ZIP | 6,361,561 | `9f1bd69f89728e314afaf3a2835ea0a570b32530f7f9194d1b8d076b6d85b83c` |
| BOOT image and readback prefix | 17,264,656 | `17834b416e7bfa6a1c44b3a641fcf02cc1facf46b967c1929b13e86c3d720c27` |
| Full BOOT partition after install | 33,554,432 | `0b4fc233549cf7e831ca85b579ffe16d92d2de72c8ff0d5ace591d135d1bfa54` |
| Local HFSX copy and staged file | 17,179,869,184 | `8d6c7cc54a795e6b730bd58a1b056948a0edd6869cf73522332ba29153deec32` |

- A full readback matched the new image followed by the untouched tail
  of the [v41 backup](#v41-device-result). The TWRP installer verifies
  the prefix. The full partition digest depends on its previous tail.
- The linked ARM64 reader ran on the PC using read-only samples from
  the phone's GPT and p25. It matched 261 pages across all 130 extents
  using 268 distinct p25 blocks. With /data mounted, the on-disk
  journal flag correctly stopped selection at 292. Modeling a clean
  unmount changed a private in-memory copy only. After TWRP unmounted
  /data, the same test passed with untouched metadata, state 1 and
  RECOVER clear. The phone then rebooted for the approved v44 trial.
- After the panic, TWRP was reachable. A fresh read-only check on
  December 18 matched both the full BOOT and staged file digests above.
  The full off-device v41 backup still matched its original digest.
  **Do not repeat the known panicking v44 install.**

#### Reproduce v44 checks without flashing

Use the [v42 prerequisites](#reproduce-the-offline-checks) and a fresh
output name. The installer simulation needs Linux. The files stay local.

```sh
set -eu
ci=outputs/jackpotlte-ci73
kernel=$ci/kernel.development.a5xelte
base=outputs/jackpotlte-xnu-v34-devfs.img
adt=outputs/jackpotlte-v28-emmc.adt
out=outputs/jackpotlte-xnu-v44-ios-ram
label='v44 A530N iOS 16 file root RAM exec trace'
python3 tools/mkpayload_jackpotlte.py "$kernel" "$adt" "$out.payload" \
  --cmdline 'debug=0x14 cpus=1 keepsyms=1 rd=a8file a8ram=1'
python3 tools/a530n_boot.py pack "$base" outputs/jackpotlte-xnu-v34-devfs-loader.img \
  "$out.img" --ramdisk "$out.payload"
python3 tools/make_twrp_v12_zip.py --boot "$out.img" --output "$out-twrp.zip" --name "$label"
python3 tools/check_jackpotlte_file_boot.py "$out.img" "$ci" "$base" "$adt" \
  --ram --exec-trace --package "$out-twrp.zip" --name "$label" --manifest "$out.json"
python3 tools/check_jackpotlte_installer.py "$out-twrp.zip" --name "$label"
python3 tools/test_jackpotlte_recovery.py
python3 tools/check_jackpotlte_console.py "$kernel"
python3 tools/check_jackpotlte_ci71.py "$kernel"
python3 tools/check_jackpotlte_root.py "$kernel" "$out.img" --outer "$outer" --root "$root" --full-hash
```

All 14 installer scenarios passed on regular files. The linked tests
covered 310–312 with simulated return codes and the v43 RAM strategy
over a 133-extent fixture. These checks are separate from the phone
trace. The [layout checker](../tools/check_jackpotlte_layout.py)
uses USB reads in recovery. Use it only after independently verifying
the full file. Its `--unmounted` option requires an already clean,
unmounted p25. Neither mode changes mount state.

### v45 iPhoneOS build

**Scope change on December 19.** Test whether the iPhoneOS kernel can
start the project's own standalone arm64 PID 1. XNU MockFS exposes
one executable as `/sbin/launchd` and provides the devfs mount point.
This test uses no Apple userspace files. It cannot mount the 16 GiB
HFSX file. Leave that file intact for a future full-root build.

| Run | What the build established |
|---|---|
| [#74](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50303514994) | The public iPhoneOS SDK search path lacked Availability.h for libfirehose_kernel. |
| [#75](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50304792988) | XNU external headers resolved that include. TargetConditionals.h was still missing. |
| [#76](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50337373504) | The kern_exec.c compile line selected iPhoneOS 16.0 on Cortex-A53. The embedded syscall table and jetsam settings were inconsistent. The donor HFS driver needed AppleKeyStore and content protection interfaces and used desktop-only encodings. No linked kernel. |
| [#77](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50341027376) | `2e35c7f` selected embedded and jetsam settings and MockFS. Both diagnostic executables passed macOS code signature checks. The link failed on five missing UBSan overflow handlers. |
| [#78](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50441109489) | `dad26b6` linked all five handlers. The kernel declares platform 2 and minimum 16.0. The compile log confirms Cortex-A53, iPhoneOS, embedded, MockFS, jetsam and content protection. Both diagnostic executables passed strict macOS signature verification. |
| [#79](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50443288221) | `1a3be79` built v45.1 successfully. The signed diagnostic now uses two existence probes on MockFS. The HFSX comparison executable is byte-identical to #78. |

Build #78 selects XNU's `ubsan_minimal` runtime for DEVELOPMENT and
DEBUG, following `config/MASTER.arm64.iPhoneOS`. The compiler already
instruments signed integer overflow for these iPhoneOS configurations.

The [workflow](../.github/workflows/jackpotlte-xnu.yml) keeps the
macOS release manifest and host tools. XNU 8796.141.3, ARM64 headers
and libfirehose_kernel target iPhoneOS. The A8 keeps its A5XELTE
machine overrides, one CPU, 4 KiB pages and 512 MiB RAM window.
The build restores upstream UBC, VM shared-region and root authentication
checks. [Source verification](../tools/check_jackpotlte_target.py)
compares those two files and the non-RAM root authentication block
against the clean XNU tree. It runs after source preparation and again
at kernel collection. A full-root retest requires a compatible filesystem
and the relevant platform protection and authentication services.

The [pinned HFS source](https://github.com/apple-oss-distributions/hfs/blob/31d5ec238dfab485e78a9a30b8b92d13e8914f03/core/hfs_iokit.h)
requires AppleKeyStore filesystem services. Run #76 specifically lacked
`AppleKeyStore/AppleKeyStoreFSServices.h`, `cp_handle_vnop` declarations
and the desktop HFS converter types. A working file reader alone cannot
satisfy [XNU's root authentication contract](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/kern/bsd_init.c#L908-L929).
The development kernel targeting iOS 16.0 and the iOS 16.7.16 files
are distinct artifacts.

#### v45 package and host verification

**v45.1 is the verified iPhoneOS baseline.** [Run #79](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50443288221)
built commit `1a3be7941ed82d5948bc101756c9f923e1785ca2`. GitHub's archive
digest and the three internal checksums matched. The corrected executable
also matched an independent build with Clang 21 under WSL. The installer
was packaged locally. Its hash identifies this specific ZIP. The kernel
still displays v45 labels. See the [device result](#v451-device-result).

| v45.1 file | Bytes | SHA-256 |
|---|---:|---|
| CI archive | 14,482,121 | `a9b7fd78397ec1b46b290f11dd5ef45d13a5d6faa8cc3a43044e2cba13ca1aed` |
| kernel.development.a5xelte | 16,334,856 | `e3de5e305a20b6f94443173b9df6d4904241a88d452d972fd9cee16c53765515` |
| jackpotlte-diag.mach | 16,635 | `7519137d2fdb0b5328c326f7a047ddba78b4974190d5d30bd4e0eb8de9d5d612` |
| BOOT image | 16,674,832 | `ccce35535e2ca05bafcee3694819478031f95c3a4e8ed2a7a57276a2d7e5a8fe` |
| jackpotlte-xnu-v45.1-iphoneos-mockfs-twrp.zip | 6,191,621 | `5da41cae92b837bd6ab7e208f801350c0c6b7d6da2d20965cdd0e9f17c3076c1` |

The revised [ARM64 test](../tools/check_jackpotlte_mockfs.py) checks the
seven syscall numbers and argument counts against the linked syscall
table. It runs MockFS mount and lookup, confirms ENOTSUP for open and
close, and connects the diagnostic's existence probes to the linked
lookup routine. The executable vnode reported the expected size,
one link and owner mode 0700. All five md0 pages mapped correctly at
both 512 and 4,096 bytes per block. The test used those block numbers
with the linked `mdevstrategy` and a simulated zero-padded RAM disk.
Every byte matched. Reads spanning the end were clipped, reads at EOF
returned no data and reads past EOF returned EINVAL. Read and page-in
propagated simulated success and I/O errors. The allocator, vnode
wrapping, buffer cache, device registration and cluster I/O are simulated.
Thirteen PID 1 scenarios, the BOOT read bounds,
console checks, nine isolated installer cases and 25 unit tests passed.
Repacking the same inputs under WSL produced a byte-identical BOOT
image to the Windows build. ZIP timestamps can vary.

##### Retired v45 package

**Retired before installation.** The original #78 package passed separate
lookup and simulated PID 1 tests, but the simulation allowed a file open
that MockFS cannot perform. The linked vnode operation table assigns
`err_open` and `err_close` (ENOTSUP, 45). This would give a false failure
at 271. v45.1 uses `access(path, F_OK)` for MockFS and requires ENOENT
on the case variant. The HFSX comparison program is unchanged. The
current package checker rejects the original #78 diagnostic.

The archive digest matched GitHub for commit
`dad26b6f67b02b4b10a2d511130214cf09b396bf`. All three entries in the
archive's checksum file passed. The BOOT image and ZIP were built
locally using the branch's stricter SM-A530N TWRP checks. ZIP timestamps
can vary. These hashes identify the December 19 copies.

| File | Bytes | SHA-256 |
|---|---:|---|
| CI archive | 14,662,161 | `aecb5072e3f5be15ceb065a2ace1d831a26351dfcd8d2b7d9668f1fa69a44017` |
| kernel.development.a5xelte | 16,334,856 | `10ce0deb001f6fd7c2f37eed05b3604cc8b9fd94fb0b3218af7a6c7ab113faf0` |
| jackpotlte-diag.mach | 16,635 | `7a4b71d0d3a3d04cd341259f79c4cea9d745d2454cbced5fa8e248b0e6290929` |
| BOOT image | 16,674,832 | `dafc35d2b4cedec69391e30cf24d7dc0697d65047027d3434f586523e7dc699c` |
| jackpotlte-xnu-v45-iphoneos-mockfs-twrp.zip | 6,191,623 | `b3e0aa082431968b0155b123d8577e1fd765f288fb114e32934ff7dcf26086c2` |

##### Reproduce v45.1

To reproduce the corrected checks, use an empty output directory, the
matching archive and the existing private v34 base, loader and v28
ADT. The ADT helpers `adt.py` and `mkadt.py` came from the local
`work/references/s8/ios-galaxy-s8-04b41729e89f702261e5599dbe3677e8ee5f5ee3/tools`
directory. The ARM64 tests require Unicorn and enabled Python assertions.
Run the installer simulation on Linux or WSL. It uses a temporary file.

```sh
set -eu
ci=outputs/jackpotlte-ci79
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
base=outputs/jackpotlte-xnu-v34-devfs.img
adt=outputs/jackpotlte-v28-emmc.adt
out="$(mktemp -d)/v45"
name='v45.1 A530N iPhoneOS 16 MockFS control'
python3 tools/check_jackpotlte_target.py "$kernel" "$ci/build.log"
python3 tools/mkpayload_jackpotlte.py "$kernel" "$adt" "$out.payload" \
  --cmdline 'debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT' --ramdisk "$init"
python3 tools/a530n_boot.py pack "$base" outputs/jackpotlte-xnu-v34-devfs-loader.img \
  "$out.img" --ramdisk "$out.payload"
python3 tools/make_twrp_v12_zip.py --boot "$out.img" --output "$out-twrp.zip" --name "$name"
python3 tools/check_jackpotlte_package.py "$out-twrp.zip" "$ci" "$base" "$adt" "$init" \
  --name "$name" --mockfs --source-commit 1a3be7941ed82d5948bc101756c9f923e1785ca2 \
  --run-id 50443288221 --manifest "$out.json"
python3 tools/check_jackpotlte_diag.py "$init" "$out.img"
python3 tools/check_jackpotlte_root.py "$kernel" "$out.img"
python3 tools/check_jackpotlte_console.py "$kernel"
python3 tools/check_jackpotlte_mockfs.py "$kernel" "$init" --boot "$out.img"
python3 tools/check_jackpotlte_installer.py "$out-twrp.zip" --name "$name"
python3 -m unittest discover -s tools -p 'test_jackpotlte_*.py'
```

#### How to recognize the control

Only use a matching successful build, kernel and build log. The
[target check](../tools/check_jackpotlte_target.py) requires platform 2,
minimum iOS 16.0, the iPhoneOS flags on kern_exec.c and the new markers.
Use `jackpotlte-diag.mach` itself as the RAM disk. The loader zero-fills
the last page. [Package verification](../tools/check_jackpotlte_package.py)
with `--mockfs` checks the executable against CI, its placement, the
ADT memory map, reconstructed BOOT, installer and ZIP. The arguments
are `debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT`.
The probe reads GPT and exposes only the first 4 KiB of BOOT to PID 1.

| Stage | Meaning on this build |
|---|---|
| 313 | `v45 iPhoneOS md0 control` before activation. The v44 label on 310 is inherited. |
| 310, 311, 312 | Check the actual return values from activation, process_signature and proc_transstart. An earlier ENOENT may precede the real attempt. |
| 245, 247, 251 | Console open, first write and heartbeat succeeded if the messages say so. |
| 271 | Expect `v45 MockFS lookup PASS` for an exact existence check and ENOENT on the case variant. |
| 269, 270 | Expect `PID 1 BOOT 4K PASS` followed by a resumed heartbeat. Record failure labels as well. |

The full-root exec, dyld and cache markers do not apply to this control.
Apple launchd, services, display ownership and input remain unconfirmed.

#### v45.1 device result

**December 19, 2026. The iPhoneOS MockFS diagnostic passed on the
SM-A530N.** IMG_1282 shows the BOOT GPT check, root selection, devfs
success at 254 and BSD completion. The framebuffer wrapped. IMG_1281
shows 313 twice. The first 310 reported ENOENT. The next 310, 311
and 312 returned zero. PID 1 opened the console, wrote a heartbeat,
passed the MockFS lookup at 271 and read the BOOT header at 269.
The last new line was **270 PID 1 heartbeat resumed**. The v44 prefix
on stage 310 is inherited. This is the standalone project executable.
There is still no evidence that Apple's launchd started on iPhoneOS.

In TWRP 3.7.1_12 the first 16,674,832 bytes of p12 matched #79 byte
for byte. The remaining bytes matched the previous v44 partition tail.
The full 33,554,432-byte readback has SHA-256
`fbe1cbe106a53176e48c0c6c2588f54d64596c814ef362d9e68043726574794c`.
The independently checked PC backup is
`outputs/jackpotlte-v45.1-confirmed-boot-32MiB-readback.img`.
The complete staged 16 GiB file still matched
`8d6c7cc54a795e6b730bd58a1b056948a0edd6869cf73522332ba29153deec32`.

#### Separate host storage evidence

The Linux host reader matched 41,660 pages twice via a temporary
133-extent ext4 file, including the 20H392 cache metadata. The
[cache inspector](../tools/inspect_jackpotlte_hfsx.py) found 43 runtime
files plus the symbols file, 51 file mappings and one dynamic configuration
region. The span was `0xaade8000` with a maximum slide of `0x55214000`
inside the 4 GiB range. These are static layout checks. The phone has
yet to demonstrate mapping the cache.

Run `python3 tools/inspect_jackpotlte_hfsx.py "$image" --libraries` on
the 20H392 test copy to repeat the read-only dependency check. It uses
the [dyld image index](https://github.com/apple-oss-distributions/dyld/blob/main/include/mach-o/dyld_cache_format.h)
to locate each header within an executable mapping, then reads the
[Mach-O load commands](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/EXTERNAL_HEADERS/mach-o/loader.h#L679-L698)
across the catalog extents. This copy has 2,709 dylibs with matching
install names and one dyld entry. All required library names resolved.
There were 22 weak references outside the index across the cache.

| Program | Direct required libraries | Required libraries including indirect imports |
|---|---:|---:|
| `/sbin/launchd` | 2 | 36 |
| `SpringBoard.app/SpringBoard` | 4 | 1,003 |

These counts exclude weak imports and the loader itself. The check
does not cover symbol binding, dynamic loads, executable trust,
entitlements, launch jobs or service availability.

#### Launch configuration comparison

**December 19. The existing HFSX copy fails the launch configuration
comparison.** The archive's launch cache matches the bytes independently
read from `System/Library/xpc/launchd.plist` in the local 20H392 OS.dmg.
The file in `ios16-root-ro-test.img` differs. Its job dictionary omits
two of the source jobs and changes seven other entries. No jobs were added.

| Cache source | Bytes | LaunchDaemons | SHA-256 |
|---|---:|---:|---|
| OS.dmg and staging/os-root.tar | 1,456,980 | 532 | `810070302b5c4d7c5f00bdc8df20aaea2dd33cd8342d2402fcdf7ff6397d374c` |
| HFSX test file | 795,217 | 530 | `7b41fa308304021a90fb8dfc4ac6224e6c1841fb73e47b7f09efbdd7167c91d1` |

Run the [read-only comparison](../tools/check_jackpotlte_launch.py)
with the extracted OS staging tar and the local HFSX copy. It checks
the union of archive and image job paths. A nonzero exit is expected
on this historical image.

```sh
python3 tools/inspect_jackpotlte_hfsx.py "$image" --launch-source "$staging/os-root.tar"
```

536 of 537 files compared equal. All 532 individual job plists,
the companion `launchd.plist.sig`, launchd, dyld and SpringBoard matched
the staging archive. This compares bytes only. It does not verify a
signature, certify the rest of the image or explain v44's wrong-platform
panic. Preserve the existing image for reproducibility. Any future
full-root candidate should be built separately from unmodified sources,
with the complete original launch configuration and platform validation.
The v45.1 RAM disk has no dependency on these files.

##### Restored launch cache on a separate PC image

The PC reference image `ios16-root-original-launch.img` is 17,179,869,184
bytes with SHA-256
`49ec179382565256769f6d07d017dab006fbb64eaf2309f6eeb195684effbb0b`.
It started as a verified copy of the v44 input. Only this separate
copy received the original launch cache. The file retained inode
321637, owner 0, group 80, mode 0644 and modification time 1777518794.
The allocation bitmap confirmed 161 additional blocks in use.
The Linux HFS write left the alternate volume header stale. After
checking the four changed fields and the allocation count, the clean
primary header was copied to the alternate location on this copy.

The final checks found matching volume headers and 1,136,015 free
4 KiB blocks. `fsck.hfsplus -f -n` reported a clean volume. A separate
read-only guestfish mount reproduced the expected SHA-256 digests for
the cache, launchd, dyld and SpringBoard. The case variant
`/sbin/Launchd` did not exist. The archive comparison passed for all
537 files with 532 jobs and zero missing, extra or changed entries.
This image remains off-device. No change was made to the expected
digest for the older file-root installer.

Run these checks on local regular files. Set `reference` to the new
PC image and `staging` to the directory containing the original tar.

```sh
fsck.hfsplus -f -n "$reference"
python3 tools/inspect_jackpotlte_hfsx.py "$reference" --libraries --launch-source "$staging/os-root.tar"
python3 tools/check_jackpotlte_emmc.py --root "$reference" --launch-source "$staging/os-root.tar"
```

The last command exercised the A8 driver's C read strategy with a
synthetic GPT and the regular file backing it. All 46,746 distinct
4 KiB pages touched by the inspector matched direct reads in both
512-byte and 4 KiB block modes, for 747,936 simulated sector reads.
This covers the inspected metadata, launch files and library headers.
It does not exercise the phone's ext4 map or physical eMMC controller.

##### Launch job executables

Run the following on the restored PC reference. Keep `os-root.tar`,
`appos-root.tar` and `systemos-root.tar` together. This includes the
launch configuration comparison and shared cache checks above.

```sh
python3 tools/inspect_jackpotlte_hfsx.py "$reference" --programs --launch-source "$staging/os-root.tar"
```

The 532 jobs name 524 distinct executable paths. For each job the
[program check](../tools/check_jackpotlte_launch.py) uses `Program` or,
if absent, the first element of `ProgramArguments`. It checks the
two Cryptex symlinks and resolves HFS file links in the catalog. The
reference matched the source bytes, UID, GID and mode of all 520
available executables (434,570,064 bytes). There were 511 in the base
OS, eight in AppOS and one in SystemOS. For the eight universal binaries
it inspected the baseline arm64 slice using the [Mach-O universal
header](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/EXTERNAL_HEADERS/mach-o/fat.h).

Four paths were absent from both the archives and the HFSX image.
`sntpd` is marked disabled, and the two `dietapplecamerad` and
`dietappleh13camerad` jobs use IOKit matching events. The factory job
references `/Developer/usr/local/libexec/NFQRCoded`. The check reports
these gaps separately from an image that lost a source program.

519 programs had all required library names in the shared cache,
including runningboardd, backboardd and SpringBoard. The exception was
`/usr/libexec/fusiond`, which names `FusionPluginKit.framework/FusionPluginKit`.
The index and staging archives had no exact match. Eight distinct weak
imports were outside the cache across the programs. These observations
do not establish which jobs run or explain the earlier exec panic.

### v46 read-only HFSX catalog probe

**Question.** Can iPhoneOS XNU read complete files by name on this A8's
eMMC while the known-good v45.1 diagnostic still runs? The older v44
mount used a kernel targeting macOS. The v45.1 iPhoneOS test only read
the BOOT header.

With `a8catalog=1` and the exact md0 BOOT arguments below, the kernel
checks p25 and resolves the existing 16 GiB regular file through the
[ext4 reader](../tools/jackpotlte_ext4.h). The [HFSX probe](../tools/jackpotlte_hfsx.h)
walks the image's three-level binary UTF-16BE catalog, validates node and
record boundaries, resolves the main cache hard link and checks each
data fork through its inline extents. It compares a CRC32 over the exact
length of each file. See [TN1150](https://developer.apple.com/library/archive/technotes/tn/tn1150.html)
for the volume format. This reader is specific to the existing 20H392
copy. Its checks detect read errors and are independent of code signing
and root authentication.

| Stage | Passing check | Bytes | CRC32 |
| --- | --- | ---: | --- |
| 316 | `/sbin/launchd` | 541,600 | `0dfa29ee` |
| 317 | `/usr/lib/dyld` | 922,912 | `7ee75892` |
| 318 | `SpringBoard.app/SpringBoard` | 112,960 | `5935144f` |
| 319 | `dyld_shared_cache_arm64` main file only | 393,216 | `37d65434` |

Read the text alongside the stage. Stage 314 starts the probe, 292–295
check ext4 and HFSX, and 315 identifies the expected catalog header.
The first failed file also prints its stage number. **320** means all
four checks passed. **321** means the probe failed. The result is
repeated on the console because the screen wraps. The kernel discards
the mapping in either case and continues the independent BOOT test.
Only the 4 KiB BOOT window can become a device node. Look for **271,
269 and 270** as a separate check of the static PID 1. A heartbeat can
still appear after a catalog failure.

MockFS remains the root. The probe never mounts the HFSX file, launches
its executables, processes its launch configuration or maps the shared
cache. The next filesystem step is a read-only vnode lookup and read
test on a secondary mount with the diagnostic still in charge. A full
root also needs compatible platform services and root authentication.

#### Build and verification

[Run #80](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/50499041113)
built commit `7737a8954d953372fa1752a5c36b3c149293d11d` for iPhoneOS.
The downloaded artifact matched GitHub's digest and all three entries
in SHA256SUMS. The two test executables were identical to #79. Only
`jackpotlte-diag.mach` goes into the RAM disk. The local installer
requires SM-A530N TWRP and hashes the full staged image before any BOOT
write. Keep the verified v45.1 backup off the device.

| Local input or output | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17314138783 | 14,673,051 | `6bbdf16e605abed904dff6e780dbf138795d770bb3074932424abf274c1e1ffe` |
| Linked kernel | 16,351,592 | `e0f6790571f3b83084fe9a9cb56754fc59a61da38948f186d1403fa2003124cc` |
| Static PID 1 | 16,635 | `7519137d2fdb0b5328c326f7a047ddba78b4974190d5d30bd4e0eb8de9d5d612` |
| BOOT image | 16,674,832 | `eacd426d8799f754d50c39f04a5106d10adb06949811e8ec42b166e028b8071e` |
| Local TWRP ZIP | 6,196,080 | `20b4fea872faa4ef9bddb84cf1b4642fd6e79fe9345606831871bcc90f2689be` |

Use the same verified v34 shell, loader, v28 ADT and reference tools
as v45.1. Set `image` to the local `ios16-root-ro-test.img` and `adb`
to the platform-tools executable. The last two commands require the
matching A8 in TWRP. Neither command writes to the phone.

```sh
set -eu
ci=outputs/jackpotlte-ci80
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
base=outputs/jackpotlte-xnu-v34-devfs.img
adt=outputs/jackpotlte-v28-emmc.adt
out=outputs/jackpotlte-xnu-v46-iphoneos-catalog
name='v46 A530N iPhoneOS 16 HFSX catalog probe'
args='debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT a8catalog=1'
python3 tools/check_jackpotlte_target.py "$kernel" "$ci/build.log"
python3 tools/mkpayload_jackpotlte.py "$kernel" "$adt" "$out.payload" --cmdline "$args" --ramdisk "$init"
python3 tools/a530n_boot.py pack "$base" outputs/jackpotlte-xnu-v34-devfs-loader.img "$out.img" --ramdisk "$out.payload"
python3 tools/make_twrp_v12_zip.py --boot "$out.img" --output "$out-twrp.zip" --name "$name"
python3 tools/check_jackpotlte_package.py "$out-twrp.zip" "$ci" "$base" "$adt" "$init" --mockfs --name "$name" \
  --source-commit 7737a8954d953372fa1752a5c36b3c149293d11d --run-id 50499041113 --manifest "$out.json"
python3 tools/check_jackpotlte_catalog.py "$image"
python3 tools/check_jackpotlte_diag.py "$init" "$out.img"
python3 tools/check_jackpotlte_root.py "$kernel" "$out.img"
python3 tools/check_jackpotlte_console.py "$kernel"
python3 tools/check_jackpotlte_mockfs.py "$kernel" "$init" --boot "$out.img"
python3 tools/check_jackpotlte_installer.py "$out-twrp.zip" --name "$name"
python3 -m unittest discover -s tools -p 'test_jackpotlte_*.py'
python3 tools/check_jackpotlte_recovery.py --adb "$adb" --verify
python3 tools/check_jackpotlte_layout.py "$kernel" "$out.img" "$image" --adb "$adb"
```

The PC C test read 4,683 sectors including the volume header with a
linear simulated outer map. It rejected five timeouts, five mutations
and six malformed index cases, also under ASan and UBSan. The packaged
image passed the 11-segment comparison, 13 PID 1 cases, ten BOOT probe
cases, console and MockFS tests, 33 Python unit tests and 17 installer
simulations on temporary files. The synthetic BOOT-only GPT lacks p25,
so its valid BOOT case expects 321 followed by the working 4 KiB reader.
The tests check the repeated result at device registration.

In the linked ARM64 test the mounted TWRP snapshot failed at 292 and
321 as expected. The PC then modeled a clean unmount in memory. With
the actual GPT and 528 sampled p25 blocks, the kernel made 4,773 sector
reads before the BOOT scan and reported 320. Flipping one byte of the
first launchd sector in the emulator produced 316 (read failed) and
321. All three cases cleared the file mapping, returned the correct
first 4 KiB of the packaged BOOT image and rejected the next page and
a write request. Both 320 and 321 also repeated in the simulated first
console write. These are host tests. Hardware must independently reach
320 and 270.

#### v46 installation

On December 19 the SM-A530N in TWRP 3.7.1_12 matched the full v45.1
backup before installation. The ZIP in recovery RAM matched the local
SHA-256. The installer verified all 16 GiB of the staged image, wrote
BOOT only and verified the written prefix. TWRP returned success.
An independent read of all 33,554,432 bytes matched the package image
followed by the untouched v45.1 partition tail. Full p12 SHA-256 was
`5069071c8e8abf4d8c48e0e0418d2279d9a1c87e69b47e95c0bc1d1ced92eaf7`.

TWRP unmounted `/data` cleanly. The same PC layout check with
`--unmounted` found clean p25 before and after the test, used
unchanged physical metadata and reproduced the four-file pass and
the deliberate read failure. The latter was confined to one sector
returned to the emulator. No changes were made to the file.

#### v46 device result and restore

On December 23 the owner reported **320 HFSX four files PASS** and
**270 heartbeat** for v46 before the wipe. No additional stage numbers
are inferred. This was the diagnostic on md0. The four file comparisons
and the return to the heartbeat are separate results.

After the wipe the original file was absent and BOOT had changed.
The complete pre-restore p12 backup was saved off-device. The same
20H392 test image was copied to a new regular file under /data and
renamed to `/data/a8ios16.img` after matching the full PC SHA-256.
It is root-owned, mode 0400, one link and 17,179,869,184 bytes. TWRP
verified the image a second time during the BOOT-only v46 install.
The phone stayed in recovery during the layout checks.

| December 23 item | SHA-256 |
| --- | --- |
| 16 GiB file, PC and A8 | `8d6c7cc54a795e6b730bd58a1b056948a0edd6869cf73522332ba29153deec32` |
| Pre-restore BOOT, 32 MiB | `8975136252ac16b47db4216d9b0aa659d06105ed90bc9eb4ef35f763f510d353` |
| Reinstalled v46 BOOT, 32 MiB | `e977560a095dba3e7d73e82936000cc3b8bc6b7e99f84c39e3ea11cabd276622` |

An independent readback matched all bytes of v46 plus the unchanged
post-wipe tail, which differs from December 19. The linked ARM64 kernel
test sampled 527 p25 blocks on the new layout, both with shutdown
modeled on the PC and with the actual unmounted partition. It passed
the file checks and rejected an altered launchd sector in the emulator.
These tests do not establish another v46 screen result after the wipe.

### v47 private vnode test

The [probe](../tools/jackpotlte_vnode.h) runs once after devfs mounts.
It uses the same arguments and static init as v46. After 320, the
diagnostic keeps the ext4 map for this check and borrows the md0 mount
for three private, uncached vnodes. They have their own operation
vector. No entry is added to MockFS. The kernel calls `VNOP_LOOKUP`
directly, without a normal pathname walk, then uses `vn_rdwr` with
kernel buffers and checks both CRC32 and the returned byte count.
The test releases each vnode and drops the map before PID 1 runs.
Only the independent 4 KiB BOOT window is published to the diagnostic.

| Stage | What succeeded or started |
| --- | --- |
| 322 | Private vnode test started after 320 |
| 323 | Looked up the sbin directory from catalog ID 2 |
| 324 | Launchd with an uppercase L returned ENOENT and launchd matched |
| 325 | Read 64 header bytes and 17 bytes at offset 509 |
| 326 | Read 67 bytes at offset 4091 across an allocation block |
| 327 | Got 19 of 64 bytes at 541581, then zero at 541600 and 541601 |
| 328 or 329 | Overall pass or failure, repeated at the first console write |
| 270 | Independent heartbeat resumed |

A successful test still leaves normal pathname resolution, a secondary
mount, paging, content protection and root authentication to verify.
No file from the image runs. The diagnostic supports only this fixed
path, reads of up to 128 bytes and the specific 20H392 fixture.

The host C test compares 144 ranges with direct reads at the known
launchd extent. It checks wrong case, a prefix, invalid offsets,
truncated reads, a second-sector timeout and malformed forks. The
December 23 run passed under Clang ASan and UBSan.

#### v47 build and installation

[Build #81](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/51345330890)
used `6550666b7050a78ed86dd4230a798b04237e2a4f`. The archive digest,
the three checksums inside the archive and the iPhoneOS 16.0 target
were verified. Both Mach-O diagnostic executables are unchanged from
build #80. The main executable on md0 is still the project's diagnostic.

| Local input or output | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17668637242 | 14,652,090 | `05bdf20b958299e65aed1414b45a3814458f391cfcf4fcc40ae8a3a45bec109c` |
| Kernel | 16,352,240 | `0837ceffe7086bf62e05130392fc61887bebe614da8f311efc5e1b113db2f924` |
| BOOT image | 16,676,880 | `b55e4627ac74015fd08fddb06c09dbb40e03f0db771474f8d8a58b46d58a960b` |
| TWRP ZIP | 6,198,104 | `f656c990172f53c93e55a61711d52bed475e1d30a637f17b18fd9b132e554d8a` |
| Installed p12 | 33,554,432 | `36333ebe94237b6bdad92e57bd9410dde4ec13e1a993e60b4728c5bcfbf7b0ec` |

Repeat the [v46 commands](#build-and-verification) with the current
test tools, the following build-specific inputs, the same base,
ADT and boot arguments, and the commit and run ID above for the
manifest. ZIP timestamps can change the final archive digest.

```sh
ci=outputs/jackpotlte-ci81
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v47-iphoneos-vnode
name='v47 A530N iPhoneOS 16 HFSX vnode probe'
```

The host tests checked 11 packaged segments, 13 diagnostic outcomes,
10 BOOT probe cases, the console and MockFS, 33 Python tests and 17
isolated installer cases. With the unmounted SM-A530N, run the layout
check with `--unmounted` after verifying the image. The [vnode simulator](../tools/check_jackpotlte_vnode.py)
checks the compiled operation table and runs the linked ARM64 probe,
lookup and read functions. It simulates vnode allocation, operation
dispatch, credentials, uio, release and eMMC transfers. It cannot
confirm how the real kernel manages vnode lifetime.

On December 23 the linked PC test sampled 529 blocks from the
unmounted partition. Valid reads reached 320 and 328. Changing a byte
during the initial scan produced a failure at 316 followed by 321
and skipped vnode creation. Changing byte 509 on the second vnode read
gave 320 and 329. Both vnode runs released all three simulated objects
and cleared the map. Each case retained the bounded BOOT read and
refused writes. Changes were confined to emulator buffers.

TWRP 3.7.1_12 verified the staged 16 GiB file and wrote only BOOT.
The installer verified the image digest and returned success. A
separate USB read of p12 matched the complete v47 image followed
by the untouched v46 partition tail. A second readback was saved on
the PC after a clean unmount. The unmounted layout test again produced
328 on the intact sample and 329 on the deliberately altered read.
The reboot command succeeded and recovery USB disconnected.

#### v47 device result

**Passed on the SM-A530N after the restore.** IMG_1446 shows devfs
success at 254 followed by 322–327, then 320, 328 and 265. IMG_1445
shows 313 (md0), an initial ENOENT, then zero at 310–312 on the
second attempt. The first console write repeats 320 and 328. The
diagnostic reports 271, 267–268, 269 and **270 heartbeat resumed**.
The earlier version labels are inherited. The four catalog checks
and the private vnode reads passed on hardware. PID 1 was the static
test program. The photographs do not show Apple launchd running.

### v48 read-only secondary mount

The v48 design required a v47 pass. Its [driver](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/blob/74ae7a1c03b73b45ed27ae45f219c64bebe95f8c/tools/jackpotlte_emmc.c)
retains the image extent map until the end of the [mount test](../tools/jackpotlte_vnode.h).
The temporary `a8hx` filesystem has no root-mount callback. The
kernel mounts it on `/dev/a8hx` with read-only, no-exec, no-suid,
no-device and don't-browse flags. v48 attempted to create the mountpoint by linking the 0400 BOOT
node under a second name. This [panicked on the phone](#v48-device-result)
before the mount test could run. The image and p25 have no device node.

XNU now uses normal pathname resolution. The view knows only a root
directory, `sbin` and the specific 20H392 `launchd` file. Only the
kernel test can open it. The probe closes the file and requests a
non-forced unmount by filesystem ID before releasing the map. On
failure, the probe disables further reads and still lets the separate
MockFS control proceed. The diagnostic checks neither user mappings
nor execution, root authentication, other file types or service startup.

| Stage | Meaning |
| --- | --- |
| 321 or 329 | Catalog or private vnode prerequisite failed. No mount attempt. |
| 330–331 | Started the mount and received success from `kernel_mount` |
| 332 | Wrong case `/dev/a8hx/sbin/Launchd` returned ENOENT |
| 333–334 | Opened the lowercase path for reading and checked the vnode's mount and file identity |
| 335 | Read 541,600 bytes in 133 requests of 4 KiB, verified the final 928-byte short read, CRC32 `0dfa29ee` and a separate EOF read |
| 336–337 | Closed the file and unmounted. Cleanup may succeed after an earlier failure. |
| 338 | Mounted read and cleanup passed, repeated at the first console write |
| 339 | Read the accompanying failure label. Record the preceding 330–337 sequence. |
| 270 | The independent diagnostic heartbeat resumed |

If **338 and 270** appear, the next step is to test read-only paging
through the unified buffer cache (UBC) on the same secondary mount.
Compare page bytes against the file and check zero fill after EOF before
considering executable mappings. Keep MockFS as root during this test.
A general-purpose filesystem, compatible platform services and the
normal root checks are still needed for a full iPhoneOS root trial.

#### v48 build and verification

[Build #82](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/51371645986)
compiled commit `74ae7a1c03b73b45ed27ae45f219c64bebe95f8c` for iPhoneOS
16.0. The archive digest and all three entries in SHA256SUMS matched.
The static md0 program matches #81. Reuse the [v46 verification commands](#build-and-verification)
with the following substitutions, source commit above and run ID
`51371645986`. Archive timestamps can change the ZIP digest.

```sh
ci=outputs/jackpotlte-ci82
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v48-iphoneos-mount
name='v48 A530N iPhoneOS 16 HFSX mount probe'
```

| Local input or output | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17679362680 | 14,760,781 | `5cf8842253a20b59f829780a72b22468a1e8d459f558c271897feadf61d3da16` |
| Kernel | 16,369,224 | `89df1e0c29d4bf66f2ad30a9b183038dfd75f07c6acff359ed8d076c1551ec0f` |
| Diagnostic PID 1 | 16,635 | `7519137d2fdb0b5328c326f7a047ddba78b4974190d5d30bd4e0eb8de9d5d612` |
| BOOT image | 16,693,264 | `93c28e3573f97e24de247e61fa8c213a76cdbba95ed9774a0cd1f48045d308c7` |
| TWRP ZIP | 6,202,717 | `b9c1edbbd1bf00ea2b7cbf5b5db65eced1f5a0c345ead5d30687a3e87b5d2234` |

The package passed the 11-segment comparison, 13 diagnostic cases,
10 BOOT tests, console replay of both 338 and 339, MockFS checks,
33 Python tests and 17 installer trials on temporary files. The C
reader passed 144 ranges under ASan and UBSan.

The [linked ARM64 test](../tools/check_jackpotlte_vnode.py) checks
the registered filesystem table, invokes the compiled filesystem and
vnode callbacks, and compares the entire stream against the independent
launchd SHA-256 `12370e5ee35bf28ae479b6c4b4455f4f4693ab803e37c5eb3032537c18cac61c`.
It simulates namei, mount management, vnode allocation, credentials,
uio, reference counts and sector transfer. It cannot verify real device
timing, VFS policy or teardown. No image bytes are included here.

With clean shutdown modeled on the PC, the test sampled 529 p25
blocks. The valid case reached 338. A missing no-exec flag and a
write-mode open were rejected by the linked callbacks. Simulated
mount refusal, open failure, single-byte stream corruption after
334 and an unmount returning EBUSY each produced 339. The older
corruption cases still yielded 321 and 329. All paths preserved
the independent read-only BOOT window.

#### v48 installation

On December 23, 2026, the original v47 rollback copy matched a new
read of the 32 MiB BOOT partition. The regular file on p25 still
matched the [restored 16 GiB digest](#v46-device-result-and-restore).
TWRP checked the file again, wrote only BOOT and returned RC 0.
The installer read back the 16,693,264-byte BOOT image with SHA-256
`93c28e3573f97e24de247e61fa8c213a76cdbba95ed9774a0cd1f48045d308c7`.
A separate read matched the image plus the untouched tail of v47.
The full partition SHA-256 was
`b76aa7ccf6ad6541379f47d9f3ebda18105ec6c0ce0574c798de3f5eec2c11d9`.
The PC holds both complete backups.

After a clean unmount, `check_jackpotlte_layout.py --unmounted` sampled
529 blocks again on the PC. The intact stream reached 338 and the four
mount failure cases reached 339. The reboot command succeeded and the
phone left recovery USB.

#### v48 device result

**Retire v48.** On December 24, IMG_1447 and IMG_1449 show the catalog
passing through 320, then the GPT checks ending at 264 and a panic
`devfs event log overflowed.` at `devfs_tree.c:1424`. There is no
265, 330 or 338 in this trace. IMG_1448 shows earlier rows 131–161.
The full 32 MiB BOOT readback in recovery still matched the v48 hash.
The 16 GiB file also matched the restored image. Keep v47 for rollback.

The source explains how v48 can panic before mounting anything. In
[XNU 8796.141.3](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/miscfs/devfs/devfs_tree.c#L1699-L1729),
`devfs_make_link` sizes its event log at twice the number of mounted
devfs planes. That count starts at zero. Creating the intermediate
directory for `a8hx/boot` propagates a directory event. The
[capacity check](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/miscfs/devfs/devfs_tree.c#L1421-L1435)
runs before the monitored-vnode check. The first event can therefore
panic even with no observers. The older node creation path reserves
stack entries. The v48 host test stubbed link creation as successful
and missed this failure. A rerun using 529 sampled p25 blocks still
reached 338 in that model.

### v49 devfs mountpoint

[Source change](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/7756a17e944dfdf114840452bd754a66f2036033)
removes the early hard link. The only BOOT device is the existing
read-only diagnostic node. After devfs succeeds at 254 and the private
vnode checks pass, the [probe](../tools/jackpotlte_vnode.h) requests a
new, empty `/dev/a8hx` directory with mode 0500. It uses `namei` for
creation, rejects an existing path or a parent outside devfs, checks
`vn_authorize_mkdir` and calls `vn_create` with default flags.
It releases lookup references before calling `kernel_mount`. The
directory lives in devfs until reboot. The HFSX file stays read-only.
The static md0 diagnostic remains PID 1.

| On the phone | Interpretation |
| --- | --- |
| 265 then 254 | BOOT node ready, devfs mounted. This passes the v48 panic site. |
| 322–327 then 340 | Private reads completed and mountpoint preparation started |
| 341 then 330 | Empty directory ready. The read-only mount attempt has started. |
| 331–337 | See the [mount stages](#v48-read-only-secondary-mount) above |
| 320, 328, **338**, 265 | Replayed results after closing and unmounting. The complete mounted read passed. |
| **339** | Record the full label and the preceding markers. The test failed even if the control continues. |
| 269 then **270** | The independent md0 BOOT read and diagnostic heartbeat continued |

A pass requires **338 and 270**. These results would establish a
kernel read through the secondary mount. The next filesystem test
would exercise read-only paging and zero fill after byte 541,600.
Apple launchd execution and SpringBoard remain unconfirmed.

#### v49 build and verification

[Build #83](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/51504486347)
compiled `7756a17e944dfdf114840452bd754a66f2036033`. The archive hash and
all three internal checksums matched. The 16,635-byte diagnostic is
unchanged from #82. Reuse the [v46 commands](#build-and-verification)
with this source commit, run ID `51504486347` and the values below.
ZIP timestamps can change the archive hash.

```sh
ci=outputs/jackpotlte-ci83
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v49-iphoneos-devfs-mount
name='v49 A530N iPhoneOS 16 devfs mount probe'
```

| Local input or output | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17735302121 | 14,624,240 | `af3bd4958056d32dacb35dec624580375fa24b0631453e3dea5c8d8356c97dfa` |
| iPhoneOS kernel | 16,369,096 | `c49ccec25b72a431c0f2d8ecd6b1cce7b38ee1f8b61e2f354f0c482b3bcf7ae3` |
| md0 diagnostic | 16,635 | `7519137d2fdb0b5328c326f7a047ddba78b4974190d5d30bd4e0eb8de9d5d612` |
| Payload | 15,768,416 | `0357c47591a8f3c1b2e96fcc5459f6dbec01440280e7123147fa2115dcf5f808` |
| BOOT image | 16,693,264 | `46d3e838f28fc8c61ee9ec684251439600770d45f18be5dbfcceac234933a5f8` |
| TWRP ZIP | 6,203,382 | `84d26102468bdba00b52cd030fc153c761141d3da1877681375324440aa1aaf7` |

The PC verified all 11 segments, 13 PID 1 cases, 10 BOOT cases,
console replay, MockFS, 34 unit tests and 17 installer simulations.
The C range test passed all 144 cases with ASan and UBSan.
A new source check in the follow-up test commit rejects link creation
in the A8 driver and checks the probe call in the devfs success branch.
It passed locally against the patched startup file and combined driver.

The linked ARM64 test sampled 529 p25 blocks and reached 338 after
modeling clean shutdown on the PC. It checked the complete file
against the [v48 reference SHA-256](#v48-build-and-verification).
The test now rejects the early link in v49. Simulated lookup failure,
existing path, wrong filesystem, denied mkdir and failed creation each
reached 339 without calling `kernel_mount`. The four previous mount
failure cases reached 339 too. The older catalog and private read
corruptions still failed at 321 and 329. The independent BOOT read
survived each failure. The host substitutes kernel services and cannot
verify devfs internals, scheduling, or a real mount on the phone.

#### v49 device result

TWRP verified the 16 GiB file and wrote BOOT only on December 24.
The installer returned RC 0. Its BOOT prefix readback matched the
image above. A separate read verified the prefix and the original
tail, SHA-256 `521b67b40fd736fb933d228fdf8486c0b1f826e2419a6a52ba8c53d8ca57bdb6`.
The PC saved this as `outputs/jackpotlte-v49-boot-32MiB-readback.img`.
The unmounted layout check repeated the 529-block test and the device
was rebooted. A fresh recovery check on December 26 matched that digest.

**The panic cleared, but the secondary mount never started.** IMG_1599
and IMG_1600 show 254, 322–327, 340, then 320, 328, **339 v49 devfs
lookup failed** and 265. Neither 341 nor 330 appeared in that sequence.
IMG_1598 and IMG_1600 show md0 activation, the replay of 339, then
271, 269 and **270**. The boot display wrapped. The diagnostic heartbeat
and file reads survived the error. The screen did not include an errno.

In [mockfs_lookup](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/miscfs/mockfs/mockfs_vnops.c#L85-L144)
the root only resolves components for LOOKUP. CREATE on an absolute
path can therefore fail on the initial dev component before reaching
devfs. The old namei stub returned a devfs parent unconditionally.

### v50 devfs and unified buffer cache

The v49 phone result stopped at 339. The regression test in
[check_jackpotlte_mockfs.py](../tools/check_jackpotlte_mockfs.py) runs
the linked MockFS lookup on the same root with two operations. For
`dev`, CREATE returns ENOENT and LOOKUP finds the directory. The linked
devfs lookup on an empty directory returns EJUSTRETURN for the final
CREATE, allowing namei to prepare an empty leaf. The wrong operation
and nonfinal component return ENOENT. This isolates a likely cause.
v49 did not print the actual error number.

[The driver](../tools/jackpotlte_vnode.h) resolves `/dev` with LOOKUP,
checks the mounted filesystem name, and holds the directory while
asking namei for just `a8hx` with USEDVP. An existing child, an unexpected
parent or a failed authorization stops the test. Only the in-memory
devfs directory is created. The secondary filesystem is read-only,
noexec, nodev and nosuid. The md0 diagnostic remains PID 1.

| Label | Meaning on this build |
| --- | --- |
| 340 → 342 | Started the probe and verified that /dev is devfs |
| 343 → 341 | Found an available leaf and created the empty directory |
| 330 → 331 | Requested the secondary mount and got it |
| 332 → 333 → 334 | Wrong case returned ENOENT, exact path opened and vnode matched |
| 335 | Read all 541,600 bytes of launchd and checked EOF |
| 344 → 345 → 346 | Requested first, middle and final pages in order |
| 347 | All three pages matched in the unified buffer cache (UBC) |
| 336 → 337 → 338 | Closed the file, unmounted and passed the complete test |
| 339 | Failed step and decimal error code. Record both and any preceding panic |
| 270 | The independent diagnostic resumed its heartbeat, even if the mount failed |

The display wraps. PID 1 replays the final mount status. **Look for
338 together with 270.** If 339 appears, record the entire line.
If 321 or 329 appears, the catalog or private vnode test stopped the
probe earlier. The later mount and cache labels will be absent.

The three 4 KiB pages begin at offsets 0, 270336 and 540672. Each request
must enter the page-in callback once. XNU must then copy back the full
cached page, with CRC32 `ad73af8e`, `b1b6ca06` and `c71c0011`
respectively. The last page has 928 file bytes followed by 3,168 zeros.
There is no fallback to an ordinary read. A pass establishes this
bounded read path only. Executable mappings, dyld, launchd startup and
SpringBoard still need separate evidence.

#### v50 build and verification

[Build #84](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/51899899861)
compiled `9709fa5282b66b4067b0f5529545f54b487327ed`. The kernel targets iPhoneOS
16.0. The GitHub archive SHA-256 and all three internal checksums matched.
The md0 diagnostic is unchanged from v49. Use the [v46 packaging
commands](#build-and-verification) with that source commit, run ID
`51899899861` and the following variables. ZIP timestamps can differ.

```sh
ci=outputs/jackpotlte-ci84
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v50-iphoneos-ubc
name='v50 A530N iPhoneOS 16 UBC probe'
```

| Local input or output | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17893474398 | 14,612,233 | `a9b6a0203d18d1e9a7a86fcd87fdde5473729f264af86ca4ce0561ff718e2618` |
| iPhoneOS kernel | 16,369,376 | `de38c2b55481b7d997fa4882caa1e008f0771eeb91e88020ea89fa187c204e24` |
| md0 diagnostic | 16,635 | `7519137d2fdb0b5328c326f7a047ddba78b4974190d5d30bd4e0eb8de9d5d612` |
| Payload | 15,768,688 | `adfce5a9f0c12f7cfcf90c86050beafda9cad6f36041b9922b5d3c515e965103` |
| BOOT image | 16,693,264 | `5105f8ef3ff01c0f3d05b5b791d683f07b981f36e288cf95e5def21ac15199c6` |
| TWRP ZIP | 6,205,324 | `82c8fe5ddc1845022926be8357cdac0b1750942d22b80e8f6b55ba0f8c131097` |

Verification covered the 11 packaged segments, 13 diagnostic scenarios,
10 BOOT cases, stage rendering through 347, replay of 338 and 339,
MockFS, 34 unit tests and 17 installer simulations. The C reader passed
144 ranges with ASan and UBSan, including tests for I/O failure and
malformed catalog inputs.

The PC checked the local image digest and used the same 529 sampled
p25 blocks for v49 and v50 with clean shutdown modeled in memory. The
[linked ARM64 tests](../tools/check_jackpotlte_vnode.py) for v50 ran
the read, vnode_pagein, VNOP_PAGEIN, driver callback and
cluster_copy_ubc_data. The simulated mount reached 347, 338 and the
separate BOOT check. All 14 simulated failure cases reached 339 with
the expected reason and number. They include a failed /dev lookup,
failed page mapping, middle-page read error, short cache copy and a
nonzero byte beyond EOF. The older corruption tests still reached 321
and 329. Each preserved the independent BOOT read.

The simulation supplies namei, mkdir, mount management, memory objects,
page-list state, physical copies and controller responses. The devfs
test separately exercises the lookup callback. v49 also reaches 338
with the old simulated path despite the real phone failure. Only the
display can confirm the complete sequence on the SM-A530N.

#### v50 device result

On December 26 the installer returned zero on SM-A530N. The BOOT prefix
matched the image and the remaining bytes matched the previous partition.
The full 32 MiB readback SHA-256 was
`4b2b94f9bc34ba249771e8dad2d96287f31fa45d5aa167a8aa737d0de8edf033`.
The 16 GiB image hash matched. The layout check passed again with p25
unmounted before reboot.

IMG_1620 shows 331 and 332. The wrong-case ENOENT is the expected
negative control. IMG_1619 shows 333, 334, 335, 344 through 347, 336,
337, 320, 328 and 338. The mounted kernel read checked all 541,600
bytes of launchd and EOF, then sampled the first, middle and final
pages through UBC. The file closed and a8hx unmounted. The repeated
338 is a status replay. After the first md0 attempt returned ENOENT,
another returned zero at 310, 311 and 312. Stages 251, 271, 269 and 270
show the project's diagnostic running. Apple launchd remained data.

### v51 PID 1 reads and dyld mapping

The [static diagnostic](../shim/jackpotlte/diag-init.S) still starts
from MockFS on md0. After the v50 kernel checks, the [driver](../tools/jackpotlte_vnode.h)
closes the kernel file and keeps the read-only secondary mount and
extent map for PID 1. On failure it drops the map and attempts to unmount
if mounted. The BOOT node still exposes just its first 4 KiB. The file
image never becomes a block device. There is no executable mapping or
Apple process in this test.

The only regular files exposed are `/dev/a8hx/sbin/launchd` and
`/dev/a8hx/usr/lib/dyld`. Each component resolves through the 20H392
catalog. The kernel validates the file type, mode, owner, link count
and size. Open and read use the caller's VFS context. The pager
handles page-aligned subranges of the page list and zeroes the last
partial page after the file data. The test requests a private read-only
mapping of dyld. It compares every byte with a separate read stream,
checks the expected CRC32 and EOF, and inspects the remaining 2,784
bytes in the last 4 KiB page. A mapping fault can still kill PID 1
before it can print an error.

| Stage | Evidence |
| --- | --- |
| 335, 347, 336 | Kernel read, three cached pages and close passed |
| 348 | Secondary view retained after the checks. Replayed at first console write |
| 339 | Kernel probe stopped. Record the full detail and errno. A following 353 may be a consequence |
| 349 | PID 1 read 541,600 bytes of launchd, checked EOF and CRC32 `0dfa29ee`, then closed it |
| 350 | PID 1 opened dyld |
| 351 | mmap returned. File pages may still fault |
| 352 | PID 1 compared 922,912 dyld bytes, checked CRC32 `7ee75892`, EOF, padding, munmap and close |
| 353 | One operation failed. Record the full message and the previous stage |
| 270 | Heartbeat resumed. Check for both 352 and 270 |

The expected success path skips 337 and 338. Stage 337 now indicates
cleanup after an earlier failure. The first md0 execution attempt may
still report ENOENT at stage 310. Use the subsequent result and the
PID 1 markers. Capture both ends of the display because the text wraps.

#### Host cache coverage

[The cache test](../tools/check_jackpotlte_cache_reads.py) calls the
linked ARM64 catalog lookup and file reader in Unicorn. It supplies
the local HFSX image through an identity extent and simulated sector
reads. Python resolves the inodes and interprets the mapping tables
and Mach-O load commands. The test checks both HFSX aliases, the
runtime member UUIDs, the main cache CRC, and the first and final
4 KiB of each runtime file. It excludes the separate symbols file.

The v50 and v51 readers reached the main cache and all 42 subcaches. The
two direct imports of launchd are libSystem.B.dylib and libobjc.A.dylib.
The load commands of those two and the 34 indirect required libraries
are in subcaches 01, 03, 05, 09, 11, 13, 19, 21, 25, 33 and 37.
This locates headers only. Binding, slide information, data and linkedit
can require other members. The A8 has yet to map the shared cache.
[v52](#v52-runtime-cache-survey) exercises read-only cache lookups and bounded
page reads using these results. Full root authentication and platform
protection services remain separate requirements.

#### v51 build and verification

[Build #86](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/51935195472)
used source `5971dad1c79c5d5b98d4003edf9c29c801ffb660`. The
[host tests](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/306638cc1a5f91fa87ca3e4e83d0e2dfd189b6ff)
also cover this build. The CI artifact matched GitHub's digest and the
diagnostic matched a separate ARM64 build byte for byte. Use the v34 loader
and v28 eMMC ADT with the kernel and raw diagnostic from #86.
The boot arguments were `debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT a8catalog=1`.

Use the [v46 packaging sequence](#build-and-verification) with the
source above, run ID `51935195472` and the following variables. ZIP
timestamps can differ.

```sh
ci=outputs/jackpotlte-ci86
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v51-iphoneos-dyld
name='v51 A530N iPhoneOS 16 dyld probe'
```

After packaging, run the additional userspace and cache checks
with the same local 20H392 reference in `image`.

```sh
python3 tools/check_jackpotlte_diag.py "$init" "$out.img" --root "$image"
python3 tools/check_jackpotlte_cache_reads.py "$kernel" "$image"
```

| Component | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17908105457 | 14,641,426 | `23e2a46cfe77eab7e610f2abef8cefccae7fff9b8f74200b21eb2b1311b7bc6f` |
| iPhoneOS kernel | 16,369,472 | `7a870eb441b23926ed6cde28eadd6a7dd2c8655e2a0200cfd592518f8d53360e` |
| Static PID 1 | 16,635 | `3b9b03380b6b76febf805e2be800ead8d667fffda7a104c14560fc2fe8ffe44d` |
| Payload | 15,768,784 | `1caa832647f03560275f03055ca273ea5245c51cf1e8c7ab5e754e85e39470bc` |
| BOOT image | 16,693,264 | `400c07f5a543734531eb57982a2d3ec25e5261b4348e18361f8889b14d456819` |
| TWRP ZIP | 6,207,034 | `d6a29f548658254be3a708e4374126afa60c1153416687d4e3a2cf8d70d4a6f8` |

Local package `outputs/jackpotlte-xnu-v51-iphoneos-dyld-twrp.zip`.
The package verifier compared the embedded components against the
build. The installer simulation and 35 unit tests passed. The
[PID 1 test](../tools/check_jackpotlte_diag.py) with `--root` exercised
the actual diagnostic in an emulator using both reference files and
11 injected failures. The [layout test](../tools/check_jackpotlte_layout.py)
sampled 529 p25 blocks from the A8 and ran the linked kernel functions
with simulated I/O, including a changed launchd sector, a bad vnode
range and 14 mount and paging failures. The first run modeled clean
unmount in RAM. The [cache test](../tools/check_jackpotlte_cache_reads.py)
also passed with #86. None of these PC checks establishes phone execution.

#### v51 installation

On December 26, 2026, TWRP on the SM-A530N verified the existing
17,179,869,184-byte `/data/a8ios16.img` (SHA-256
`8d6c7cc54a795e6b730bd58a1b056948a0edd6869cf73522332ba29153deec32`).
The original BOOT partition matched the [v50 backup](#v50-device-result).
The updater wrote only BOOT, verified the image prefix and returned zero.
The full 32 MiB partition matched the new image followed by the old tail.
The PC read it again after cleanly unmounting /data and saved
`outputs/jackpotlte-v51-boot-32MiB-readback.img` with SHA-256
`08228abd9ee33895d8b196915e66b057b988345da16b6575ecf5f7dd3da7ae87`.
The second layout test passed with p25 cleanly unmounted, using
529 sampled blocks and unchanged on-disk metadata. After a final BOOT
comparison, the PC sent the reboot request and recovery ADB disconnected.
Keep the v50 backup as an additional fallback.

#### v51 device result

IMG_1628 on December 26 confirms **352 v51 dyld read and mmap PASS**
followed by **270 PID 1 heartbeat resumed**. The photo shows 334, 335,
344–347 and 336, then 320, 328 and 348. After the initial ENOENT the
second md0 activation returned zero, as did stages 311 and 312. The
static diagnostic reached 271 and 269. Stage 349 confirms a complete
launchd read through the mounted filesystem. Stages 350–352 confirm
dyld open, private read-only mapping and comparison with all 922,912
bytes, including the separate EOF and zero-padding checks. The full
BOOT digest matched again in TWRP. Apple launchd and dyld were read
as data. The system has yet to start Apple services.

### v52 runtime cache survey

The [v51 result](#v51-device-result) establishes that the A8 diagnostic can
read launchd and privately map dyld. v52 asks whether the same process can
also page in data from every runtime cache member. The system still starts
the project's static PID 1 from MockFS on md0. The secondary mount stays
read-only with noexec, nodev and nosuid. No Apple binary runs in this test.

[The filesystem](../tools/jackpotlte_vnode.h) exposes only the exact new
components under `/dev/a8hx/System/Library/Caches/com.apple.dyld/`.
The main file is `dyld_shared_cache_arm64`. The suffixes run from .01 to
.42, with .27 and .41 ending in `.dylddata` and .28 and .42 ending in
`.dyldlinkedit`. The [catalog reader](../tools/jackpotlte_hfsx.h)
resolves each HFSX hard link internally. It saves the inode number
before another lookup can overwrite the catalog buffer. The private
directory and separate symbols file stay outside the exposed tree.
The driver checks the file owner, mode, link count and exact length
before publishing the file's catalog ID and fork.

[PID 1](../shim/jackpotlte/diag-init.S) opens one file at a time.
It checks the 42-entry descriptor table at file offset `0x2a7f0`
(2,352 bytes, CRC32 `f588d14b`) and compares the corresponding UUID
in each subcache header. For each mapping range it compares the first
and last 4 KiB from pread with a private read-only mmap at the same
file offset. The complete run makes 146 pread calls for the headers,
table and 102 samples. It unmaps each page and closes each file.
The rolling CRC32 over the sampled pages in order must be `0551508c`.
This covers the edges of each range. The interior pages remain untested.

#### v52 screen guide

Read the version and label beside each stage. The console wraps and
older lines can remain below the most recent line.

| Stage | Interpretation |
| --- | --- |
| 348, 349–352 | Mount retained, launchd read and full dyld comparison as in v51. |
| 354 | Started the cache survey after the dyld check. |
| 355 | The main file's descriptor table passed. Subcache checks follow. |
| 356 | Closed the main file and members 01–28, including the first data and linkedit pair. |
| **357** | All 43 files and 51 ranges passed, including cleanup and the aggregate CRC. |
| **270** | Diagnostic heartbeat resumed. This can also follow a failed survey. |
| 339 or 353 | Record the full mount or diagnostic failure and the previous line. |
| 400–442 | Subtract 400 for the member number. Zero means the main file. Keep the reason, such as pread, mmap or page mismatch. |
| 443 | Aggregate range count or CRC failed. |

Require **357 and 270** on the device. If the screen stops between
markers, capture both ends and any panic. A missing 357 alone cannot
identify the operation that stopped.

#### What remains for system startup

The cache survey never calls the shared-region mapping syscall.
In [XNU 8796's BSD setup](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/vm/vm_unix.c#L2541-L2576),
the non-CSR path checks the cache volume against the process root
and the preboot cryptex volume. A separate a8hx mount under devfs
satisfies neither role. The [source check](../tools/check_jackpotlte_target.py)
now also compares `bsd/vm/vm_unix.c` with the clean tree. Keep the
upstream checks in place. The next system integration work needs a
compatible authenticated root and platform services. Verify those
requirements before attempting Apple PID 1, then distinguish cache
mapping return status from service startup using the
[v44 trace guide](#v44-full-root-exec-trace).

#### v52 build and verification

[Build #87](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/51971246257) used
[source 25ced4f](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/25ced4f51eb081c7965e74d4f7c815a6064902d0).
The [host checks](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/44541859211638b3e19b3f53993c9bcc6c083df6) are separate from that
kernel build. The downloaded artifact matched GitHub's SHA-256.
PID 1 matched a separate ARM64 build byte for byte.

Use the [v46 packaging sequence](#build-and-verification) with the v34
loader and v28 eMMC ADT. Set the source commit to
`25ced4f51eb081c7965e74d4f7c815a6064902d0`, run ID to `51971246257`
and boot arguments to `debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT a8catalog=1`.

```sh
ci=outputs/jackpotlte-ci87
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v52-iphoneos-cache
name='v52 A530N iPhoneOS 16 cache probe'
```

After packaging, use the existing local 16 GiB 20H392 reference as
`image` for the additional checks. The catalog test uses a POSIX host.

```sh
python3 tools/check_jackpotlte_diag.py "$init" "$out.img" --root "$image" --kernel "$kernel"
python3 tools/check_jackpotlte_cache_reads.py "$kernel" "$image"
CC="clang -fsanitize=address,undefined -O1 -g" python3 tools/check_jackpotlte_catalog.py "$image"
```

| Component | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17922435721 | 14,667,295 | `75e2f3ed2a81db6d8405ef5188e61f4de8eefa2c84efada683ff9856baaa7e28` |
| iPhoneOS kernel | 16,369,600 | `c50380b952bd79231eab66acb3cb9d403bddc708ad705743feb22da4e5a86281` |
| Static PID 1 | 16,635 | `a064fefc25772e293a987765f3af0e8dca86043e6e7e2243e9d231986d8cb8fc` |
| Payload | 15,768,912 | `d60d6ecc4e91e7a944cf0c9a244c07b2899c16acaf99f23128e1f6dd6bab89ed` |
| BOOT image | 16,693,264 | `45502d9eca500df5b22a2280e7b39f5e6f8195eaeee62f8ff519eab40305e6d1` |
| TWRP ZIP | 6,209,274 | `242f264b52a814c45329608ddaada38d40399d803bfbe5246e4168ded3d4727c` |

Local ZIP `outputs/jackpotlte-xnu-v52-iphoneos-cache-twrp.zip`. A rebuild may
differ in ZIP timestamps. The package verifier, installer simulation,
36 unit tests and catalog sanitizer checks passed. The local ARM64
emulator exercised PID 1 against the image with 11 launchd and dyld
failure cases and 10 cache failure cases. The linked vnode test
resolved 43 distinct files and compared 102 read and page-in results
with the PC reference. It checked access restrictions, EOF and invalid
names. The first [layout test](../tools/check_jackpotlte_layout.py)
sampled 637 p25 blocks from TWRP, modeling a clean unmount in memory.
The PC also injected a changed launchd sector, an invalid vnode range
and 14 mount and paging failures. These checks simulate XNU services
and disk I/O on the PC. They cannot confirm the on-device result.

#### v52 installation

On December 27, 2026, the SM-A530N BOOT partition matched the [v51
backup](#v51-installation) before the test. The existing root-owned,
mode 0400 `/data/a8ios16.img` matched the PC's 17,179,869,184-byte
20H392 file, SHA-256
`8d6c7cc54a795e6b730bd58a1b056948a0edd6869cf73522332ba29153deec32`.
The PC verified the ZIP in TWRP temporary storage. The installer
verified the staged image again, wrote only BOOT and returned RC=0.
The readback of the first 16,693,264 bytes matched the BOOT image
above. The full 32 MiB partition matched that image followed by
the unchanged v51 tail. After a clean unmount of /data the PC saved
`outputs/jackpotlte-v52-boot-32MiB-readback.img`, SHA-256
`c0f42468133ec8d52bd110e958233bd167261f3631105e44dcbe5820f33618e3`.
The second layout check sampled 637 blocks with p25 unmounted and
unchanged on-disk metadata. A final comparison matched all 32 MiB
before reboot. Preserve the [v51 backup](#v51-installation) for rollback.

#### v52 device result

IMG_1636 shows **355 v52 cache table 42 entries OK**, then **400 v52
cache munmap failed** and **270 PID 1 heartbeat resumed**. The display
wrapped after 354. Stages 348, 349–352, 271 and 269 passed. File 00
is the main cache. The survey stopped before 356 or 357. The photo
does not show an errno or offset. The full BOOT readback still
matched v52 after the phone returned to TWRP.

The original PC model returned an aligned address for every mmap.
[XNU's ARM64 loader](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/kern/mach_loader.c#L509-L524)
sets a 16 KiB map granule for a 64-bit process. This is distinct from
the kernel's 4 KiB pages. [mmap](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/kern/kern_mman.c#L319-L329)
rounds down the file offset and [returns the base plus the in-page offset](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/kern/kern_mman.c#L900-L907).
[munmap](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/kern/kern_mman.c#L1024-L1056)
rejects an unaligned address. With that behavior the unmodified #87
diagnostic passed offset zero, then passed base + `0x3000` to munmap
for the sample at `0x5b000`. The emulator returned EINVAL and captured
`A8C 006` followed by a heartbeat, matching the screen. This explains
the symptom without assuming the phone supplied the unprinted errno.

### v53 cache alignment and library reads

The [v52 device result](#v52-device-result) narrowed the failure to
cleanup of the main cache file. The [static PID 1](../shim/jackpotlte/diag-init.S)
now rounds each file offset down to a 16 KiB boundary and requests a
read-only private mapping of 16 KiB. It compares the requested 4 KiB
at the correct offset within the mapping, then passes the returned
base and the full mapped length to munmap. For the second sample,
the file offset is `0x5b000`, the mapping starts at `0x58000` and
only the comparison uses the `0x3000` displacement.

The original 43-file survey still checks both ends of 51 mappings.
After its aggregate CRC passes, PID 1 reopens 11 subcaches and checks
38 more 4 KiB pages containing Mach-O headers and load commands for
the two direct and 34 indirect required libraries of launchd. The
[host reader](../tools/check_jackpotlte_cache_reads.py) derives these
locations from 20H392. PID 1 uses a fixed, sorted list specific to
that image. The successful path makes 184 pread calls and compares
140 pages against private mappings. The two ordered sample CRC32
values are `0551508c` and `93383ee4`. These detect incorrect reads
and do not establish authenticity.

#### v53 screen guide

After 352, 354 and 355, look for **358 → 356 → 357 → 359 → 270**.
The display wraps. Capture both the top and bottom of the screen.

| Stage | Meaning |
| --- | --- |
| **358** | Both main file samples compared correctly, both unmapped and the file closed. This clears the v52 failure point. |
| 356 | The survey finished member 28. |
| **357** | All 43 files and 51 ranges passed the original test. |
| **359** | The 38 library header pages passed the count, comparison and CRC checks. |
| **270** | The diagnostic resumed its heartbeat. This also happens on failure. |
| 339 or 353 | Capture the mount, launchd or dyld error text. |
| 360 | munmap returned EINVAL. Keep the following member error as well. |
| 400–442 | Subtract 400 to get the member number. Record the reason and whether 357 was already visible. |
| 443 or 444 | Count or CRC failure in the original survey or library pass, respectively. |

The root remains MockFS on md0. The secondary a8hx filesystem remains
read-only and mounted with noexec. A 359 result would confirm sample
reads. [System startup](#what-remains-for-system-startup) still requires
a suitable authenticated root, platform services, shared-region setup
and separate on-device evidence of Apple process execution.

#### v53 host checks

The [ARM64 harness](../tools/check_jackpotlte_diag.py) models mmap's
in-page displacement, then invokes the compiled XNU munmap function
for the actual diagnostic arguments. It supplies a synthetic current
map and intercepts the final VM deallocation. The kernel runs its
alignment, overflow and length checks. With a 16 KiB user map the #87
binary returns the v52 error on sample two. With the new binary both
4 KiB and 16 KiB user maps complete all 140 comparisons. The fault
tests exercise eleven launchd and dyld failures and fourteen cache
failures, including EINVAL, a failed library reopen and a corrupted
library sample. The linked renderer covers the new messages through 444.

The PC separately resolves 173 segments of the 36 cached libraries
against the unslid mapping table. A file offset alone can identify
different bytes in different members. Data and linkedit add members
27, 41 and 42 to the 11 header files. Reading the two ends of each
segment covers 119 distinct 16 KiB windows across 14 members, with
CRC32 `a8016026` in member and offset order.

All 51 runtime mappings in this image are 16 KiB aligned. Four version
2 relocation tables in members 27 and 41 use 4 KiB pages. These sizes
serve different purposes. The [linked reader test](../tools/check_jackpotlte_cache_reads.py)
runs XNU's [page slide routine](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/osfmk/vm/vm_shared_region.c#L3373-L3394)
on private copies of the selected data pages. It checks both a zero
slide and a 16 KiB slide against an independent calculation. All 246
pages matched, including 227 with relocation chains. The PC test
neither installs a shared region nor runs code from the iOS image.

#### v53 build and verification

[Build #89](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52054537289) passed at
[6451b4a](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/6451b4a95a776cf156e3119ec9906acbd909f8ff).
Build #88 stopped at artifact collection. Its log showed the helper
applying the optional CoreSymbolication patch to a file we now compare
with upstream. The [workflow](../.github/workflows/jackpotlte-xnu.yml)
pins the helper and excludes that patch. Both source comparisons
passed in #89, including `bsd/vm/vm_unix.c`. The [host checks](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/001d9f92525e7ecd4b2158c63210a4b23ff38329)
are separate from the kernel build. Only #89 was used for packaging.
Its archive digest, internal checksums and independently assembled
PID 1 matched.

Use the [v46 packaging sequence](#build-and-verification) with the v34
loader, v28 eMMC ADT, source commit `6451b4a95a776cf156e3119ec9906acbd909f8ff`,
run ID `52054537289` and unchanged [v52 boot arguments](#v52-build-and-verification).
Use these values and run the additional [host checks](#v52-build-and-verification).

```sh
ci=outputs/jackpotlte-ci89
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v53-iphoneos-libraries
name='v53 A530N iPhoneOS 16 library probe'
```

| Component | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17954078608 | 14,656,093 | `f2698825b475721dd5124780ad66cff386fb56f700e8f8b43921cd24f990dafc` |
| iPhoneOS kernel | 16,369,600 | `1b09afce7d45180227f503a4caa1ca5989092834af7aab06e97856b5ce588682` |
| Static PID 1 | 16,635 | `9fc0af87dda67ea0f0ae146cd918e266b01af34f0c94cfdf79b7970443fbf3ad` |
| Payload | 15,768,912 | `d3ec7df51680b19f7f49b75794b45b611b0eb24480578f0182b6bf014b1e8245` |
| BOOT image | 16,693,264 | `a9c02a4899997a5b8656dcc7b892740aa3c8ebace7e8ee890f4684e5eec23963` |
| TWRP ZIP | 6,209,604 | `2e8a8004560549e8777159eb78a1b9f4d45e5585ed2ffcec1543907bcaf2d3b9` |

Local ZIP `outputs/jackpotlte-xnu-v53-iphoneos-libraries-twrp.zip`. ZIP timestamps
may change on rebuild. The package verification, 39 unit tests,
17 simulated installer cases, catalog sanitizer checks, root device,
console and MockFS tests passed. No Apple files or partition backups
are included in this repository.

#### v53 installation

On December 27, 2026, the full SM-A530N BOOT partition matched the
[v52 backup](#v52-installation). Both the PC reference and the root-owned
0400 file `/data/a8ios16.img` matched the 17,179,869,184-byte 20H392
image with SHA-256 `8d6c7cc54a795e6b730bd58a1b056948a0edd6869cf73522332ba29153deec32`.
The [layout test](../tools/check_jackpotlte_layout.py) used 1,085 p25
blocks read through TWRP. The PC modeled a clean unmount and ran the
linked filesystem callbacks. The test resolved 43 distinct file IDs,
reopened 11 members, and matched 140 reads and full 16 KiB page-ins.
It also exercised EOF and access controls, an altered launchd sector,
a bad vnode range and 14 mount and paging failures. These are simulated
faults in PC memory.

The PC checked the ZIP digest in TWRP temporary storage. The installer
rechecked the entire iOS image before writing only BOOT. It returned
RC=0. The first 16,693,264 bytes matched the BOOT image above. A
separate readback of all 32 MiB matched the v53 image plus the
unchanged tail of v52. After sync and a clean unmount of /data, the
PC saved and checked `outputs/jackpotlte-v53-boot-32MiB-readback.img`,
SHA-256 `0b50737f0d879e504932247e322a68c0b843abf171b52cb970393ccd8920e4e1`.
The unmounted layout test passed all 140 comparisons using 1,085 p25
blocks with unchanged on-disk metadata. The full BOOT matched again
immediately before reboot. Keep the [v51 fallback](#v51-installation)
for recovery.

#### v53 device result

**Passed on the SM-A530N.** IMG_1646 wraps from the bottom of the
screen to the top. It shows the v53 launchd and dyld checks at 349–352,
then 354, 355, **358**, 356, **357**, **359** and **270**. The main
cache unmapped and closed, all 43 files and 51 ranges passed, the
38 header pages for 36 libraries passed, and PID 1 resumed its
heartbeat. This clears the v52 failure on hardware. These were separate
short-lived mappings made by the static diagnostic. Stage 313 identifies
the md0 control. The complete 32 MiB BOOT partition still matched the
saved v53 readback after returning to TWRP. Preserve v53 for rollback.

### v54 private cache mappings

**[Passed on the SM-A530N](#v54-device-result) on December 27, 2026.**
The project’s static PID 1 still runs on md0. The iOS image is a
read-only, noexec secondary mount. The test neither runs Apple programs
nor installs a system shared cache.

#### v54 screen guide

Read from the bottom back to the top if the console wraps. After
[v53's checks](#v53-screen-guide) with v54 labels, watch for **359 →
377 → one of 361–363 → 365 → 366 → 367 → 368 → 369 → 370 → 270**.
Capture the query and any error even when the heartbeat resumes.

| Stage | Interpretation |
| --- | --- |
| 377 | PID 1 finished the library header test and started the private layout test. |
| 361 | Region query returned ENOMEM. An empty region can give this result. It does not by itself diagnose low RAM. |
| 362 | Region query returned EINVAL. XNU found no region for the task. |
| 363 | The query returned a nonzero start address. |
| 364 | Unexpected query result or zero address. The probe stops here. |
| 365 | Reserved a private inaccessible address range. |
| 366 | All 51 mappings coexist and the 43 file descriptors have closed. |
| 367 | Both 4 KiB ends of every range matched the expected combined CRC. |
| 368 | The 119 distinct 16 KiB boundary windows for 173 library segments matched the expected combined CRC. |
| 369 | PID 1 released the reservation. This also happens after partial failure. |
| 370 | The second region query matched the first in status and address after both CRC checks passed. An empty region can stay empty. |
| 371–372 | Reservation failed or the layout was invalid. |
| 373–374 | Range or segment CRC mismatch. |
| 375–376 | Release failed or the second query differed. |
| 400–442 | Subtract 400 for the member number. Record the operation and whether 377 appeared first. |
| 270 | Diagnostic heartbeat resumed. Check for 370 separately. |

#### v54 build and verification

[Run #90](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52062870095) built
[a3a598c](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/a3a598c91fb29bed5adef503113e88c0f96c148e). Use the [v46 packaging sequence](#build-and-verification)
with the [v52 boot arguments](#v52-build-and-verification), the v34
loader and v28 eMMC ADT. The [host tests](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/110afe3eaf244275ba738ead51e989c4efb44e7b)
and [dyld trace](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/2d6cf8263d00dbc359cd8f7c290c424ae95dd982)
are separate from the built kernel.

```sh
ci=outputs/jackpotlte-ci90
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v54-iphoneos-private-cache
name='v54 A530N iPhoneOS 16 private cache probe'
```

| Component | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17957926905 | 14,651,227 | `1389bd75e89c796d9d83836c92d25475435e6ba357a2325b5365351745db4308` |
| iPhoneOS kernel | 16,369,600 | `d399aa1a1e1bd3343be46193d6d3ccf2265766d634f6d8fe86d46055cf38478a` |
| Static PID 1 | 16,635 | `a5c0c3abde683f50f82de4b809427c257ffa8521a7225a3bbdc4849e18fddb8d` |
| Payload | 15,768,912 | `b14cf86421550dbc1ec4a8cd3dfb945c4d98f911b3087ac0cfec4157949859fe` |
| BOOT image | 16,693,264 | `8ea32bc8f01c0802f2769a8cf4a064a8585b30f48a13f1fb421b6f147cd7fa6b` |
| TWRP ZIP | 6,211,615 | `e1b47a9eed03ad37ffb596fd96b624afe23835bd554cab494fec770c9dc5281d` |

Local ZIP `outputs/jackpotlte-xnu-v54-iphoneos-private-cache-twrp.zip`.
The downloaded archive and its internal checksums matched, and a
separate assembly of PID 1 matched the CI executable. The package,
39 unit tests, 17 simulated installer cases, catalog sanitizer,
root device, console, MockFS and 246 slide-page checks passed.

The [assembly](../shim/jackpotlte/diag-init.S) uses a private
`0xaade4000`-byte virtual reservation, excluding the 16 KiB dynamic
configuration area. This does not allocate the entire span in RAM.
Each MAP_FIXED target is a static offset from the returned base,
checked for alignment, ordering and bounds. Gaps keep PROT_NONE.
Only read access is requested. The [host harness](../tools/check_jackpotlte_private.py)
derives the 51 rows and 119 offsets independently from 20H392 and
compares them with the assembled tables. It exposes only the sampled
windows in Unicorn after all descriptors have closed. The combined
CRCs are `0551508c` and `a8016026`. Tests cover both page sizes and
13 additional cases including partial mapping, corruption and release
errors. The host simulates VM allocation and file descriptor lifetimes.

Both queries pass a non-null output pointer. Tests run the linked
[BSD handler](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/vm/vm_unix.c#L2081-L2176)
and [VM lookup](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/osfmk/vm/vm_shared_region.c#L991-L1054)
with synthetic task and region state. Absent, empty, populated and
failed copyout returned 22, 12, 0 with the expected address, and 14.

#### v54 installation

The 32 MiB [v53 backup](#v53-installation) matched p12 before installation.
The existing 16 GiB file on p25 matched the 20H392 digest before installation
and again in the TWRP installer. The host verified the ZIP hash in TWRP
temporary storage. The installer wrote only BOOT and returned RC=0. The host
verified the entire 32 MiB against the new image plus the unchanged v53
tail, cleanly unmounted /data and saved
`outputs/jackpotlte-v54-boot-32MiB-readback.img` with SHA-256
`9f5502b92472b19a80d3d2c880b08d2afdf92d91dc1ea0eb6d68aba9527f8067`.
The final BOOT readback matched immediately before reboot.

The [linked layout test](../tools/check_jackpotlte_layout.py)
sampled 1,397 blocks in each pass, first modeling clean shutdown in PC
memory and then reading the unmounted partition with unchanged metadata.
It verified 140 reads and 16 KiB page-ins, then 102 edge and 119 segment
samples through the compiled vnode page-in callback after close.
These are PC executions with actual A8 storage reads. The photo below
provides independent evidence of the checks running on the A8.

#### v54 device result

IMG_1657 shows 349–352 and 354 before the console wraps. Read the top
as **355 → 358 → 356 → 357 → 359 → 377 → 361 → 365 → 366 → 367 → 368
→ 369 → 370 → 270**. The static PID 1 reserved private address space,
kept 51 read-only mappings of 43 files live after close, checked both
ends of each range and matched 119 windows across 173 segments in 36
dependencies. Cleanup succeeded and the heartbeat resumed. Both system
shared-region queries returned `ENOMEM`, consistent with an empty region.
This says nothing about physical RAM exhaustion. The test did not run
Apple's dyld or launchd.

On the PC, run `python tools/check_jackpotlte_coverage.py "$kernel" "$root"`
with the linked kernel and the local 16 GiB 20H392 image. The embedded
CodeDirectory hashes matched 127 launchd and 220 dyld 4 KiB slots and
166,777 cache 16 KiB slots covering 2,732,474,368 bytes across 51 ranges.
These ad hoc signatures have empty CMS wrappers. Matching the embedded
hashes establishes internal consistency only. Platform trust and root
authentication remain unverified.

#### Early iOS 16 dyld trace

Run `python3 tools/check_jackpotlte_dyld.py work/v41 --kernel "$kernel"`
with the two local 20H392 executables. [The harness](../tools/check_jackpotlte_dyld.py)
requires their original hashes. It maps both commpages with 4 KiB
kernel and 16 KiB user page shifts. It stops before answering the first
policy request. No guest syscall reaches the host OS.

Across two slides, two executable names, two region results and three
path outcomes, **24 PC traces** reached the same request at dyld offset
`0x1011c`. The sequence on the normal path was `mprotect`, task and
reply ports, thread ID, ARM thread setup, `shared_region_check_np`,
a VM allocation and guard page, `getpid`, read-only executable reopen,
`F_GETPATH`, close and `__mac_syscall("Sandbox", 2, …)`. An ENOENT path
result still reached the request. With ENOTSUP on reopen, dyld tried
`/sbin` with O_DIRECTORY. Returning ENOTSUP there also reached the
request. The stack, ports, VM and syscall replies are synthetic.

The linked v54 A8 build has the eight BSD and four Mach dispatch entries
used in this trace and the ARM thread handlers. A literal search of v54
found no NUL-terminated `Sandbox` name. The v55 inventory itself adds
that name. This cannot establish which policies are registered
at runtime. [XNU's dispatcher](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/security/mac_base.c#L1567-L1621)
needs a matching policy callback. Verify its availability and actual
return along with [the root and platform requirements](#what-remains-for-system-startup).
Keep the policy request unanswered in simulation. A private layout pass
cannot establish that Apple launchd ran.

### v55 dyld startup services

The SM-A530N still boots the project’s [static PID 1](../shim/jackpotlte/diag-init.S)
on md0 with read-only, no-exec a8hx under devfs. After the [v54 private
cache checks](#v54-device-result), it tests services seen in the [PC dyld
trace](#early-ios-16-dyld-trace). The diagnostic never executes the iOS
files, asks the policy to authorize anything or changes the policy list.

#### v55 screen guide

The console wraps. Read on from 370 with the top rows in view. Record
the policy line separately from the startup result and the heartbeat.

| Stage | What the A8 observed |
| --- | --- |
| 378 | A policy named `Sandbox` has a syscall callback. This says nothing about its answer. |
| 379 | No policy with that exact name was registered at this instant. |
| 380 | The name was present without a syscall callback. |
| 381 | The MAC framework was compiled out. The checked #91 build requires it. |
| 382 → 383 or 384 | Startup checks began. The commpage advertises a 4 KiB or 16 KiB kernel respectively and a 16 KiB user page. 385 means unexpected shifts and suppresses 453. |
| 386 | An anonymous 16 KiB scratch page preserved its data through read-only protection and was released. 387–389 distinguish allocation, protection or data, and release errors. |
| 390 → 392 | Task and reply ports, thread ID and thread-local storage round trip passed. Failures are 391, 393 and 394 respectively. |
| 395 → 397 → 445 | Mach allocated 272 KiB, accepted a final 16 KiB guard and preserved data at both ends of the usable area. Memory and port rights were released. The test avoids touching the guard. Failures are 396, 398, 399 and 446. |
| 447 | PID 1 reopened launchd read-only and `F_GETPATH` returned exactly `/dev/a8hx/sbin/launchd` including NUL. 448–452 mean open, ENOENT, other fcntl error, mismatch and close respectively. 454 means the PID check failed. |
| 453 → 270 | The startup checks passed and the diagnostic resumed its heartbeat. 270 alone can follow an error. |

If 379 or 380 appears, check the availability of a compatible policy
provider before treating a Sandbox request as serviced. The linked XNU
dispatcher returns `ENOPOLICY` (103) with an empty table, an unrelated
name or a missing callback in the PC fixtures. This result is conditional
on completing the preceding checks in the dispatcher. Only actual runtime
evidence can establish how a request from dyld would return. If 449–451
appears, inspect name and parent propagation across the devfs mount in
`lookup_consider_update_cache` and `vn_getpath_ext`. ENOENT alone did
not prevent the PC trace reaching the policy request.

The remaining [root and shared-region requirements](#what-remains-for-system-startup)
are independent of 453. The [reference port](https://github.com/oosexgang/hakios-xnu-kernel/blob/HEAD/Documentation/darwin26-boot.md)
describes a different Qualcomm board, XNU generation and RAM boot path.
Its reported UI results are separate from evidence for this Exynos phone.

#### v55 build and verification

[Run #91](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52094981717) built
[b8031a7](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/b8031a7dd71e81367b0d44c688406f4f903baf3d).
Use the [host checks](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/a8480fecf9617acf42d1caa32188f162a50937b4)
with the [v46 packaging sequence](#build-and-verification), v34 loader,
v28 eMMC ADT and unchanged [v52 boot arguments](#v52-build-and-verification).

```sh
ci=outputs/jackpotlte-ci91
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v55-iphoneos-dyld-services
name='v55 A530N iPhoneOS 16 dyld services probe'
```

| Component | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17971630174 | 14,422,104 | `0f6c1e81e3527074460aa2b50e55948ab0da54bebbfa7a24de5b61e158082132` |
| iPhoneOS kernel | 16,353,216 | `b8e2e52b66fbed42d69d3d1f481b29edd446ed98cfdc5b8a46896aa3ce77253d` |
| Static PID 1 | 16,635 | `15b4989e1a96823702ef1660838c9e4c8ac3fb96ffdee8eba76918e88e3f5825` |
| Payload | 15,768,912 | `a15f4e09be3a5dfc0bb5b15b344552205592712edf01e24a4638057497dc3145` |
| BOOT image | 16,693,264 | `073bb42cb90d8e45cdcfb9acef2f5fbd4013c78ff44061daf6225cf504f3f3f9` |
| TWRP ZIP | 6,212,851 | `d9ee37ec87ee9a1d0c3241964c1dd1df393c13aa3f72d995369410c229fa6faf` |

Local ZIP `outputs/jackpotlte-xnu-v55-iphoneos-dyld-services-twrp.zip`.
The GitHub digest, internal hashes and independently assembled PID 1
matched. Package validation, the installer simulation, 42 unit tests,
catalog sanitizers, MockFS, root, console and cache checks passed on
the PC. The [diagnostic tests](../tools/check_jackpotlte_services.py)
cover both VM granularities, 21 additional cases and the five linked
Mach RPC wrappers with synthetic task, VM and IPC services. The
[console harness](../tools/check_jackpotlte_console.py) tests all three
registration outcomes with synthetic table entries. The separate
[dyld harness](../tools/check_jackpotlte_dyld.py) verified eight BSD
and seven Mach dispatch entries and stopped at the same first policy
request in 48 traces across both kernel page shifts. No response was
injected. A local replay of the 46 donor patches and A8 preparation
passed the expanded source comparison including the MAC framework
and Mach RPC implementation.

#### v55 launch configuration on the PC

The [linked catalog test](../tools/check_jackpotlte_launch_reads.py)
uses the separate [original-launch reference](#restored-launch-cache-on-a-separate-pc-image).
It checks the 16 GiB reference digest, then runs the compiled ARM64 HFSX
lookup and read routines on the PC with simulated eMMC. This path
tests the kernel's catalog code directly, outside the limited a8hx VFS.

```sh
python3 tools/check_jackpotlte_launch_reads.py "$kernel" "$reference" "$staging/os-root.tar"
```

All **537 files** matched the archive after 36,609 simulated sector
reads, including the original 1,456,980-byte launch cache. The job
dictionaries had 532 entries and 524 distinct program paths with no
changes, additions or omissions. Three more host tests cover input
bounds, case, chunking, bad file types, short reads and the cache digest.
The 45-test suite passed. The [phone image](#launch-configuration-comparison)
still has the older 530-job cache. The phone installer checks its digest
and the static diagnostic never uses that cache. Do not conflate this
comparison with an on-device launchd run.

#### v55 installation

On December 27, 2026, the 32 MiB SM-A530N BOOT partition matched
[the v54 backup](#v54-installation) before installation. The existing
16 GiB read-only image matched the expected digest before the test
and again in TWRP. The ZIP hash matched in temporary storage.
TWRP wrote only BOOT, verified its image digest and returned RC=0.
The entire partition matched the new image and the unchanged v54 tail.
After a clean /data unmount, the PC saved and verified
`outputs/jackpotlte-v55-boot-32MiB-readback.img` with SHA-256
`6ef1673c6e5911fb7953b192ae8f528aa4916e2abe375a88af25af2f3aa6e149`.

The host ran the linked kernel against 1,397 blocks from p25 with a
modeled clean unmount and repeated the checks against the clean,
unmounted partition. Both passed, including 102 range edges and 119
segment windows after close. These were PC runs using USB reads.
The full BOOT readback matched again before the reboot command.
#### v55 device result

The December 27 photos 230411 and 230418 show the wrapping console.
The md0 diagnostic ran, read launchd, mapped dyld and completed the
cache survey, including 361 (empty region), 365–370 and the repeat
check. Stage 379 found no registered Sandbox policy. No Apple code
made a policy request in this run.

The commpage reported 4 KiB kernel and 16 KiB user pages at 383.
Stages 386, 390, 392, 395 and 397 passed. **446 reported a port
release error, then 270 resumed.** The shared error label covers
both receive and send rights and can overwrite 399. Neither VM
cleanup nor the specific failing right can be inferred. This path
exits before F_GETPATH and the 453 summary. There is no evidence
of Apple launchd, a populated shared region or a lock screen.

XNU [rejects the last pinned send reference](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/osfmk/ipc/ipc_right.c#L1169-L1176).
This is a plausible cause, not a measured return code. The upstream
[startup code](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/libsyscall/mach/mach_init.c#L132-L137)
keeps a task-self reference for the process lifetime.

### v56 Mach IPC and SpringBoard reads

v56 keeps the first task-self send right, balances a second reference
to the same port and checks the process ID via a Mach message. It
reports VM and receive-right cleanup independently and continues to
the path check after a port error. The separate SpringBoard check
reads 112,960 bytes through a8hx, compares CRC32 `5935144f`, checks
EOF and closes the file. Apple code cannot execute through this mount.
The static diagnostic remains PID 1 on md0.

#### v56 screen guide

Read the bottom of the console and continue at the top after it wraps.
Keep the version with each stage. Some v55 numbers changed meaning.

| Stage | What to record |
| --- | --- |
| 349, 352, 357, 359, 365–370 | Read, mapping and private cache checks. At 361 the system shared region returned ENOMEM. |
| 378–381 | Separate policy inventory. 379 means no registered Sandbox policy. |
| 455 | SpringBoard read, CRC, EOF and close passed. 456 means open failed, 457 covers data and EOF, 458 means close failed. |
| 382–398 | See the [v55 startup checks](#v55-screen-guide) for page sizes, scratch protection, ports, TLS and VM. |
| 459 | Balanced the extra task send reference. 460 indicates a different name, 461 a release failure and 469 an invalid capability. |
| 468 → 462 | PID 1 received a valid task_info audit token via mach_msg2. 463 means transport failure, 464 malformed or error reply and 465 unexpected PID. |
| 466, 467 | Released Mach VM and the receive right. Look for 399 on VM failure, 446 on receive release failure or 470 on invalid right. |
| 445, 447 | Temporary resources released and launchd path confirmed. 448–452 cover reopen, missing path, path syscall, mismatch and close. 454 means PID check failed. |
| 453, 270 | Startup probe passed, then heartbeat resumed. 270 alone only shows the diagnostic survived. 453 does not require a Sandbox provider. |

#### v56 build and verification

[Run #92](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52128458002)
built [3240bec](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/3240becaa204ce5a05cd21891939993f4c13bc2e).
Use [host tools 9a92411](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/9a92411ac3961e3c365cbe977124b23fd11c176f)
with the [v46 packaging sequence](#build-and-verification), v34 loader,
v28 eMMC ADT and [v52 arguments](#v52-build-and-verification).

```sh
ci=outputs/jackpotlte-ci92
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v56-iphoneos-mach-ipc
name='v56 A530N iPhoneOS 16 Mach IPC probe'
```

| Component | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 17984496215 | 14,525,971 | `4189b5d52bd919357a9e4ba79313711a7c834b18be24de85e68bf4b611fd665d` |
| iPhoneOS kernel | 16,385,984 | `d1ebc3e6c27df63bd8b80d46485fcdaa52a741b7f20f6a7e3ef0cc0af7cadf5f` |
| Static PID 1 | 16,635 | `1f62d3e3d1c4d51f8f48e98e6d7e69fbd788e788806ebbcf96f2745cd9379d23` |
| Payload | 15,785,296 | `5bfc14de75171d25709972407386ef5dc3caeec1fb4747614999f6351cf61669` |
| BOOT image | 16,709,648 | `7eefb69cf02df173a91755f80c042a01916a194031cde17363e5f58d18559694` |
| TWRP ZIP | 6,213,838 | `724163a6be1cad02c882baa9b98dc12ad714cf00cd13c3a0bb457f9ff38aec00` |

The CI digest and component checks passed. The independent local PID 1
build matched byte for byte. Host checks included 48 unit tests, the
installer simulation, catalog sanitizers, root, MockFS, console, cache
and [Mach service tests](../tools/check_jackpotlte_services.py).
The linked ARM64 task_info server accepted the request and rejected
malformed messages in emulation. The harness simulates transport and
the task query. Only the phone can confirm the complete trip through IPC.

#### v56 display and launch jobs on the PC

```sh
python3 tools/check_jackpotlte_display.py "$kernel" "$out.img"
python3 tools/check_jackpotlte_launch_reads.py "$kernel" "$reference" "$staging/os-root.tar" --programs --display
```

The first command runs the linked console renderer with simulated DECON
registers and RAM. It checked the last glyph, wrap and surrounding memory.
The A8 uses 1080 × 2220 pixels, stride 4320, or 9,590,400 visible bytes
in 20 MiB at `0xec000000`. No IOCoreSurfaceRoot, AppleCLCD or
IOMobileFramebufferUserClient name appeared in the v56 symbol table.

The second command uses the [separate PC image](#restored-launch-cache-on-a-separate-pc-image).
All 537 files and 532 jobs matched. Of 524 distinct paths, 520 programs
matched bytes, ownership and mode. NFQRCoded, dietapplecamerad,
dietappleh13camerad and sntpd were absent from both sources.
fusiond requires FusionPluginKit outside the cache. The phone still has
the 530-job version. Keep these datasets separate.

| Job | Direct imports | Required cache images | Header pages | Segments | Boundary windows |
| --- | ---: | ---: | ---: | ---: | ---: |
| SpringBoard | 4 | 1,003 | 1,597 | 4,902 | 3,348 |
| backboardd | 45 | 265 | 336 | 1,289 | 931 |
| runningboardd | 6 | 98 | 112 | 469 | 367 |

The dependency graph includes 1,009 distinct required images across the
three jobs. The table counts planned windows. Actual page-ins need device evidence.
See [system startup requirements](#what-remains-for-system-startup).

#### v56 installation

On December 28, 2026, the SM-A530N BOOT partition matched the saved
[v55 readback](#v55-installation). TWRP verified the 16 GiB file and
wrote only BOOT. The ZIP matched in temporary storage. Installation
returned RC=0. The full readback matched the new image and the unchanged
tail. Local file `outputs/jackpotlte-v56-boot-32MiB-readback.img`
has SHA-256 `7a43b063243ee081f38c750da3460b06947071a3d23848afd3aaf30d8e10ca38`.
The layout checker sampled 1,397 p25 blocks both before installation
and after a clean /data unmount. The linked ARM64 reader matched the
SpringBoard file, enforced EOF and denied mapping in emulation.
Immediately before reboot, BOOT matched again and p25 was still clean.
ADB accepted the reboot and disconnected.

#### v56 device result

The December 28 photos IMG_1683, IMG_1684 and IMG_1685 show one wrapped
console. Read stage 354 at the bottom, then continue at 355 at the top.

* The md0 process opened its console, wrote a heartbeat and passed the
  4 KiB BOOT read. The launchd read and dyld read-only mapping passed.
* Stages 357 and 359 confirmed 43 cache files, 51 ranges, 36 library
  headers and 38 pages. The private layout covered 102 edges, 173 segments
  and 119 windows. At 369–370 the reservation was released and the
  system region query was unchanged from 361 (`ENOMEM`).
* Stage 379 found no registered Sandbox policy. Stage 383 reported a
  4 KiB kernel page and a 16 KiB user page. Stage 455 confirmed the
  SpringBoard bytes, CRC and EOF. Reading the executable leaves it inert.
* After scratch protection, ports and TLS checks, 459 balanced the extra
  task send reference. The 468 request reached 462 with the expected PID.
  Stages 395, 397, 466, 467 and 445 confirmed allocation, guards and cleanup.
  The v55 failure at 446 did not recur. The photos cannot identify which
  individual v55 release caused it.
* Stage 447 confirmed the launchd path. The static diagnostic completed
  its startup checks at 453 and returned to the heartbeat at 270. There
  is still no evidence of Apple launchd, dyld or SpringBoard executing.

### v57 A8 display service

The [A8Display driver](../tools/A8Display.cpp) attaches to the
`samsung,jackpotlte-display` provider on the existing `arm-io/disp0` node.
It checks the panel dimensions and publishes width, height, bytes per row
and pixel format. The framebuffer stays at its original 20 MiB reservation
at `0xec000000`. Only the relocated framebuffer and DECON mappings are usable
for IOKit transfers.

The kernel takes an owned BGRA buffer, maps it read-only and copies a
bounded rectangle at 1080 × 2220 with 4,320 bytes per destination row.
The startup check uses the bottom row below the console as its source
and destination. It writes back the same pixels, requests a DECON update
and compares the framebuffer bytes. This tests an IOKit transfer without
painting a replacement UI. It cannot establish visible refresh or prove
that a compositor has connected. This build exposes no display user client.

#### v57 screen guide

Read the [v56 markers](#v56-screen-guide) as before. Only the driver
result immediately before 270 carries the new v57 label. Please capture
the full screen including the beginning of the wrapped log.

| Stage | Meaning |
| --- | --- |
| 471 | The driver submitted a row and its memory readback matched. |
| 472 | The device tree dimensions did not match the A8 configuration. |
| 473 | Driver lock allocation or property setup failed. |
| 474 | Row allocation, mapping, transfer or comparison failed. |
| 475 | No ready driver at the time of the heartbeat. Check provider matching and startup timing. |
| 476 | IOKit stopped the driver. |

#### v57 build and verification

[Run #93](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52222665072)
built [968cbca](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/968cbca07d4b69f9e47fc0de14ee49c4bb0ff61e).
Use [host tools 2d328d9](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/2d328d93bf9270e95dcdb1348406a2176a48f97e)
with the [v46 packaging sequence](#build-and-verification) and
[v56 inputs](#v56-build-and-verification). The static PID 1 is identical.

```sh
ci=outputs/jackpotlte-ci93
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v57-iphoneos-a8-display
name='v57 A530N iPhoneOS 16 A8 display probe'
python3 tools/check_jackpotlte_display.py "$kernel" "$out.img"
```

| Component | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 18021387120 | 14,832,492 | `9a78a2a05e60574e1f4332762f7d2030e3704625b37ce1e9fcea5855880f1f25` |
| iPhoneOS kernel | 16,388,832 | `b127fd4f83e8158f186344d813f5e80fcc62bcbc5c54ef2add9b7fc87b12d157` |
| Static PID 1 | 16,635 | `1f62d3e3d1c4d51f8f48e98e6d7e69fbd788e788806ebbcf96f2745cd9379d23` |
| Payload | 15,788,144 | `da00a5565dc89fedb7e3f6c997eedac38852bf1dbe0d39b4713cfd86cc382927` |
| BOOT image | 16,713,744 | `7bc0ef1ade61554cba484745d6606609ad24124203d0d2de613fbdac1d0ef29d` |
| TWRP ZIP | 6,213,869 | `44a7a4fbb27b3c9760142d3cff3136d1c216d80943036e205c6d9adcb6f368de` |

The CI digest, internal checksums and package verifier passed. The scanout
helper passed ASan and UBSan. The linked ARM64 harness verified rejection
of invalid source lengths, stride, alignment, rectangles and early mappings,
a padded copy ending at the last visible pixel, a simulated DECON request
and both match and mismatch comparisons. The console harness exercised
all six status messages. The 49 host unit tests, isolated installer cases,
MockFS, root and diagnostic runs passed, including the linked Mach checks.
See the [on-device result](#v57-device-result) for the IOKit startup check.

#### v57 installation

On December 28 the SM-A530N in TWRP matched the saved v56 BOOT partition.
The recovery survey and installer independently hashed the 16 GiB
20H392 file. The ZIP hash matched in RAM. The installer wrote only BOOT,
verified the image and returned RC=0. The complete 32 MiB readback matched
the image and the unchanged tail. Local backup
`outputs/jackpotlte-v57-boot-32MiB-readback.img` has SHA-256
`cad37254a046d7201f38dc0323427682de85a19dc27e6cf246eee368a3230605`.

The linked reader sampled 1,397 blocks before installation and again
after TWRP cleanly unmounted /data. The last BOOT and clean filesystem
checks passed immediately before reboot. ADB accepted the reboot and
disconnected.

#### v57 device result

IMG_1716, IMG_1717 and IMG_1718 show the wrapped log on the SM-A530N.
The cache survey, SpringBoard file read, task_info round trip, cleanup
and path checks all passed again. The v56 diagnostic reported 453.
**Stage 471 confirmed the A8Display startup path on the phone.** Driver
matching reached start, the existing bottom row went through an IOKit
buffer and a read-only mapping, the driver requested a DECON update and
the framebuffer memory comparison passed. Stage 270 followed.

The pixels were intentionally unchanged. This result leaves visible
refresh, user client access and composition untested. Stage 361 still
reported ENOMEM and stage 379 still reported no registered Sandbox
policy. The static PID 1 ran from md0. No Apple process startup was observed.

### v58 panel queries

The [driver](../tools/A8Display.cpp) now derives from an
`IOMobileFramebuffer` service. Its type-zero user client implements
three read-only scalar calls observed in the local 20H392 framework.

| Selector | Inputs | Output |
| --- | --- | --- |
| 7 | None | Stable panel ID 1 |
| 8 | None | Width 1080 and height 2220 in pixels |
| 18 | None | Main display flag 1 |

Other methods return unsupported. The driver exposes no framebuffer
memory, IOSurface port, swap or display control. Both the opening task
and the calling task require `com.apple.internal.display-params-access-privileged`.
This is a conservative A8 driver choice. The original backboardd XML
metadata declares that entitlement. A declaration alone gives no authority.

**This kernel denies those requests.** The built-in `sweet_amfi`
interface returns `KERN_DENIED` for Boolean entitlement queries. The
[panel test](../tools/check_jackpotlte_panel.py) runs the linked
callback and IOKit dispatch in an ARM64 emulator. The three calls all
propagate the refusal to the original framework routines. A separate
positive test supplies a simulated permission decision to check the
reply format. Both tests simulate the connection, task identity, IPC and mutex.
Neither proves a successful client open or a live iOS process.

#### v58 screen guide

Photograph the end of the wrapped log, including the rows above 270.

| Stage | Meaning |
| --- | --- |
| 453 | The project's static PID 1 completed its startup checks. |
| 471 | The [v57 display readback](#v57-screen-guide) succeeded. |
| 477 | A kernel lookup for IOMobileFramebuffer returned the active A8 driver. |
| 478 | The lookup failed or returned the wrong or inactive service. |
| 270 | The static PID 1 resumed its heartbeat. |

The lookup runs only after 471. If it stops there, record the last
visible line. A 477 tests discovery only. The system still needs
[an authenticated root and the shared region](#what-remains-for-system-startup),
platform policy providers, Apple launchd and a compositor.

#### v58 loader trace

The [dyld test](../tools/check_jackpotlte_dyld.py) can now feed the
linked MAC dispatcher's missing-policy result back to the pinned
20H392 loader. All 48 combinations of path, slide, page size, region
result and file behavior reach `__mac_syscall("AMFI", 90)` after
`__mac_syscall("Sandbox", 2)` returns `ENOPOLICY`. The emulator stops
at the AMFI request. The provider for IOKit entitlement queries and the
MAC policy syscall are distinct. The PC trace gives no evidence of a
registered AMFI policy on the phone.

#### v58 build and verification

[Run #94](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52262105865) built
[6c0605a](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/6c0605abb3c4644b9c518625bc4b19fa9549f4e8). Use
[host checks eaef06e](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/eaef06e985a021be5e6e6942190ad552f8aa5489)
and the [v46 packaging sequence](#build-and-verification) with the
[v56 inputs](#v56-build-and-verification). The static PID 1 is unchanged.
Set `reference` to the separate PC copy named `ios16-root-original-launch.img`.
These checks use the local 20H392 files and require Python assertions.

```sh
ci=outputs/jackpotlte-ci94
kernel="$ci/kernel.development.a5xelte"
init="$ci/jackpotlte-diag.mach"
out=outputs/jackpotlte-xnu-v58-iphoneos-panel-query
name='v58 A530N iPhoneOS 16 panel query'
python3 tools/check_jackpotlte_display.py "$kernel" "$out.img"
python3 tools/check_jackpotlte_panel.py "$kernel" "$reference"
python3 tools/check_jackpotlte_dyld.py work/v41 --kernel "$kernel" --missing-sandbox
```

| Component | Bytes | SHA-256 |
| --- | ---: | --- |
| CI artifact 18036153835 | 14,751,058 | `61e5fc8b083a7c94b0914ecd9310f13b03225379b766994c9889e7c1fee17adb` |
| iPhoneOS kernel | 16,395,056 | `e5977121ab5df93c280ca27faaebbf78a43cf1c5b57c5598ebf237d15a9331a8` |
| Static PID 1 | 16,635 | `1f62d3e3d1c4d51f8f48e98e6d7e69fbd788e788806ebbcf96f2745cd9379d23` |
| Payload | 15,794,368 | `b24b64e61ede8dce1d41bd1b0fb6c92b24390f7811d52391a3d0986c2d818d19` |
| BOOT image | 16,719,888 | `ba8a24e780eab2be63b58501356afc0ac4ecc641f885ace4f31b06733cdbf4a8` |
| TWRP ZIP | 6,215,421 | `1d9e2a7bd76f9768817edacd755996091a56b8a8df07d85676aa74234c5809bc` |

GitHub's archive digest, the internal checksums and the package verification
passed. All 50 host unit tests passed. Isolated installer cases, the linked
scanout and console tests, MockFS, root, Mach checks and the diagnostic
also passed. The console test exercises both 477 and 478 with simulated
registry results. The panel test rejects invalid arguments, unsupported
selectors, an offline display and callers without permission.

#### v58 IOSurface test on the PC

[Host test 5d29b00](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/5d29b007742504086555527e786b79c3ff6cec1d)
checks a candidate [packed BGRA layout](../tools/jackpotlte_surface.h).
It is separate from the installed kernel. Build the C fixture on a
little-endian Linux host and run the Python test with the variables above.

```sh
cc -std=c11 -Wall -Wextra -Werror -O1 -g -fno-omit-frame-pointer \
  -fsanitize=address,undefined -fno-sanitize-recover=all -no-pie \
  tools/test_jackpotlte_surface.c -o work/test-surface
work/test-surface > work/iosurface-a8-layout.bin
python3 tools/check_jackpotlte_surface.py "$kernel" "$reference" work/iosurface-a8-layout.bin
```

The C test passed under ASan and UBSan. The original 20H392 client
constructor and 11 public getters accepted the synthetic non-planar
record with a 9,666,560-byte allocation. The host supplied the object,
allocation, mutex, memory copy and task addresses. The linked A8
scanout code rejected a buffer one byte short. It then copied 2,397,600
test pixels from 4,352-byte rows to 4,320-byte rows with the tail intact.
These results are from emulated RAM. Device support still requires an
IOSurface service, owned per-client buffers, validated mappings, a
synchronized submission path and a real compositor.

#### v58 installation

On December 28 the TWRP checks on the SM-A530N confirmed the saved
v57 BOOT partition and the hash of the 16 GiB 20H392 file. The ZIP
hash matched in RAM. The installer rechecked that file, wrote only
BOOT and returned RC=0. The full 32 MiB partition matched the expected
image and unchanged tail. The local readback
`outputs/jackpotlte-v58-boot-32MiB-readback.img` has SHA-256
`4f7704e5ada157412a2b5d78d0bf64432549ff0aa8d862e7757546c413b73a0c`.

The linked reader sampled 1,397 blocks before installation and again
after unmounting /data. The final partition and clean filesystem checks
passed. ADB accepted the reboot and disconnected. See the [device result](#v58-device-result).

#### v58 device result

The December 28 photos show stages 453, 471, 477 and 270 in the
wrapped log. The running iPhoneOS kernel started A8Display, verified
the transferred row and found the active driver through the
IOMobileFramebuffer class. The diagnostic resumed its heartbeat.
The test never opens a display connection or submits a compositor
frame. It cannot establish a visible refresh or client access.

The earlier result at 361 still means the region query returned
`ENOMEM`. All 51 private mappings and the 173-segment survey passed.
The kernel reported Sandbox absent at 379. The SpringBoard check at
455 read and verified the file. The Mach call at 462 ran in the
project's diagnostic PID 1. No Apple service startup is visible.

### v59 full frame and policy inventory

[Build 95](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52311099446)
compiled `430e9e2`. The validated A530N BOOT image was 16,736,272 bytes.
TWRP checked the 16 GiB HFSX copy and wrote only BOOT. The full readback
matched the new image and the unchanged partition tail.

| Local recovery file | SHA-256 |
|---|---|
| `outputs/jackpotlte-xnu-v59-iphoneos-surface-twrp.zip` | `27ad96ba391f51f0f947b5eeba6e086f92153487563905ea6d5a37d95ed5f32f` |
| `outputs/jackpotlte-xnu-v59-iphoneos-surface.img` | `f739fcf16ee1b1e799182d976455d1ffe3641f83c3b5af5e2d965e0a7f1a2682` |
| `outputs/jackpotlte-v59-boot-32MiB-readback.img` | `5bb4d71c5af7c8bdb01011a4bb756f4994ece697b156d118154ec2aa8fe714ff` |

#### v59 device result

The December 29 photos IMG_1736 and IMG_1737 show 471, 477, 479,
480 and 270. The kernel captured the existing console into a 9,666,560-byte
IOKit buffer with a 4,352-byte stride, transferred all 1,080 × 2,220
visible pixels to the 4,320-byte-stride framebuffer and checked the
result. The console stayed intact and the diagnostic resumed its
heartbeat. This establishes full-frame memory transfer. Visible panel
refresh, an IOSurface client and composition remain unverified.

Stage 361 reported `ENOMEM` on the system region query. Private mappings
passed through 370. The kernel reported no Sandbox or AMFI registration
at 379 and 487. The static PID 1 completed the SpringBoard file check
(455), Mach task query (462) and startup tests (453). Reading the file
does not start SpringBoard.

#### v59 Ignition trace on the PC

Run `python tools/check_jackpotlte_dyld.py work/v41 --kernel KERNEL --ignition --adt ADT`
with the local pinned binaries, kernel and v28 ADT. The ARM64 trace
starts the 20H392 loader at offset `0x151b0` with a synthetic stack.
It checks the linked MAC dispatcher and reconstructs the early sysctl
list for XNU's name lookup. Both policy calls return `ENOPOLICY` in the
missing-policy fixtures. The static registry lacks the IMG4 Ignition
and failure blob keys. Dynamic driver registrations may differ.

With the A8 target D22 and an empty OS environment, libignition queries
`fsctl("/", 0x40084a6a, …, 0)`. The linked `fsctl_internal` and
`VNOP_IOCTL` return 25 (`ENOTTY`) for the 64-bit fixture before reaching
the MockFS handler. The loader then calls `statfs64("/")`. MockFS has no
`vfs_getattr` callback, so the fixture returns 45 (`ENOTSUP`). The expected
reason is `statfs failed: 45`. A second fixture models the direct
`err_ioctl` reply of 45 and gets `failed to query root device status: 45`
without the fallback. In both cases, after an unsuccessful failure report,
the loader unblocks SIGABRT and calls `abort_with_payload` at offset
`0x64ee0`, namespace 35 (`OS_REASON_LIBIGNITION`), code 6. All 96
combinations per reply reached that call. The harness stops before
dispatching the abort. These are predictions for the phone.

### v60 loader trial

The opt-in `a8pair=1` mode uses the existing XNU virtual md0 path.
It provides the original 20H392 launchd and dyld as two distinct,
read-only regular files with independent sizes, vnode identities and
16 KiB-aligned extents. The diagnostic mode remains available with
the CI executable and the original command. The private disk and any
BOOT or ZIP containing it must stay local.

| Stage | Meaning |
|---|---|
| 490 or 491 | The virtual disk and both headers were accepted or rejected. |
| 297 and 298 | XNU entered the dynamic loader path and reported the mapping result. |
| 310, 311, 312 and 299 | Read the activation, signature, process transition and exec results individually. The first missing init candidate can return ENOENT. |
| 300 and 301 | PID 1 entered a BSD syscall and requested shared-region status. |
| 492 and 493 | The first two MAC syscall results. The PC trace predicts Sandbox and AMFI in that order. |
| 494 | The loader's root-device status request returned. Record the actual result. |
| 304 | PID 1 requested an abort. Capture the panic reason, namespace and code. |

The two-file boot has no diagnostic heartbeat. The secondary eMMC catalog
is read-only and no-exec. The RAM root has no system library tree, shared
cache, launch services or SpringBoard. This isolates the first loader
failure before an integrated system boot. It leaves filesystem root
authentication, policy return values, code signing and the user binaries
unchanged.

### v61 filesystem statistics

[Build #97](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52483856945)
adds a filesystem statistics callback for the two-file RAM disk. The
original diagnostic mount still returns `ENOTSUP`. The new path reports
364 allocated 4 KiB blocks, 16 KiB preferred transfers, seven nodes and
zero free space. The linked XNU test compared all 2,168 bytes of the
`statfs64` result. Both 512-byte and 4 KiB device sectors passed the
memory-disk size query, 12 mount cases and 359 pages of file data.

The 20H392 dyld trace on the PC printed `ignition sequence complete`
in 32 cases with the new statistics and the expected `ENOTTY` response.
It then tried to open the missing cache directory and requested the main
cache by relative path. The trace uses synthetic process state and syscall
responses. The binaries are original. Builds #96 and #97 were PC trials.

### v62 cache lookup

[Build #98](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52486142811)
adds an eighth node. The RAM disk's `/System` symlink resolves through
namei to `/dev/a8hx/System` after the read-only catalog self-test. PID 1
can open the dyld cache directory for reading and issue a 16 KiB pread
on cache files. Other file reads remain limited to 4 KiB. Catalog writes
and executable mappings are still denied. The loader and launchd live on
md0, separate from the catalog.

| Stage | Observation to record |
|---|---|
| 490 / 491 | RAM disk accepted / rejected. Check 348 for the separate catalog. |
| 297–300 | Entry into dyld loading, its mapping result, exec result and first syscall. |
| 492 / 493 | Actual results of the first two MAC calls. |
| 494 / 495 | Root status query and subsequent statfs64. The expected pair is ENOTTY then OK. |
| 496 | First open after statfs64, expected to be the root directory. |
| 498 then 497 | The catalog open callback ran, then the system call for the cache directory returned. Record both. |
| 499 / 500 | The main cache opened and the full 16 KiB header was read. |
| 501 | First F_ADDFILESIGS_RETURN result after directory lookup. It does not establish that all caches passed. |
| 302 / 304 | A cache mapping was requested / PID 1 requested an abort. Record the exact panic and any reason text. |

The two-file trial replaces the diagnostic PID 1. A missing stage 270 is
expected. Record both ends of the wraparound console. A mapped loader,
a successful read or even a successful first signature request alone
cannot establish that launchd reached its entry point or started services.

#### Reproducing the private loader tests

Keep the local 20H392 executables, md0, HFSX file and resulting packages
outside Git. The pair builder checks the size and SHA-256 of each file,
and aligns both extents to 16 KiB with zero fill. The result is 1,490,944
bytes with SHA-256
`f6d78cae6e58a84802acdbf45a0fcbeb704aadeffac39f7dfe9acd21be26a7e6`.
Use the v28 ADT and the exact command line printed by the builder.

```sh
python tools/jackpotlte_pair.py work/v41 PRIVATE.md0
python tools/mkpayload_jackpotlte.py KERNEL ADT PRIVATE.payload --cmdline "debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT a8catalog=1 a8pair=1" --ramdisk PRIVATE.md0
python tools/a530n_boot.py pack BASE LOADER PRIVATE.img --ramdisk PRIVATE.payload
python tools/check_jackpotlte_pair.py KERNEL PRIVATE.img work/v41
python tools/check_jackpotlte_dyld.py work/v41 --kernel KERNEL --ignition --adt ADT --catalog HFSX
python tools/check_jackpotlte_cache_reads.py KERNEL HFSX
```

`BASE` and `LOADER` are the v34 devfs BOOT and shim. Use the local
`ios16-root-ro-test.img` as `HFSX`. The ARM64 tests use simulated kernel
services. The dyld trace stops at the signature request and compares
its descriptor against the real main cache header. The syscall observer
test supplies artificial return values separately. These tests do not
validate signatures or establish that dyld ran on the phone.

### v63 cache reads

[Build #99](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52533019644)
uses kernel source `a7d3563688082cfb83fd66ed16f03c4a9120180c`. Use
the [v62 loader procedure](#reproducing-the-private-loader-tests)
and the [v62 stage table](#v62-cache-lookup) with two additions.

* 502 appears once on the first completed kernel cache read larger than
  16 KiB. It can precede 501 because the read runs inside the request.
* 303 reports the result of the shared-region mapping call on md0 as
  well as the older file-backed root. Record the exact text with 302.

The 43 original cache files contain 5,783,552 bytes of trailing data
requested by XNU during file validation. When exercised on the PC, the
linked v62 vnode accepted 20 such requests and rejected 23 with EINVAL.
v63 permits a larger read only for a kernel buffer on a cache vnode,
with a 16 KiB aligned range ending at EOF and a maximum of 655,360 bytes.
The 16 KiB limit for reads from user space and 4 KiB limit for unrelated
files still apply. XNU decides whether to accept the bytes it receives.

The md0 test checks the Mach-O file types, iOS target, dynamic linker
path, segment boundaries and last byte of each file against its padded
extent. The separate PC image with original launch configuration matched
537 files and 532 job definitions in the OS archive. SpringBoard,
backboardd and runningboardd together reference 1,009 cache images.
The phone still uses the existing secondary catalog with read-only,
noexec access. Those jobs are outside the current md0 namespace.

#### v63 PC results

The linked v63 `VNOP_READ` returned all 43 complete tails, totalling
5,783,552 bytes, and raised 502 once. The separate reference read
compared those bytes with the HFSX extents. Slide tests covered 246
pages, including 227 chain pages. The original dyld reached its first
`F_ADDFILESIGS_RETURN` at offset `0xfa9c` in 32 emulated cases with
the cache present. Emulation stops at that request.

The linked `shared_region_check_np` and `vm_shared_region_start_address`
ran with synthetic task, lock and user-copy callbacks. A missing region
returned EINVAL. A region with `sr_first_mapping == -1` returned ENOMEM.
Two mapped cases returned the base plus the first offset. A copyout
fault returned EFAULT. The v59 stage 361 result is consistent with an
empty region and by itself does not establish memory pressure.

The md0 reader checked all 359 file pages under both sector sizes.
The PC also passed 58 unit tests, 17 isolated installer cases, the
display transfer test and the syscall observation tests. The results
describe the linked kernel in emulation. Device evidence is separate.

| Local input or result | SHA-256 |
|---|---|
| Build #99 artifact 18150631498 | `5cba43fc236aff370734e858cf48c3aa7806061c117346a1b68d5ef173e8d121` |
| iPhoneOS kernel | `d37d4e0b9cefa0e8fab193fe72664a15d6c15c8f047019c0451de27c9e244f2b` |
| Private BOOT, 18,210,832 bytes | `ee97bd81e665bcd2c7960604e87ab308ba6caf3029987fb2c7eaf6dddf064967` |
| Private v63 TWRP ZIP | `38e699f43997de5b90f6af42dfe8b99754354edf7cf62c000e726100898cda3d` |

#### v63 service files

Run `python tools/check_jackpotlte_launch_reads.py KERNEL REFERENCE OS_TAR --display --programs`
against the original-launch PC image and `staging/os-root.tar`. The
check follows the linked HFSX catalog reader. Among 524 distinct paths
in the original jobs, 520 program files matched, four were absent in
both the source and image and one program (fusiond) references a required
library outside the cache. None of those five is one of the three
display programs.

The original 20H392 SpringBoard bundle identifies the executable and
principal class as SpringBoard on iPhoneOS. Both SpringBoard and
backboardd specify the mobile account, UID and GID 501, with home
`/var/mobile`. The PC checker verifies 54 distinct Mach service
declarations, including `PurpleSystemAppPort` in SpringBoard,
`com.apple.CARenderServer` and `com.apple.iohideventsystem` in
backboardd, and `com.apple.runningboard` in runningboardd. A job
declaration is separate from a live port. The phone's current md0
lacks the bundle metadata, account database, launch database and
helper executables. The secondary catalog exposes only the SpringBoard
executable for reading.

#### v63 installation

On December 29 the SM-A530N was in TWRP with the verified v59
partition. The v63 layout test sampled 1,397 p25 blocks before
installation and again with the actual clean, unmounted filesystem.
The installer verified the existing 16 GiB file and wrote only BOOT
on p12. TWRP reported success. A separate readback of all 33,554,432
bytes matched the new image followed by the unchanged v59 tail. The
saved `outputs/jackpotlte-v63-boot-32MiB-readback.img` has SHA-256
`45b52b377c44df098b581039d71d736bbf0633f8af0a9844c216306022f804c6`.
Keep this file and `outputs/jackpotlte-xnu-v63-iphoneos-dyld-twrp.zip`
private. The [v59 backup and installer](#v59-full-frame-and-policy-inventory)
remain available locally.

After rechecking the entire partition and filesystem state, ADB
accepted the reboot and disconnected.

#### v63 device result

The December 30 photographs show 348 and 265, then two init attempts.
The first returned ENOENT. On the second attempt, 297 and 298 report
dyld mapping, 310–312 report success, 299 reports successful exec and
243 returns to the AST. The console then reports an initproc panic with
reason namespace 2 and subcode 0xb. The saved v63 BOOT matched the
entire partition again after returning to recovery.

In XNU 8796.141.3, `bsd/sys/reason.h` defines namespace 2 as
`OS_REASON_SIGNAL` and `bsd/sys/signal.h` defines 11 as `SIGSEGV`.
On arm64 the generic `bsd/uxkern/ux_exception.c` path sends SIGSEGV
for an invalid address. It can also translate a stack protection fault
into SIGSEGV. No photo identifies the instruction or fault address.
Stage 300 requires a BSD syscall from PID 1 with the name launchd.
Its absence cannot establish whether dyld executed an instruction.

### v64 PID 1 fault trace

[Build #100](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52649417770)
uses the same two executables, command line and secondary catalog as
v63. Only a successful dynamic loader mapping for PID 1 on the
`rd=md0 a8pair=1` path arms the trace. The ARM64 abort handler records
one unresolved EL0 access before exception delivery. Successful VM
faults return normally. A signal delivered by another path might
produce only the first two markers. Photograph both ends of the
console because it wraps.

| Stage | Hexadecimal value |
|---|---|
| 503 | Runtime entry point of dyld |
| 504 | Main executable Mach header |
| 505 | Saved user program counter |
| 506 | Fault address, subject to the validity bit in ESR |
| 507 | Exception syndrome register |
| 508 | First Mach exception code |
| 509 | Saved user stack pointer |
| 510 | Saved user link register |

On the PC, supply the eight values in screen order to
`python tools/decode_jackpotlte_fault.py work/v41 ENTRY HEADER PC FAR ESR CODE SP LR`.
The decoder checks the two local files and their load addresses. It
reads the instruction from the original file using Capstone. It cannot
inspect live memory. Keep these device-specific values off the public PR.

The early trace can be reproduced with
`python tools/check_jackpotlte_dyld.py work/v41 --faults`. On the PC
the original 20H392 loader reached `mprotect` at offset `0x6798`.
Removing access to one simulated page per run produced the same offsets
at both load addresses.

| Simulated loss of access | dyld PC offset |
|---|---|
| First instruction | `0x151b0` |
| Initial stack write | `0x13c00` |
| Commpage kdebug flag at `0xfffffc100` | `0x22b8` |
| Link-edit data | `0x2fcc` |
| First write to the constant data segment before protection | `0x53418` |

The linked kernel test calls the actual LC_MAIN and LC_UNIXTHREAD
handlers with a synthetic thread and allocator, then checks the saved
PC and adjusted SP against dyld on two synthetic stacks. It does not
run VM faults, copyout of the entire exec stack or the hardware EL0
transition. These offsets are examples for interpreting the next boot.

#### v64 PC results

The GitHub artifact digest and file checksums matched. In the linked
ARM64 handler, a synthetic success, a retry and a fault from another
PID left the trace armed. The subsequent failed PID 1 translation
printed the six fault values once. Both unresolved faults still
reached exception triage with the original codes. The linked screen
renderer accepted all eight markers. The local checks also passed
66 unit tests, 17 isolated TWRP installer cases, both sector sizes
for all 359 loader pages, 43 cache tails and 2,397,600 simulated pixels.

| Build #100 input or result | SHA-256 |
|---|---|
| Artifact 18200591864 | `7690c229d31eb164fe190d4840433dfefcf8f50e0c6b8b23a2d425ca22610d75` |
| iPhoneOS kernel | `6e00a4a5d41b367efa5f1fa692c644b599c1874c2d8c3fbbd2771b41b5372b7a` |
| Private BOOT, 18,210,832 bytes | `a79dc0397d9d09191cba2225a4fd0439a254380ee4024432ab4706f27f153287` |
| Private v64 TWRP ZIP | `7f0e0a71a41deba69ea082e86fb5cf8889e39e773f3a54131eb276eef96b4ccb` |

#### PC startup disk experiment

The layout in `tools/check_jackpotlte_startup_files.py` is **PC only**.
Neither v63 nor v64 accepts it. Run the following with the private
v63 files and the separate, original launch configuration on the PC.
Use a new output path and keep the disk private.

```sh
python tools/check_jackpotlte_startup_files.py KERNEL99 BOOT63 OS_ROOT_TAR ORIGINAL_LAUNCH_IMG PRIVATE.fixture
clang -std=c11 -O2 -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all tools/test_jackpotlte_startup.c -o /tmp/a8-files-test
/tmp/a8-files-test PRIVATE.fixture
```

The v63 linked HFSX reader matched all 651 selected source entries,
including the three display programs, SpringBoard bundle, job files,
original launch database and mobile account records. An additional
symlink routes only `/System/Library/Caches` to
`/dev/a8hx/System/Library/Caches`. It leaves the local bundle visible.
The 15,810,560-byte fixture has SHA-256
`88b825b5d203e5461674d0be541fb2536cd1c9938c1572c28a0832c4d608c0be`.
Relative to v63 that leaves 1,023,984 bytes in BOOT before adding
any new kernel code. All 3,860 pages matched the linked memory disk
reader with 512-byte and 4 KiB sectors. The standalone C reader
checked 2,137 logical pages across 579 regular files, rejected 1,956
invalid table mutations and preserved the boundary of each extent.

The standalone table reader assumes an immutable, independently
verified image. It has no live vnode integration, writable state or
service manager. The secondary mount remains read-only and noexec.
The existing two-file installer and packager still reject this fixture.

#### v64 installation

On December 30 TWRP on the SM-A530N reported the expected bootloader
and p12 BOOT geometry. The original v63 partition matched the local
backup. A separate SHA-256 check verified the 16 GiB file on p25.
The v64 test sampled 1,397 p25 blocks before installation. The staged
ZIP matched its local digest. TWRP verified the image on p25 again,
wrote only BOOT and reported a successful readback. The independent
comparison of all 33,554,432 bytes confirmed that the tail was unchanged.
The private file `outputs/jackpotlte-v64-boot-32MiB-readback.img` has
SHA-256 `0f8f13e20c9ab30114c5c0e4a3f174026395cfcf2a91350756e910fde810c71f`.
The private ZIP is `outputs/jackpotlte-xnu-v64-iphoneos-dyld-twrp.zip`.
The [v59 diagnostic](#v59-full-frame-and-policy-inventory) and v63
installer remain available locally.

TWRP unmounted p25 cleanly. The linked test sampled 1,397 blocks
again and the full partition comparison passed before reboot.

#### v64 device result

The A8 reached stages 503, 504, 299 (success), 243 and 505 through
510. PID 1 died from signal 11. Relative to the matched local dyld,
the PC was at `+0x67cf0` in `_mig_get_reply_port`, with a return
address of `+0x7f58` in `_vm_allocate`. The load at the PC reads
a word at x19 plus 16. The preceding register read takes x19 from
TPIDRRO_EL0. A fault address of 16 and syndrome `0x92000005` imply
a zero base and a level 1 translation fault on read. This confirms
execution inside Apple's dynamic linker on the A8. It does not
establish that launchd reached its main function.

There is more than one path to this crash. On the PC,
`python tools/check_jackpotlte_dyld.py work/v41 --faults` now also
simulates two separate fixup errors in temporary Unicorn memory and
a failed Mach allocation for a null task name. Each reaches the same
PC, LR and fault address at two test slides. Neither error has been
confirmed on the phone. The original local images are unchanged.

### v65 dyld fixup pages

[Build #101](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52664940673)
uses the same two original 20H392 files and read-only secondary
catalog. After exec's regular prefault step, the kernel asks VM for
each 4 KiB page in the five 16 KiB regions at dyld offsets
`0x80000` through `0x93fff`. The four data regions use read/write
and the first link-edit region uses read access. The CRCs only
compare data before the first user instruction. They cannot rule
out subsequent changes to memory or a fault elsewhere.

| Stage | Meaning |
|---|---|
| 511 | Start checking dyld data for the matched two-file boot |
| 512–516 | Actual CRC32 of a region that differed, lowest offset first |
| 517 | All five reads matched the original file |
| 518 | Bits 8–12 mark failed reads or VM requests. Bits 0–4 mark CRC differences |
| 519–526 | Low 32 bits of x16 at up to eight PID 1 traps in order |
| 527–529 | Mach task name, requested size and TLS register on trap -10 (`fffffff6`) |
| 530–538 | Return offsets inside dyld from up to nine user frames at the allocation trap |

The frame walk uses copyin and stops on unreadable, unaligned,
out-of-window or non-increasing frame pointers. It leaves the
original call and trap result to XNU. Use the [v64 decoder](#v64-pid-1-fault-trace)
with `--callers` followed by the hex values from 530 onward for one
allocation. It subtracts four to show each ARM64 call site and
reports the nearest defined symbol. A return pair of `62cf8 6d2f4`
occurred during the simulated chain format failure. The simulated
bind ordinal error gave `62cf8 5bdc4`. Other causes may share either
pair. In a normal simulated startup, mprotect came first and the
allocation followed TLS setup.


#### v65 PC results

The build artifact and checksums matched the source run. The linked
ARM64 checks in `tools/check_jackpotlte_fixups.py` verified the twenty
native page requests, the five checksums, error reporting for failed
VM and copy operations and a one-byte difference. They also checked
the PID gate, eight-call limit, frame bounds and saved thread state.
These checks supply synthetic VM and copyin responses. The renderer
accepted the stages through 538. The other checks passed 68 Python
tests, 17 isolated TWRP installer cases, 359 file pages at both
sector sizes, 43 cache tails and 2,397,600 simulated pixels.

| Build #101 input or result | SHA-256 |
|---|---|
| Artifact 18204299855 | `92d248e8e0cfa18ea289d40b83fbffbb4f095a9ac4303060dbd060f000f8fe0f` |
| iPhoneOS kernel | `1dbab9638df377bbc03e977354fc2c91a58c8583db0a4f928e735986c9b9e1d6` |
| Private BOOT, 18,210,832 bytes | `bd0f3fb4210d1f6c404dd8095d7ed30d830785f283f4d58ca63fe9b7fdd6d036` |
| Private v65 TWRP ZIP | `cb4ae3d5c2606ba622833a92a58eda1ce98c214325d857297cfda19f146c300c` |

#### Startup directories on the PC

For the [larger PC fixture](#pc-startup-disk-experiment), the C
reader now supports case-sensitive directory enumeration with stable
file numbers and byte offsets. It rejects offsets inside a record.
The sanitizer test covered 70 directories, all 652 children, 489
launch daemon entries and 77 immediate SpringBoard bundle entries.
Use the C test above with an optional second output filename for a
new private record stream. Then run
`python tools/check_jackpotlte_dirents.py KERNEL101 PRIVATE.fixture RECORDS.fixture`.
The linked `vnode_readdir64` converted all 792 entries including dot
entries, in 133 batches. EOF, copy failure and malformed record tests
passed. Vnode dispatch, allocation and uio are simulated. The larger
fixture still needs integration with the mounted root. It is absent
from the v65 phone image.


#### v65 installation

On December 30 TWRP verified the 16 GiB iOS image on the SM-A530N
and wrote only BOOT. An independent read of the entire partition
matched the new image and the unchanged tail. The 32 MiB readback
has SHA-256 `613f319f1bdbf67b2d77b99140dae839cec95b7d550377a3d64a0f3eebab612c`.
The linked storage check sampled 1,397 blocks before installation
and again after unmount. Keep the v65 artifacts for comparison.
This image reproduces the early loader crash.

#### v65 device result

The phone reported 511, all five mismatch stages and 518 with
`0x001f`. All five regions were readable and every CRC differed.
The first trap was -10 with a task name of `0x30303030`, a size of
`0x6d69662f5a5c0000` and zero TLS. The nine return offsets were
`62cf8 5bdc4 5bd90 526d4 4788 d034 302c 2fa4 13d0c`. The
fourth return leads back to the load-command parser. The fault
matched v64 at dyld +0x67cf0 with LR +0x7f58, FAR 0x10 and
ESR 0x92000005.

| Stage | A8 CRC32 | Simulated overlap |
|---|---|---|
| 512 | bb076163 | bb076163 |
| 513 | 59aee92b | 5aaa939f |
| 514 | 885bd56e | 885bd56e |
| 515 | f947b50c | f947b50c |
| 516 | ca5de65e | 2cbb84d4 |

The two odd allocation arguments match bytes in Samsung's camera
device tree. In v65, the file for dyld began at initrd +0xf972e0.
A live device tree at initrd +16 MiB would overwrite it from
dyld +0x68d20, including a switch table and data. A model using
the revision 7 DTB, 16 extra bytes before it and 0x6ac extra
bytes at the chosen node reproduced three CRCs, both allocation
arguments, zero TLS, all nine caller offsets and the same read
fault at two load addresses. Runtime properties are unknown.
This is strong evidence for the overlap. It does not identify
every byte of the live tree.

### v66 Samsung FDT gap

The v66 package uses the same kernel from build #101, loader, iOS
executables, target addresses, arguments and Apple device tree as v65.
The two-file md0 source moves from initrd +0xf0f2e0 to +17 MiB.
The packer and installer generator reject new two-file images if
a kernel source extends into the 16–17 MiB window or if md0 and
the Apple tree are misplaced. Existing diagnostic ZIPs still work
independently. The boot console retains the **v65** labels.

Run the regression test locally with the private images and files.

```sh
python tools/check_jackpotlte_handoff.py BOOT65.img BOOT66.img work/v41
```

All eleven segments, their destinations and the Apple device tree
matched after inserting any of the five DTBs, the expanded tree
model or a full 1 MiB fill. The intact loader reached mprotect at
both test slides. The other checks passed 70 Python tests, 17
installer cases, the linked fixup checks, 359 file pages at both
sector sizes, 43 cache tails and the display tests.

| v66 private artifact | SHA-256 |
|---|---|
| BOOT, 20,246,544 bytes | `505ef20ad922696abea464e3e494438f54906232ea9abab99528175e7f32422a` |
| TWRP ZIP | `3295ff2bf4a8baa5c2dca3a8f160eec4529f5e1dd744978e1d42617d64f01600` |
| Full BOOT readback | `9943128f4fc581a50f96508955c98e00c478faf8e976f77570771057497d7524` |

#### v66 installation

The SM-A530N's previous BOOT matched the v65 readback. The staged
ZIP matched the host digest. TWRP verified the 16 GiB iOS image,
wrote only BOOT and verified the result. A separate 32 MiB read
matched the new image plus the untouched tail. The private readback
is `outputs/jackpotlte-v66-boot-32MiB-readback.img`. The installer
is `outputs/jackpotlte-xnu-v66-iphoneos-dyld-twrp.zip`.

The linked storage test sampled 1,397 p25 blocks before installation
and again against the actual clean unmount. A final BOOT comparison
passed. ADB accepted the reboot and disconnected.

#### v66 device result

The December 30 photos show one wrapped trace. The five dyld pages
matched at **517**. The first BSD call was mprotect at 300. PID 1
queried the shared region at 301. Its allocation request was 0x44000
bytes and the thread-local storage base was nonzero. The bad arguments
from v65 disappeared after moving the RAM disk source.

Both MAC calls returned ENOPOLICY. The console opened and accepted
a write. The root ioctl returned ENOTTY, statfs64 succeeded and dyld
opened the cache directory and main file. Stage 500 confirmed the
16 KiB header read. **501** reported a generic signature call error.
This label combines several possible errors. It does not identify
the errno or establish that the signature bytes were damaged.

The subsequent abort at 304 carried namespace 6, subcode 1. Dyld could
not resolve `/usr/lib/libSystem.B.dylib` for `/sbin/launchd` without
a usable cache. The earlier ENOENT occurred on the first exec attempt.
The following exec succeeded. Neither the start of launchd's own main
function nor service startup has been established.

#### Compact startup disk on the PC

With the gap, the old startup fixture would exceed BOOT by
1,011,728 bytes. Add `--compact` to the [startup disk test](#pc-startup-disk-experiment)
to use A8FILES2. The six executable files retain 16 KiB alignment.
The other files and links have separate zero-padded 4 KiB extents.
The C reader checks alignment and caps paging reads at each extent.

The compact disk preserved all 652 entries from the previous PC
fixture. It used 8,884,224 bytes, leaving an estimated 5,914,608
bytes in BOOT at v66 kernel size. Its SHA-256 is
`2d6ce2c42002dac1ad65abcffa3c70e4c6333b2d17074b5408ce4c3e4c2e02e5`.
The build #101 memory device read all 2,169 pages at both sector
sizes. Both formats passed the C sanitizer tests and the linked
directory conversion checks. The v66 phone kernel still accepts
only the two-file layout.

### v67 VM page size

[Build #102](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52706323390)
uses [60bf9fb](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/commit/60bf9fb11404f317928e9194304a936f6ecd1efc).
The main cache indexes 2,710 images including libSystem. All 43 runtime
cache members use a CodeDirectory page shift of 14. The original validator
in `bsd/kern/ubc_subr.c` accepts shift 12 or the configured kernel shift.
The A8 memory window is 512 MiB, so the earlier configuration selected
12. With `a8pair=1`, arm_init now uses XNU's 16 KiB VM page mode over
4 KiB hardware translations. The physical memory window, translation
granule, storage blocks and original system files stay unchanged.

The linked ARM64 test exercised the page selection branch under six
configurations. It fed each original primary CodeDirectory to the
compiled format validator in builds #101 and #102. Every member returned
85 (EBADEXEC) at 4 KiB and 0 at 16 KiB. This isolates one format issue.
It does not verify the complete fcntl operation, trust chain, cache
mapping or service startup. The [volume requirements](#what-remains-for-system-startup)
still apply. The source checks preserve the upstream UBC, VM and policy code.

```sh
python tools/check_jackpotlte_vm_pages.py KERNEL IMAGE
python tools/check_jackpotlte_fixups.py KERNEL work/v41
python tools/check_jackpotlte_pair.py KERNEL BOOT67.img work/v41
```

The two-file root still supplies only the original launchd and dyld.
The secondary read-only a8hx mount serves the cache. The VM page change
also updates the three UBC samples and dyld prefault spacing. The first,
middle and final launchd VM samples start at 0, 262144 and 540672.
The compiled pair tests checked 359 block mappings at both sector sizes,
16 KiB page-ins, clipped reads and error propagation.

| Stage | What the screen measures |
|---|---|
| 539 | Early VM selection. It can scroll off the display. |
| 544 | VM bytes at exec. Expect hexadecimal 4000. |
| 517 or 518 | Five fixup pages matched, or a read or checksum failed. |
| 501 | First cache signature request result. |
| 540 and 541 | First failed request number and exact errno, both in hexadecimal. |
| 542 | 43 observed requests returned zero. |
| 543 and 303 | Mapping errno on error and the shared-region syscall result. |

The PC-only startup reader now builds zero-filled VM pages from compact
file extents. For 567 files the allocated 4 KiB blocks end before the
last 16 KiB page boundary. Both disk formats passed 10,778 read and
partial failure cases each with address and undefined behavior sanitizers.
The linked directory conversion test matched 792 records. No startup
fixture was installed.

#### v67 installation

The private ZIP is `outputs/jackpotlte-xnu-v67-iphoneos-dyld-twrp.zip`.
The SM-A530N matched the v66 readback before installation. TWRP verified
the 16 GiB image, wrote only BOOT and verified its prefix. An independent
full read matched the new image followed by the unchanged tail and was saved
as `outputs/jackpotlte-v67-boot-32MiB-readback.img`. The linked filesystem
tests sampled 1,397 p25 blocks before installation and after the clean
unmount. A final BOOT comparison passed. Recovery accepted the reboot
and disconnected. See the [device result](#v67-device-result) below.

| Object | SHA-256 |
|---|---|
| GitHub archive | `06caf1984c53aa25921bce5ccef0bddcb932eaacbdd8ad413b06e5b8bef60232` |
| Kernel | `e75db9164f9ed20707f1e5306fb192a60daca27a62ced132008d4d28089dda03` |
| BOOT, 20,246,544 bytes | `8739cd8b0d91935b49c9e01e26998c7fd421075bc3455306d4a0ffba4d799acf` |
| TWRP ZIP | `ebc5cd89eb04445be50100b7e59bb9e810e5acf99b6f0f349590443abbce7e55` |
| Full BOOT readback | `d1a6b20c57274b688fe964fe6599fdbeac85ce53118bc8474d14a5279ca854fa` |

#### v67 device result

IMG_1794 and IMG_1795 show **544** reporting a 0x4000-byte VM page,
clean dyld fixup pages at 517 and a successful first cache signature
call at 501. The next visible result is 304. PID 1 again exits in
dyld namespace 6, subcode 1, with no usable cache for libSystem.
The photos do not show a failed signature request, all 43 calls or a
mapping result.

On the PC, replaying the first successful return with the original
20H392 code limit reaches syscall 197 at dyld +0xfa58. It asks for a
private read-execute view of the first 16 KiB of the main cache.
The v67 diagnostic mount accepts only read views. This is a plausible
stopping point. There is no v67 device trace of the mmap return value.

### v68 indexed startup disk

[Build #104](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52804186309)
uses `7323562`. The new private md0 keeps the two original binaries at
their existing offsets. It includes the compact startup data, the launch
database and the selected SpringBoard bundle. The kernel checks the
14,270,464-byte disk against a compiled SHA-256 before publishing it.
A private copy of the index replaces the Caches link with a directory
and adds com.apple.dyld and the 43 runtime cache members. There are
696 entries plus the root. The separate diagnostic mount retains its
read-only, no-exec policy.

The existing read-only HFSX file on p25 supplies the cache bytes. The
sector driver reads each 16 KiB page. The filesystem checks it against
one of 167,130 digests in md0 before copyout or UPL commit. The extra
353 pages cover the signature tails. Cache files support read mappings
and require an attached UBC signature blob for read-execute mappings.
XNU's shared region, code validation and VM checks still apply. A
matching page hash alone does not establish platform trust.

The PC trace with modeled successful calls checks 43 paths, header
reads, per-file subcache tables and mappings. It stops at syscall 536
and compares the 51 requested file ranges with the original headers.
A 52nd mapping is the dynamic configuration page. The test never runs
code from the cache.

| Stage | Meaning |
|---|---|
| 545 | Indexed disk mounted |
| 501 | First cache signature request result |
| 546, 547 | First mmap after the signature request and first failure, with call number and errno |
| 548, 549 | Storage read failed or cache page digest differed |
| 550, 551 | First failing openat or pread after the signature request, with syscall number and errno |
| 540, 541 | First failed cache signature request number and errno |
| 542 | All 43 signature calls returned zero |
| 302, 543, 303 | Shared region mapping entered, errno on failure and return status |
| 552, 553, 554 | First bsdthread_register, kqueue and posix_spawn results, respectively |
| 304 | PID 1 requested an abort. Capture the entire reason. |

The numbers identify events and may appear out of order. The console
limits the label to 26 characters and prints the full 16 hex digits
of the result. A zero at 554 would mean that a spawn request succeeded.
It would not identify the service or show that the child stayed alive.

The startup filesystem is a subset. It lacks a writable data volume
and many services. Loading the cache, entering launchd, starting
SpringBoard and displaying a lock screen are separate hardware milestones.

#### Reproducing the local checks

Use the matching kernel, private disk, BOOT and local catalog image.
To rebuild the disk, supply an unused output filename to
`build_jackpotlte_startup.py`. The remaining checks read those inputs.

```sh
python tools/build_jackpotlte_startup.py "$kernel" "$root" "$compact" "$disk"
python tools/check_jackpotlte_startup_mount.py "$kernel" "$boot" "$disk" "$root"
python tools/check_jackpotlte_dyld.py work/v41 --kernel "$kernel" --ignition --adt "$adt" --catalog "$root" --faults
```

The mount test stubs vnode and UPL services, including the presence
or absence of a signature blob. It runs the linked filesystem code,
covers all six executable block maps and 72 directories, checks the
three startup symlinks and reads all 43 signature tails. The 38 header
reads and 119 segment page-ins for 36 launchd dependencies matched
the standalone HFSX reader. The test also overwrites a private copy
of the entire reserved FDT window and compares all shim inputs.

A separate recovery check, `check_jackpotlte_layout.py`, reads a sample
of the actual device's p25 sectors. It checks the first and last page
of every runtime cache member via the linked ext4 and HFSX readers.
The mounted variant models a clean journal in memory. The `--unmounted`
variant requires a clean filesystem before and after the check.

#### v68 installation

The SM-A530N matched the v67 readback. The private installer
`outputs/jackpotlte-xnu-v68-iphoneos-dyld-twrp.zip` passed 17 host
scenarios. The copies in recovery RAM matched their local hashes.
TWRP's installer could not print progress to the ADB output descriptor.
It returned success after checking the 16 GiB source, writing BOOT and
checking the written prefix. An independent 32 MiB read matched the
new image followed by the unchanged partition tail. The local backup
is `outputs/jackpotlte-v68-boot-32MiB-readback.img`.

The storage test sampled 1,565 p25 blocks before the write and again
after TWRP unmounted /data. All 86 cache page comparisons passed in
both runs. A final BOOT comparison passed. Recovery accepted the reboot
and disconnected. See the [v68 device result](#v68-device-result).

| Object | SHA-256 |
|---|---|
| GitHub archive | `dd3cab60a4047bb2be49c5bc27417ca9bf50ed75367d2b839294387ccf807a1e` |
| Kernel | `e80a150a76d60b9af6bb4f607d6960b8e868a2a1784dfbf2786c3edc2dfc1a30` |
| Indexed md0 | `8ca7282083733c74287cfa5546b836acf3fbc70de7c2f0eeff1bfcb62c0fea61` |
| BOOT, 33,026,064 bytes | `850bd84952c1b697486fb35f4b6fa304b2fbf56df33a1f920a9aee420ec28c8b` |
| TWRP ZIP | `91159940ae0e71a612ca469b687e23ad3e556fdf962b2a422850d7fed9ddfb5a` |
| Full BOOT readback | `db7d10dfe13c90d614bf8d29c04ec918a6b6282c65e3032db14b031c781dd92d` |

#### v68 device result

The A8 passed stage 517 and reported 16 KiB VM pages. Stages 501 and
546–547 showed that the first signature request and first cache mmap
returned zero. Stage 542 recorded 43 successful signature calls. The
shared region mapping returned zero at 303. PID 1 then aborted at 304
with dyld namespace 6, code 9 and the message
`dyld shared region dynamic config data was not set`.
There was no visible thread registration, event queue or process spawn.

### v69 cache identity

[Build #105](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/52888685158)
uses commit `1c89e2ea8c5aa065cbbcbf80eb82bb6a22727221`. The indexed
mount now calls `vfs_getnewfsid` before publishing the root. In XNU,
`vnode_getattr` takes the device ID from the mount. The previous volume
never acquired one. The linked v68 test returned device zero and inode
656 for the main cache. Apple's [cache loader](https://github.com/apple-oss-distributions/dyld/blob/dyld-1066.10/dyld/SharedCacheRuntime.cpp#L742-L747)
uses these values to populate its dynamic page. The [process configuration
check](https://github.com/apple-oss-distributions/dyld/blob/dyld-1066.10/dyld/DyldProcessConfig.cpp#L1023-L1030)
rejects missing identifiers.

The read-only volume reports path lookup by ID and implements `VFS_VGET`
using the same numbering as directory enumeration. The two-file control
retains its original behavior. The cache pages, local files, boot arguments
and validation policies are unchanged.

| Stage | What to look for |
|---|---|
| 555 | Main cache device ID. It must be nonzero. The actual value depends on mount order. |
| 556 | Main cache inode, expected `0x290` (656) |
| 557 | First shared region check after the signature request, expected errno zero |
| 558 | First path lookup by ID, expected errno zero |
| 552–554 | First thread registration, event queue creation and spawn results |
| 304 or 505–510 | Capture the complete abort or fault, including the text below the panic |

The host test runs the linked filesystem ID allocator, including a
collision across a counter wrap, stat conversion, reverse lookup of all
697 nodes and `fsgetpath_internal`. It checks a wrong volume, a missing
inode and a short buffer before testing the exact main cache path.
It supplies simulated vnode creation, locks, mount list membership and
name storage. The empty mount list fixture yields device `0x83000001`.

The original 20H392 loader reproduced the v68 abort at two load addresses
with device zero. With the nonzero fixture it requested the cache path,
queried root statistics and reached the `kern.dyld_flags` name lookup.
This test models successful shared region mapping at slide zero and maps
the original guest configuration and two metadata pages read-only. It
does not execute shared cache code or prove launchd reached main.

#### Display and service coverage

The three jobs for SpringBoard, backboardd and runningboardd reference
47 distinct direct imports. The dependency walk resolved 1,009 images
and checked 3,521 page hashes for headers and segment boundaries. The
linked pager also read 44 windows spanning 22 cache files.

Only three of the 54 distinct RunAtLoad program paths are in the indexed
root. The host-only `check_jackpotlte_runatload.py` compares two local
images using the linked HFSX reader. The optional private fixture contains
32 directories, bounds and metadata for 49 additional programs and
5,390 page hashes. Its 196,608 bytes describe 87,907,200 bytes of programs
in place. It pads only the last partial page of each file with zeros
when hashing. Two paths are absent on both sides, `/usr/sbin/sntpd`
and `/Developer/usr/local/libexec/NFQRCoded`. RunAtLoad alone does not
establish which jobs will run. The extra index is outside v69 BOOT.
Writable state, service startup and the lock screen remain unverified.

```sh
python tools/check_jackpotlte_startup_mount.py "$kernel" "$boot" "$md0" "$root"
python tools/check_jackpotlte_dyld.py work/v41 --kernel "$kernel" --ignition --adt "$adt" --catalog "$root" --faults
python tools/check_jackpotlte_runatload.py "$kernel" "$md0" "$root" "$original_launch_image"
```

#### v69 installation

The SM-A530N matched the saved v68 BOOT partition before installation.
All 17 host installer cases passed. Both copies in TWRP RAM matched
their local hashes. The installer verified the 16 GiB HFSX image and
wrote only BOOT. A separate read of all 33,554,432 bytes matched the
new image plus 528,368 bytes from the previous partition tail.
The local backup is `outputs/jackpotlte-v69-boot-32MiB-readback.img`.
The indexed md0 is identical to v68.

| Object | SHA-256 |
|---|---|
| GitHub archive | `a8f4d7836afcc3f93357c9034e88fdbbfb91f4a893c95a6ae7e5a9296562f4f9` |
| Kernel | `aec32c6a4af4d232fce297644800744da2d7c23d9ed5bef0b90ebc0688cb20dc` |
| BOOT, 33,026,064 bytes | `750d8dc5e3d89268a3b870d5df56a84944f72e6fe2c29d6876b18aa372504dea` |
| TWRP ZIP | `9220913a4dfce76d4c86e30a6cc358a123d62fd8de0f5edee38cbb5700ba7c74` |
| Full BOOT readback | `381e99be7ef04c9dc468e5e32604f6bcbc974b99a3c816dea586a4c969139c42` |

Both before installation and after unmounting /data, the host sampled
1,565 p25 blocks and matched all 86 cache pages. The final BOOT hash
matched before reboot. Recovery accepted the request and disconnected.

#### v69 device result

The screen showed stage 83 entering `vm_commpage_init`, followed by
`write_pte_fast: PTE write is unaligned` at `pmap.c:623`. The PTE pointer
ended in `0x38a8`. The low five bits were 8, where a 16 KiB mapping made
of four 4 KiB translations requires zero. This boot ended before the
root mount. It leaves the v69 filesystem change untested on hardware.

### iOS 20H392 root-image preparation

The local iPhone X 16.7.16 IPSW is 6,171,035,648 bytes (SHA-256
`ece1194f7e233e9109c5790a8d23a4564a10a254e15ec5b09978a343265568fb`). Its
OS image member, `087-86698-044.dmg`, is 4,730,814,044 bytes (SHA-256
`80f426d5b8fca8552f95be427434f1911dbb4c2c6d28aad94f2426ddd0c92483`). The
APFS inspection utility identifies volume `SydneyUpdate20H392.D22D221OS`, role
System, with 5,259,272,192 bytes reported as consumed.

The full-tree `ipsw mount fs` and `ipsw extract --files --dmg fs` attempts did
not produce a readable APFS tree. A current Windows `ipsw` 3.1.758 binary
also succeeded with ranged extraction: it fetched `/sbin/launchd` (541,600
bytes) using 20 HTTP range requests and 3,651,166 transferred bytes from the
6,171,035,648-byte IPSW. Mach-O inspection reports `AARCH64, ARM64`, an iOS
minimum version of 16.7, and dependencies on `/usr/lib/dyld`,
`libSystem.B.dylib`, and `libobjc.A.dylib`.

The full arm64 dyld cache was separately extracted from `SystemOS.dmg`. Its 44
main, subcache, symbols, data, and link-edit files total 3,330,359,296 bytes.
The `.28.dyldlinkedit`, `.42.dyldlinkedit`, and `.symbols` files were stored as
APFS `decmpfs` type-14 LZBITMAP data in resource forks, which Windows 7-Zip
initially left as zero-byte placeholders. The new helper
`tools/restore_decmpfs_lzbitmap.py` reconstructs those streams and recognizes
the `0xFF` raw-block marker; it restored all three to the exact uncompressed
sizes in their APFS headers. `ipsw dyld info --dylibs` then parsed the cache
successfully and listed the iOS 16 system libraries, including
`libsystem_kernel.dylib` version `8796.142.1.703.8`. This validates static
extraction and cache structure; it does not establish that launchd can run on
the A8 kernel.

The ranged `ipsw` path preserves permission bits but not owners, symlink
aliases, or other filesystem metadata. Windows 7-Zip exposes Unix mode bits but
does not provide owner IDs for staging the complete tree. This was resolved
for the local build by mounting the OS, SystemOS, and AppOS APFS volumes with
`apfs-fuse`, staging their trees with numeric ownership, and generating the
Cryptex aliases and compatibility tweaks from the Galaxy S8 reference layout.

The resulting local image is
`F:\hackios-ios16-20H392-root-build\ios16-root.img`: a 17,179,869,184-byte
(16 GiB) journaled, case-sensitive HFSX volume. Its SHA-256 is
`feb814759742c73ca914b6ec21b8cd7f9980c0156670f709083d7e53af67f24e`. Read-only
guestfish inspection confirms `/sbin/launchd`,
`/System/Library/CoreServices/SpringBoard.app/SpringBoard`, the root dyld cache,
and the SystemOS Cryptex dyld cache are present; the volume reports about 4.4
GiB free. `fsck.hfsplus -f -y` reports the volume OK after repair. A subsequent
`fsck.hfsplus -f -n` still reports `Volume header needs minor repair` and
`invalid primary VHB at 2 result 35`, despite the repair-mode check succeeding.
Keep this warning visible and resolve or independently validate it before
calling the filesystem clean or using it for a device boot.

#### Native APFS reference

On December 19, two extractions of partition 3 of the original OS.dmg
produced the same 5,635,047,424 bytes. The PC file
`ios16-system-20H392.apfs` has SHA-256
`0c638c90c6dbc7ab037dc932967f95ed97d6aee380d00e808d02e9c7260588b8`.
Use 7-Zip's DMG handler on the local source in an empty directory,
then run the [read-only verifier](../tools/check_jackpotlte_apfs.py)
with Python 3.11 or later.

```sh
7z e -tdmg "$source/OS.dmg" 3.apfs
python3 tools/check_jackpotlte_apfs.py "$source/OS.dmg" 3.apfs
fsapfsinfo 3.apfs
```

The verifier pins the source digest, checks the 1,375,744-block NXSB
geometry and walks all 3,633 runs. The expanded CRC32 is `b0df860c`.
The [DMG reader](https://github.com/ip7z/7zip/blob/main/CPP/7zip/Archive/DmgHandler.cpp#L73-L90)
distinguishes type 2 sparse sectors. Excluding their 314,613,760 bytes
reproduced the table CRC32 `dee926a4` and the nsiz SHA-256 digest.
The verifier also requires zeros throughout those ranges.

With `fsapfsinfo` 20240429, the base volume reported incompatible
features `0x08`. The separate AppOS and SystemOS Cryptex volumes each
reported `0x28`. All three reported zero snapshots. The
[Apple File System Reference](https://developer.apple.com/support/downloads/Apple-File-System-Reference.pdf#page=69)
defines the sealed-volume flag as `0x20`. Only the two Cryptexes have
that flag. A flag or matching file hash does not establish
[XNU root authentication](https://github.com/apple-oss-distributions/xnu/blob/xnu-8796.141.3/bsd/kern/bsd_init.c#L908-L929).

A read-only, no-exec apfs-fuse mount reproduced the hashes of launchd,
dyld, SpringBoard, runningboardd, backboardd and the original launch
cache in the restored PC reference. The phone uses the earlier HFSX
copy. Its volume header CRC32 is `cffb4548`, while the restored
reference has `0b418f49`. Both the installer digest and kernel header
check distinguish them. Neither PC reference is a drop-in replacement.

#### Independent read-only check on 2026-12-14

The full image SHA-256 still matches the value above. Run
`python tools/inspect_jackpotlte_hfsx.py <image>` on the raw file. The inspector
found identical 512-byte header copies, 4,194,304 allocation blocks of 4 KiB
and 1,136,176 free blocks in both the header and bitmap. All 18,975 catalog
leaves linked correctly. Their 642,730 records paired each object with its
thread, covering 184,161 files and 137,203 folders plus the root. Both
`/sbin/launchd` (541,600 bytes) and SpringBoard (112,960 bytes) have ARM64
Mach-O headers, owner/group 0 and mode 0755.

The [journal flags](https://github.com/apple-oss-distributions/hfs/blob/main/core/hfs_format.h)
are 0x5, including the initialization bit. A read-only Linux
`fsck.hfsplus -f -n -d -c 128m` still gave primary VHB result 35.
As controls, two fresh, empty journaled HFSX files created with
`mkfs.hfsplus -s -J` at 128 MiB and 16 GiB reproduced the same error under
`fsck.hfsplus -f -n -d` (Ubuntu hfsprogs 540.1.linux3-6build1). A 128 MiB test matrix reproduced result 35 only
with journaling enabled, for both HFS+ and HFSX. Both non-journaled controls
passed. SHA-256 stayed unchanged for each control during verification.
Live-mode verification (`fsck.hfsplus -l -f -n -d`) on the staged image
passed. This mode omits the offline journal check in the Linux 540.1
[checker source](https://deb.debian.org/debian/pool/non-free/h/hfsprogs/hfsprogs_540.1.linux3.orig.tar.gz).
The pattern suggests an issue with the journal check. It does not rule out image-specific issues.
The inspector does not check all data extents, replay a journal or validate
a kernel mount. Keep the source image unchanged.

An independent `guestfish --ro` mount on Linux gave identical file sizes,
modes, owners and SHA-256 for launchd and SpringBoard. It also found
`/usr/lib/dyld`, both dyld cache paths, `/dev`, `/private/var` and the
`/var` symlink to `private/var`. The next filesystem check is an independent
journal-aware check or a read-only target mount of a disposable test image.
Do not mark the source image clean on the strength of the live check.

#### Full root checks on 2026-12-15

The earlier warning had two separate causes. Keep the original image intact.

1. **Host checker.** With GCC 15.2 and LTO, the Linux checker reported
   primary header result 35 even on a disposable journaled control.
   A trace showed `GetJournalInfoBlock` reading signature 0x5848 instead
   of 0x4858, returning -50 and leaving sector 2 in the active buffer list.
   A later `CacheRead` returned EDEADLK. The default “Journal is empty”
   message can appear even after the journal read fails. Rebuilding the
   same source with `-fno-strict-aliasing` gave journal result zero,
   JIB flags 5 and a block size of 4096. Neither build changed the test
   volume during verification. Both rejected a copy with its primary
   signature zeroed, with result -60. No checker was installed system-wide.
2. **Image metadata.** The new checker and the independent catalog walk
   agreed on the root directory. CNID 2 had the right valence of 19, but
   its subfolder count flag and count were zero. The other 137,203 folders
   were consistent. The [format definition](https://github.com/apple-oss-distributions/hfs/blob/31d5ec238dfab485e78a9a30b8b92d13e8914f03/core/hfs_format.h#L319-L379)
   defines that flag and the count. The inspector rejects directory hard
   links, since it only counts direct folders in this staging layout.

For reproduction, extract the [Debian 540.1.linux3-6 source package](https://deb.debian.org/debian/pool/non-free/h/hfsprogs/)
including the Debian patch series with `dpkg-source -x`. Run in the extracted
source directory with an absolute path to a regular image. To reproduce
the result 35 control, omit only `-fno-strict-aliasing` and rebuild from clean.

```sh
make clean
CFLAGS="-O2 -g -flto=auto -ffat-lto-objects -fno-strict-aliasing" make -j6
./fsck_hfs.tproj/fsck_hfs -f -n -d -c 128m "$IMAGE"
```

The [copy tool](../tools/prepare_jackpotlte_20h392_copy.py) accepts only
the exact original above. Use Python 3.11+ and a new output path each time.
Both outputs are 16 GiB raw files. The non-journaled test copy was
subsequently staged as a regular file for the v44 device trial.

```sh
python tools/prepare_jackpotlte_20h392_copy.py ios16-root.img ios16-root-counted.img
python tools/prepare_jackpotlte_20h392_copy.py ios16-root.img ios16-root-ro-test.img --readonly-root
python tools/inspect_jackpotlte_hfsx.py ios16-root-ro-test.img
python tools/check_jackpotlte_emmc.py --root ios16-root-ro-test.img
```

| Local file | SHA-256 | Read-only results |
| --- | --- | --- |
| `ios16-root-counted.img` | `94446c202d5b7f74eec7ea03307ca534edde93b8002d205dc81ccc603354536f` | Rebuilt checker and guestfish pass. Default LTO build still reports 35. |
| `ios16-root-ro-test.img` | `8d6c7cc54a795e6b730bd58a1b056948a0edd6869cf73522332ba29153deec32` | Stock and rebuilt checker pass. Guestfish opens the exact name and rejects the case variant. |

The counted copy differs at offsets 752369703 and 752369787 only
(flag 0x10 and count 13). The read-only test variant additionally clears
the journaled bit in both volume headers, preserving file allocations.
Reversing these four byte changes in the hash stream reproduces the original
SHA-256. This is specific to the cleanly unmounted source with an unused
internal journal marked for initialization. Never apply this method to an
active or dirty volume. The file itself has no write protection.

The reason to test this variant is XNU's `MNT_RDONLY | MNT_ROOTFS` mount.
The volume has last-mounted tag `fsck`. Apple's [late journal path](https://github.com/apple-oss-distributions/hfs/blob/31d5ec238dfab485e78a9a30b8b92d13e8914f03/core/hfs_vfsutils.c#L2631-L2677)
can attempt initialization on root even when read-only. The provider rejects
writes. Later, v44 mounted the non-journaled file with a volatile
overlay. That trial did not test journal initialization.

Both copies returned identical SHA-256 values for launchd, dyld and
SpringBoard through read-only guestfish. The [host provider test](../tools/check_jackpotlte_emmc.py)
fed the non-journaled copy through the project's C GPT parser and block
strategy using a synthetic, exactly 16 GiB USERDATA entry. All 41,477
distinct 4 KiB pages touched by inspection matched independent reads
at 512 and 4096 byte logical block sizes (663,632 sector reads). This
covers the header pair, bitmap, inline catalog and three binaries.
Writes and a read past the end failed. This test omits MMIO, real GPT
geometry, physical timing and XNU VFS. Before any real root trial,
check the partition size and the alternate volume header. The historical
v12 recovery log reports /data on mmcblk0p25 as 24,739 MB. This is a
filesystem size report, not exact GPT geometry. The general `rd=emmcroot0` path exposes
the entire selected partition. The v40 and v41 BOOT slice has a fixed limit. A larger partition
puts its last sector beyond this image's alternate header. Check both
boundaries and use a size-limited read-only view for any mismatched medium.
The [December 17 survey](#measured-recovery-layout) supersedes the
historical size estimate. The v42 reader limits access to the file length.

#### iOS filesystem boundary

This image is a HFSX compatibility copy populated from the IPSW's APFS System,
SystemOS, and AppOS trees, not the original APFS volume group. Apple's
platform-security documentation describes iOS storage as APFS System and Data
volumes, with signed-system-volume protection on iOS 15 and later. However, the
Galaxy S8 reference port reports running the same iPhone X 20H392 userland from
a case-sensitive HFS+ root through the lock screen. That is evidence that the
extracted HFS+ route can work without an APFS VFS driver; it does not prove this
A8 image or its launch policy. The [corrected copies](#full-root-checks-on-2026-12-15)
address the host warnings. [v44](#v44-full-root-exec-trace) confirmed the
full-root mount on this A8. Apple launchd execution, shared cache mapping
with 4 KiB pages and writable runtime paths still need device evidence.
The [launch configuration](#launch-configuration-comparison) also differs
from the source. See Apple's [APFS volume
roles](https://support.apple.com/guide/security/role-of-apple-file-system-seca6147599e/web)
and [signed-system-volume security](https://support.apple.com/guide/security/signed-system-volume-security-secd698747c9/web),
the [Galaxy S8 root builder](https://github.com/Floppikrob/ios-galaxy-s8/blob/main/tools/mkiosroot.sh),
and its [A5XELTE bring-up record](https://github.com/Floppikrob/ios-galaxy-s8/blob/main/A5XELTE_PROGRESS.md).

v38 and v39 use md0. v40 and v41 select a BOOT slice. v42 through v44
read a regular file inside the existing ext4 filesystem. v45 uses md0
with the standalone MockFS diagnostic. Only the
non-journaled 20H392 test copy was staged. No raw partition replacement
is required. See the [transfer checks](#v44-full-root-exec-trace).
See the [official ranged extraction
guide](https://github.com/blacktop/ipsw/blob/master/www/docs/guides/extract.md),
the [Galaxy S8 root-image builder](https://github.com/Floppikrob/ios-galaxy-s8/blob/main/tools/mkiosroot.sh),
and [Apple's HFS verification source](https://github.com/apple-oss-distributions/hfs/blob/main/lib_fsck_hfs/dfalib/SVerify2.c).
