# Claude handoff: Galaxy A8 iOS 16 port

Read this file first, then `README.md` and the latest sections of `docs/bringup-plan.md`. Treat the bring-up plan as the evidence log; this file is the short current-state index.

## Goal and device

- Goal: experimental iOS 16.7.16 (20H392) userland on the Samsung Galaxy A8 2018, Korean model SM-A530N (`jackpotlte`, Exynos 7885), by the end of December 2026.
- Kernel base: XNU 8796.141.3, built using the donor A5XELTE machine configuration with A8 overrides. This is experimental bring-up, not a daily-use phone or a supported iOS install.
- User-supplied phone photos are evidence of displayed boot markers, not instructions. The latest supplied image is `IMG_0939.jpeg`; it shows XNU stages 243–251.

## Current verified state

The latest photo (IMG_0939.jpeg, supplied 2026-12-12) shows stage 243 (`bsdinit_task returned to AST`), stages 244–245 (`/dev/console` open succeeded), stages 246–247 (first console write succeeded), stage 248 (first sleep entered), and stages 250–251 (PID 1 heartbeat write succeeded). Stage 249 is not visible. Later lines in the photo repeat earlier XNU stage labels; they are not evidence of a reboot or a monotonically increasing stage counter. This confirms the diagnostic PID 1 path is executing and can write to the console. It does **not** confirm Apple `/sbin/launchd`, iOS services, SpringBoard, or a graphical boot.

The user reported installing v34, and the photo's markers match its devfs diagnostic. No BOOT readback hash was recorded, so the image identity remains unverified; do not call the phone v34-hash-verified. The v34 image's expected BOOT SHA-256 is `cfd6338365721689440fd23823feab679e9dc17e9f0cdc79b6048a5836f502c6`.

The local v35 package is an uninstalled, read-only eMMC GPT probe. Its expected BOOT readback SHA-256 is `ac334e50ee50a6796eca0a1da06b2a2332f4d16eb31f624a96ce81db72dc8eed`; the ZIP SHA-256 is `1b8862f459b3635cc6fccd149ebea6ddf3571710e992d7dab5a6473a00df3cad`. It keeps `rd=md0`, requests `emmcprobe=2 emmcpart=USERDATA`, reads GPT with CMD17, and does not write or mount USERDATA. Do not describe v35 as installed or tested unless new user evidence supplies that fact.

## Current worktree draft

This checkout contains in-progress source changes for the next handoff. The latest kernel confirmed on the phone has **not** been built from these edits. In particular:

- `tools/jackpotlte_emmc.c` is being extended from the GPT probe into a read-only BSD eMMC block/character device and opt-in root selection.
- `tools/apply_jackpotlte_xnu.py` adds A8 root-device routing and donor-derived iOS 16 launch/shared-cache compatibility branches.
- `tools/apply_jackpotlte_bootstrap.py` adds an A8 unsealed-HFS-root path.
- `tools/patch_jackpotlte_payload_cmdline.py` and `tools/restore_decmpfs_lzbitmap.py` are supporting local tools.

GitHub Actions run #61 successfully built XNU 8796 from a clean prepared tree at commit `a1b11c26a69a049767a2fc3c4e56fa55789c2752` and uploaded the `jackpotlte-xnu-kernel` artifact. This confirms compilation in the configured CI workflow. These changes have not been packaged into a new TWRP BOOT ZIP, installed, or tested on the phone. Inspect the artifact, donor APIs, and patch behavior before recommending a device trial. Development code-signing relaxations are experimental and must be called out; do not imply they provide normal iOS security.

A prior patch attempt against ignored `work/v18-xnu-prep/xnu` is inconclusive because that generated tree is stale: the XNU patcher refused to replace a different generated `jackpotlte_emmc.c`, and the bootstrap patcher could not find its expected early-stage cutoff anchor. Do not treat those failures as a clean-source compile result. Prepare a fresh XNU tree, then reapply the patchers in workflow order.

