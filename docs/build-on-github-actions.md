# Build XNU for the Galaxy A8

## Current iPhoneOS diagnostic

The [v45 build notes](bringup-plan.md#v45-iphoneos-build) track the
iPhoneOS cross-build, results and remaining filesystem work. The
[workflow](../.github/workflows/jackpotlte-xnu.yml) runs on macOS
15 Intel with Xcode 16.4. It uses the public iPhoneOS SDK for arm64,
including libfirehose_kernel, and keeps macOS for the build tools.
The target is iOS 16.0 on a Cortex-A53 with the A8 board overrides.

Check the run conclusion and the contents of `jackpotlte-xnu-kernel`.
A failed job can still upload logs and executables. For the MockFS test,
require a successful run, `kernel.development.a5xelte`, `SHA256SUMS`,
`build.log` and `jackpotlte-diag.mach` from the same archive. The
kernel file keeps its historical artifact name. The HFS+ comparison
disk and alternate eMMC executable do not belong in a v45 BOOT image.
The workflow never creates a Samsung installer or accesses the phone.

## Historical build notes

The Windows workspace has no Xcode. WSL has produced v11 by applying a guarded
one-instruction patch to the v10 Mach-O; the full HakiOS build still exits with
post-link symbol-set/export-checker errors for donor IORPC exports. V11 reached
BSD initialization, then panicked at `pthread_shims.c:318` because the pthread
function table was null. The root cause is that the bundled Apple libpthread
provider was compiled only for the SWEET board. The A8 source-preparation
script now enables its provider sources and 56-byte storage layout for the
A5XELTE build. GitHub Actions run [42771897514](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/42771897514)
successfully built XNU 8796.141.3 and uploaded a kernel-only artifact. The
WSL-only diagnostic build disables `SWEET_HFS`; its donor integration expects
macOS target headers. Earlier boot milestones and their device results are in
the bring-up plan. The workflow at `.github/workflows/jackpotlte-xnu.yml`
uses a macOS 15 Intel runner and Xcode 16.4, pins the S8 donor and XNU build
helper, stages the known A5XELTE donor patch subset, then applies the local A8
overrides. The donor's GIC patch is trimmed only to omit its conflicting board
match; the A8 override script writes that match afterward.

The earlier workflow built XNU and a separate minimal HFS+ diagnostic root
disk containing the diagnostic PID 1. It uploads build outputs for inspection.
It does not package Samsung BOOT or flash the phone. Its machine config is
still the A5XELTE donor config with A8 values overlaid, so a successful compile
is only a build milestone, not proof the kernel will boot on the A530N or run
Apple's iOS userland.

The workflow runs on pull requests targeting `main`, pushes to `main`, and
manual **Actions → jackpotlte first XNU build → Run workflow** dispatches. The
latest confirmed v34 build was GitHub Actions
[run 47658943563](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/47658943563),
which produced the diagnostic kernel and root disk. The current pull request
adds automatic CI for its source draft. Its first run,
[48967840210](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48967840210),
failed during source preparation: the bootstrap patcher expected a SWEET-only
UFS root comment that is absent from the prepared XNU tree. No Xcode build or
kernel compilation ran. Run 48968186417 also stopped before Xcode because the
donor patch stack inserts a conditional SWEET root block, so the exact braces
before the RAMDisk-to-memory-root boundary vary. Run 48968453744 also failed
at that anchor. The patcher now uses the unique memory-root section heading.
Run 48968689372 passed source preparation, Xcode selection, and root-disk
construction, then was cancelled during dependency setup when a follow-up
commit arrived. Run 48970690472 passed the same steps but remained in
dependency setup and did not reach XNU compilation before the next workflow
revision. The current workflow checks only the command-line tools needed by CI
and adjusts the pinned helper to skip its interactive `gum` and `xcodes`
checks, since this job already sets `MACOS_VERSION` and selects Xcode. Run
[56](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48971263280)
passed source prep, Xcode selection, root-disk creation, dependency verification,
and helper configuration, then failed before XNU compilation: Apple's macOS
13.5 KDK package installer reported an extraction error. Its 12,513-byte
artifact contains no kernel. The workflow now expands the KDK package payload
and stages the expected `.kdk` bundle directly, with a `System.kext` check.
That workaround is unverified until a clean CI run completes the KDK setup and
compiles XNU. Run
[57](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48972598205)
failed before creating a job because the new workflow YAML had under-indented
multiline text. Run
[58](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48972972776)
passed prep and helper configuration, then found a shell syntax error in the
generated `dxb/build.sh` at line 491: the replacement lacked a trailing newline.
KDK staging and XNU compilation did not run. The source now preserves that
newline. Run
[59](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48973673083)
passed helper parsing and entered `choose_xnu()`, but `pkgutil --expand-full`
failed because its output directory was already created by `mktemp -d` (`File
exists`). The KDK bundle was not staged and XNU compilation did not run; the
artifact contains no kernel. Run
[60](https://github.com/ACTUALLYGUNBILEG/GALAXY-A8-2018-HACKIOS/actions/runs/48974741087)
used a fresh destination and expanded the package, but the search did not find
the expected `.kdk` directory name. It did not stage a KDK or compile XNU; the
artifact contains no kernel. The current proposal locates `System.kext` and
derives its containing KDK root. None of runs 51–60 compiled the current source
draft. The
`.gitignore` excludes the local BOOT readback, probe images, and generated ADT;
do not add those device images to a public source repository. Download the
artifact while signed in to GitHub and inspect its format and SHA-256 before
using it to package a Samsung BOOT candidate.

Preserve the validated header and DTBH when preparing a candidate.
Inspect the full package and keep the TWRP BOOT backup available
before any BOOT-only test.

The runner choice follows GitHub's current runner images: macOS 14 was retired
on 2026-11-02, while the macOS 15 image includes Xcode 16.4. The S8 donor adds
the `IORPC.kernelContent` field needed by newer IIG output. [GitHub runner image
status](https://github.com/actions/runner-images), [XNU donor patch](https://github.com/Floppikrob/ios-galaxy-s8/blob/04b41729e89f702261e5599dbe3677e8ee5f5ee3/xnu/patches/0083-xcode27-iig-kernel-content.patch)
