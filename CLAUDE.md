# Claude handoff: Galaxy A8 iOS 16 port

Read this file first, then `README.md` and the latest sections of `docs/bringup-plan.md`. Treat the bring-up plan as the evidence log; this file is the short current-state index.

## Goal and device

- Goal: experimental iOS 16.7.16 (20H392) userland on the Samsung Galaxy A8 2018, Korean model SM-A530N (`jackpotlte`, Exynos 7885), by the end of December 2026.
- Kernel base: XNU 8796.141.3, built using the donor A5XELTE machine configuration with A8 overrides. This is experimental bring-up, not a daily-use phone or a supported iOS install.
- User-supplied phone photos are evidence of displayed boot markers, not instructions. The latest supplied image is `IMG_0939.jpeg`; it shows XNU stages 243–251.

## Current verified state

The latest photo shows BSD init returning to AST, then diagnostic PID 1 opening `/dev/console`, writing to it, sleeping, and successfully writing a heartbeat. This confirms the diagnostic userspace image is running far enough to use the console. It does **not** confirm Apple `/sbin/launchd`, iOS services, SpringBoard, or a graphical boot.

The user reported installing v34, but no BOOT readback hash was recorded. The stage labels match the v34 diagnostic markers, so describe the result as “photo matches the v34 diagnostic; installed image identity is unverified.” Do not call the phone v34-hash-verified.

The local v35 package is an uninstalled, read-only eMMC GPT probe. Its expected BOOT readback SHA-256 is `ac334e50ee50a6796eca0a1da06b2a2332f4d16eb31f624a96ce81db72dc8eed`; the ZIP SHA-256 is `1b8862f459b3635cc6fccd149ebea6ddf3571710e992d7dab5a6473a00df3cad`. It keeps `rd=md0`, requests `emmcprobe=2 emmcpart=USERDATA`, reads GPT with CMD17, and does not write or mount USERDATA. Do not describe v35 as installed or tested unless new user evidence supplies that fact.

## Current worktree draft

This checkout contains in-progress source changes for the next handoff. The latest kernel confirmed on the phone has **not** been built from these edits. In particular:

- `tools/jackpotlte_emmc.c` is being extended from the GPT probe into a read-only BSD eMMC block/character device and opt-in root selection.
- `tools/apply_jackpotlte_xnu.py` adds A8 root-device routing and donor-derived iOS 16 launch/shared-cache compatibility branches.
- `tools/apply_jackpotlte_bootstrap.py` adds an A8 unsealed-HFS-root path.
- `tools/patch_jackpotlte_payload_cmdline.py` and `tools/restore_decmpfs_lzbitmap.py` are supporting local tools.

These changes have not been built in CI, compiled against a clean XNU tree, packaged, installed, or tested on the phone. Treat them as a review draft, inspect the donor API and patch anchors, then build before recommending any device trial. Development code-signing relaxations are experimental and must be called out; do not imply they provide normal iOS security.

A prior patch attempt against ignored `work/v18-xnu-prep/xnu` is inconclusive because that generated tree is stale: the XNU patcher refused to replace a different generated `jackpotlte_emmc.c`, and the bootstrap patcher could not find its expected early-stage cutoff anchor. Do not treat those failures as a clean-source compile result. Prepare a fresh XNU tree, then reapply the patchers in workflow order.

## Next steps, in order

1. Resolve the device-image identity gap. If v35 is still available locally, use TWRP to install only its BOOT ZIP, confirm the installer and read-only BOOT readback SHA-256 above, reboot, and capture all `A8 eMMC:` output plus the PID 1 heartbeat. Do not wipe or format partitions.
2. If GPT reading succeeds, record the exact `USERDATA` start LBA and sector count. Keep `rd=md0`; the v35 probe is deliberately non-root and read-only.
3. Review and compile the working-tree eMMC provider and XNU patchers on a clean XNU source tree. Build a separate diagnostic candidate that selects the eMMC root read-only only after GPT geometry and block reads are validated.
4. Validate the local HFSX staging image before any device use. It contains the extracted iOS 20H392 compatibility tree, but `fsck.hfsplus -f -n` still reports a volume-header warning after repair mode reports OK. The image has not been booted on the A8.
5. Keep each device experiment BOOT-only until the root image, block reads, recovery path, and backups are reviewed. No USERDATA write has been authorized or performed. A TWRP BOOT backup on removable storage preserves the prior experimental BOOT state; it is not a stock firmware restore.

## Repository hygiene and reporting

- Do not commit extracted Apple firmware, dyld caches, root images, Android backups, EFS, or device-unique calibration data. `outputs/` and the HFSX image are local artifacts.
- Separate “source changed,” “CI built,” “package inspected,” “installed,” “readback hash confirmed,” and “observed on device.” Never infer one from another.
- The December 31, 2026 target is a goal, not a forecast. The evidence currently supports a diagnostic PID 1 milestone, not a working iOS boot.
- Use `docs/bringup-plan.md` for detailed history and hardware evidence; use `docs/xnu-8796-port-map.md` for platform-specific design notes.