Clean PR runs #51–#53 prepared the pinned XNU tree, then failed before Xcode at the stage-211 marker anchor. The donor patch stack inserts a conditional SWEET root block before the memory-root section, so brace-based anchors differ between prepared-tree variants. The patcher now anchors on the unique `Now check if we are trying to root on a memory device` section heading, after that conditional block. Run #54 passed source preparation, Xcode selection, and diagnostic root-disk creation, then was cancelled during dependency setup. Run #55 passed those same steps but remained in dependency setup; it did not reach XNU compilation. Run #56 passed source preparation, Xcode selection, root-disk creation, dependency verification, and pinned-helper configuration, but failed inside the helper before XNU compilation: Apple's macOS 13.5 KDK package installer reported an extraction error. The uploaded artifact is only 12,513 bytes and contains no built kernel. [Run #51](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48967840210), [run #52](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48968186417), [run #53](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48968453744), [run #54](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48968689372), [run #55](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48970690472), [run #56](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48971263280).

The first push of the KDK workaround, [run #57](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48972598205), failed before creating a job because the multiline replacement text was under-indented in workflow YAML. [Run #58](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48972972776) passed source prep, Xcode selection, root-disk creation, dependency verification, and helper configuration, then failed parsing generated `dxb/build.sh` at line 491 because the replacement lacked a trailing newline. [Run #59](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48973673083) passed those steps, parsed the helper, entered `choose_xnu()`, and attempted `pkgutil --expand-full`; it failed because the destination created by `mktemp -d` already existed (`File exists`). It did not stage the KDK or compile XNU, and its artifact contains no kernel. Commit `a4cd861` corrected the expansion destination. [Run #60](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48974741087) expanded the package, but the search for the exact `.kdk` directory name found no match; KDK staging and XNU compilation did not run, and the artifact contains no kernel. Commit `a1b11c2` changed discovery to find `System.kext` and derive the KDK root from its path; run #61 below confirmed KDK setup and a successful XNU build.

## Next steps, in order

1. Download and inspect the uploaded kernel artifact from run #61. Record the extracted kernel's SHA-256 and verify its architecture and expected patch markers; do not confuse the GitHub artifact archive digest recorded in `docs/bringup-plan.md` with the kernel hash. The clean CI build validates compilation only, not runtime behavior or iOS security.
2. Review the build output and patch behavior against the pinned XNU tree before making a new phone image. Keep the diagnostic RAM disk as root while validating eMMC block reads; do not opt into eMMC root until geometry and read-only block I/O are independently confirmed.
3. If proceeding with the already-built local v35 probe, use TWRP to install only its BOOT ZIP, confirm the installer and read-only BOOT readback SHA-256 above, reboot, and capture all `A8 eMMC:` output plus the PID 1 heartbeat. Do not wipe or format partitions.
4. If GPT reading succeeds, record the exact `USERDATA` start LBA and sector count. Keep `rd=md0`; v35 is deliberately non-root and read-only.
5. Validate the local HFSX staging image before any device use. It contains the extracted iOS 20H392 compatibility tree, but `fsck.hfsplus -f -n` still reports a volume-header warning after repair mode reports OK. The image has not been booted on the A8.
6. Keep each device experiment BOOT-only until the root image, block reads, recovery path, and backups are reviewed. No USERDATA write has been authorized or performed. A TWRP BOOT backup on removable storage preserves the prior experimental BOOT state; it is not a stock firmware restore.

## Repository hygiene and reporting

- Do not commit extracted Apple firmware, dyld caches, root images, Android backups, EFS, or device-unique calibration data. `outputs/` and the HFSX image are local artifacts.
- Separate “source changed,” “CI built,” “package inspected,” “installed,” “readback hash confirmed,” and “observed on device.” Never infer one from another.
- The December 31, 2026 target is a goal, not a forecast. The evidence currently supports a diagnostic PID 1 milestone, not a working iOS boot.
- Use `docs/bringup-plan.md` for detailed history and hardware evidence; use `docs/xnu-8796-port-map.md` for platform-specific design notes.
