#!/usr/bin/env python3
"""Check ARM64 build versions and the actual A8 XNU exec compile line."""
import argparse
from pathlib import Path
import struct


CONTROL = b"v45 iPhoneOS md0 control\0"
CONTROL_ARGS = "debug=0x14 cpus=1 keepsyms=1 rd=md0 emmcprobe=3 emmcpart=BOOT"
CATALOG = b"v46 checking 20H392 via ext4\0"
CATALOG_ARGS = CONTROL_ARGS + " a8catalog=1"
PAIR_ARGS = CATALOG_ARGS + " a8pair=1"
PAIR = b"v60 md0 launchd and dyld ready\0"


def pair_capable(kernel):
    return all(m in kernel for m in (CONTROL, CATALOG, PAIR, b"v60 rejected md0 pair\0",
                                    b"v60 MAC syscall ENOPOLICY\0", b"v60 root status ENOTSUP\0",
                                    b"iOS PID 1 dyld mapped\0", b"iOS PID 1 first syscall mprotect\0"))


def valid_md0_command(kernel, command):
    return command == control_args(kernel).encode() or (
        command == PAIR_ARGS.encode() and pair_capable(kernel))


DISPLAY_LABELS = {
    471: b"v57 A8Display row readback OK",
    472: b"v57 display geometry mismatch",
    473: b"v57 display setup failed",
    474: b"v57 display row check failed",
    475: b"v57 display not ready",
    476: b"v57 display stopped",
}


MATCH_LABELS = {
    477: b"v58 IOMobileFramebuffer matched A8",
    478: b"v58 framebuffer match failed",
}
DISPLAY_ENTITLEMENT = b"com.apple.internal.display-params-access-privileged"


FRAME_LABELS = {
    479: b"v59 full frame starting",
    480: b"v59 full frame readback OK",
    481: b"v59 surface allocation failed",
    482: b"v59 frame capture failed",
    483: b"v59 full frame transfer failed",
    484: b"v59 frame compare failed",
    485: b"v59 surface unavailable",
    486: b"v59 frame changed before transfer",
    487: b"v59 AMFI policy absent",
    488: b"v59 AMFI lacks syscall",
    489: b"v59 AMFI syscall registered",
}


def full_frame(data):
    markers = (*FRAME_LABELS.values(), b"_a8_surface_check", b"_a8_scanout_frame")
    if not any(m in data for m in markers):
        return False
    if not display_client(data) or not all(m in data for m in markers):
        raise ValueError("incomplete A8 full frame or policy probe")
    return True


def display_client(data):
    markers = (*MATCH_LABELS.values(), b"_a8_display_match", b"IOMobileFramebufferUserClient",
               DISPLAY_ENTITLEMENT)
    if not any(m in data for m in markers[:4]):
        return False
    if not display_driver(data) or not all(m in data for m in markers):
        raise ValueError("incomplete A8 framebuffer query client")
    return True


def display_driver(data):
    """v57 retains the v56 PID 1 and labels. Check the kernel separately."""
    required = (*DISPLAY_LABELS.values(), b"samsung,jackpotlte-display",
                b"_a8_scanout_present", b"_a8_scanout_last_row", b"_a8_display_status",
                b"A8Display")
    if not any(marker in data for marker in (*DISPLAY_LABELS.values(), b"_a8_scanout_present", b"A8Display")):
        return False
    for marker in required:
        if marker not in data:
            raise ValueError(f"incomplete A8 display driver, missing {marker!r}")
    if b"v56 Mach task_info PID 1 PASS\0" not in data:
        raise ValueError("missing v56 Mach probe for A8 display build")
    return True


SERVICE_LABELS = {
    378: b"v55 Sandbox syscall registered",
    379: b"v55 Sandbox policy absent",
    380: b"v55 Sandbox lacks syscall",
    382: b"v55 startup checks entered",
    383: b"v55 commpage 4K kernel 16K user",
    384: b"v55 commpage 16K kernel 16K user",
    385: b"v55 commpage unexpected shifts",
    386: b"v55 mprotect and release PASS",
    387: b"v55 scratch mmap failed",
    388: b"v55 scratch mprotect or data failed",
    389: b"v55 scratch release failed",
    390: b"v55 task and reply ports OK",
    391: b"v55 Mach port acquisition failed",
    392: b"v55 thread ID and TLS restore PASS",
    393: b"v55 thread ID failed",
    394: b"v55 thread TLS round trip failed",
    395: b"v55 Mach VM allocation OK",
    396: b"v55 Mach VM allocation failed",
    397: b"v55 guard and data PASS",
    398: b"v55 guard or data failed",
    399: b"v55 Mach VM release failed",
    445: b"v55 Mach VM and ports released",
    446: b"v55 port release failed",
    447: b"v55 launchd F_GETPATH PASS",
    448: b"v55 launchd reopen failed",
    449: b"v55 launchd F_GETPATH ENOENT",
    450: b"v55 launchd F_GETPATH error",
    451: b"v55 launchd path mismatch",
    452: b"v55 launchd close failed",
    453: b"v55 startup checks PASS",
    454: b"v55 PID 1 check failed",
}


IPC_LABELS = {n: b"v56" + text[3:] for n, text in SERVICE_LABELS.items()}
IPC_LABELS.update({
    445: b"v56 VM and temporary rights released",
    446: b"v56 reply receive release failed",
    455: b"v56 SpringBoard read CRC and EOF PASS",
    456: b"v56 SpringBoard open failed",
    457: b"v56 SpringBoard read or CRC failed",
    458: b"v56 SpringBoard close failed",
    459: b"v56 task send reference balanced",
    460: b"v56 task reference mismatch",
    461: b"v56 task send release failed",
    462: b"v56 Mach task_info PID 1 PASS",
    463: b"v56 Mach task_info transport failed",
    464: b"v56 Mach task_info reply invalid",
    465: b"v56 Mach task_info PID mismatch",
    466: b"v56 Mach VM released",
    467: b"v56 reply receive released",
    468: b"v56 Mach task_info request",
    469: b"v56 task send release invalid capability",
    470: b"v56 reply release invalid right",
})
SPRING_PATH = b"/dev/a8hx/System/Library/CoreServices/SpringBoard.app/SpringBoard\0"

PRIVATE_LABELS = {
    361: b"v54 region query ENOMEM",
    362: b"v54 region query EINVAL",
    363: b"v54 region query returned address",
    364: b"v54 region query unexpected result",
    365: b"v54 private cache space reserved",
    366: b"v54 51 ranges live after close",
    367: b"v54 102 range edges PASS",
    368: b"v54 173 segments 119 windows PASS",
    369: b"v54 private cache released",
    370: b"v54 region state stable PASS",
    371: b"v54 cache reservation failed",
    372: b"v54 invalid private layout",
    373: b"v54 range CRC failed",
    374: b"v54 segment CRC failed",
    375: b"v54 private release failed",
    376: b"v54 region state changed",
    377: b"v54 private layout starting",
}


def control_args(kernel):
    return CATALOG_ARGS if CATALOG in kernel else CONTROL_ARGS


def check_lookup(data):
    # The A8 static test issues access(path, F_OK) twice. An open on
    # /sbin/launchd always fails in MockFS, even after a successful lookup.
    # mov x1, #0 / mov x16, #33 / svc #0x80
    access = struct.pack("<III", 0xd2800001, 0xd2800430, 0xd4001001)
    if data.count(access) != 2:
        raise ValueError("expected two MockFS access(F_OK) probes")


def check_secondary(kernel, diag):
    """Reject mixtures of the userspace a8hx test and the kernel-only probe."""
    cache_path = b"/dev/a8hx/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64\0"
    versions = [v for v in (b"v51", b"v52", b"v53", b"v54", b"v55", b"v56") if v + b" a8hx ready for PID 1\0" in kernel]
    if len(versions) > 1:
        raise ValueError("mixed a8hx kernel versions")
    version = versions[0] if versions else b"v51"
    reports55 = tuple(b"A8D %03d\n" % i for i in SERVICE_LABELS if i not in (379, 380))
    labels55 = tuple(label + b"\0" for label in SERVICE_LABELS.values())
    if version == b"v56":
        reports = tuple(b"A8D %03d\n" % i for i in IPC_LABELS if i not in (379, 380))
        if (not all(diag.count(s) == 1 for s in (*reports, SPRING_PATH)) or
                not all(s + b"\0" in kernel for s in IPC_LABELS.values()) or
                any(s in kernel for s in labels55)):
            raise ValueError("incomplete or mixed v56 IPC and SpringBoard read test")
    elif SPRING_PATH in diag or b"A8D 455\n" in diag or any(s + b"\0" in kernel for s in IPC_LABELS.values()):
        raise ValueError("v56 IPC test needs its matching kernel and diagnostic")
    elif version == b"v55":
        if not all(diag.count(s) == 1 for s in reports55) or not all(s in kernel for s in labels55):
            raise ValueError("incomplete v55 startup probe or missing MAC framework")
        if any(s + b"\0" in kernel for s in PRIVATE_LABELS.values()):
            raise ValueError("mixed v54/v55 labels")
    elif any(s in diag for s in reports55) or any(s in kernel for s in labels55):
        raise ValueError("startup probe needs the matching kernel and diagnostic")
    reports54 = tuple(b"A8V %03d\n" % i for i in PRIVATE_LABELS)
    labels54 = tuple(label + b"\0" for label in PRIVATE_LABELS.values())
    if version in (b"v54", b"v55", b"v56"):
        labels54 = tuple(version + s[3:] for s in labels54)
        if not all(diag.count(s) == 1 for s in reports54) or not all(s in kernel for s in labels54):
            raise ValueError("incomplete private cache test")
    elif any(s in diag for s in reports54) or any(s in kernel for s in labels54):
        raise ValueError("private cache test needs the matching kernel and diagnostic")
    reports53 = tuple(b"A8HX %02d\n" % i for i in range(9, 12))
    labels53 = (b"v53 main cache unmapped and closed\0", b"v53 36 library headers 38 pages PASS\0",
                b"v53 cache munmap EINVAL\0", b"v53 library count or CRC failed\0")
    if version in (b"v54", b"v55", b"v56"):
        if any(s in kernel for s in labels53):
            raise ValueError("mixed library labels")
        labels53 = tuple(version + s[3:] for s in labels53)
    if version in (b"v53", b"v54", b"v55", b"v56"):
        if not all(diag.count(s) == 1 for s in reports53) or not all(s in kernel for s in labels53):
            raise ValueError("incomplete library test")
    elif any(s in diag for s in reports53) or any(s in kernel for s in labels53):
        raise ValueError("library test needs the matching kernel and diagnostic")
    markers = (version + b" a8hx ready for PID 1\0", version + b" dyld read and mmap PASS\0")
    extras = (cache_path, b"A8C 000\n") + tuple(b"A8HX %02d\n" % i for i in range(5, 9))
    if version in (b"v52", b"v53", b"v54", b"v55", b"v56"):
        if (not all(diag.count(s) == 1 for s in extras) or
                version + b" 43 files 51 ranges PASS\0" not in kernel):
            raise ValueError("incomplete cache test")
    elif any(s in diag for s in extras) or any(v + b" 43 files" in kernel for v in (b"v52", b"v53", b"v54", b"v55", b"v56")):
        raise ValueError("cache test needs the matching kernel and diagnostic")
    paths = (b"/dev/a8hx/sbin/launchd\0", b"/dev/a8hx/usr/lib/dyld\0")
    reports = tuple(f"A8HX {prefix}{i}\n".encode()
                    for prefix, count in (("0", 4), ("E", 8)) for i in range(1, count + 1))
    if not any(s in kernel for s in markers) and b"/dev/a8hx/" not in diag and b"A8HX " not in diag:
        return False
    if (not all(s in kernel for s in (*markers, CATALOG)) or
            any(diag.count(s) != 1 for s in (*paths, *reports))):
        raise ValueError("incomplete or mismatched a8hx PID 1 and kernel")
    return True


def check_control(data):
    """Verify our static PID 1 before treating it as a whole MockFS disk."""
    if build_version(data)[:2] != (2, 16 << 16):
        raise ValueError("expected iPhoneOS 16.0 PID 1")
    strings = (b"/dev/console\0", b"/dev/emmcroot0\0", b"/sbin/launchd\0",
               b"/sbin/Launchd\0", b"A8 MD0 CASE PASS\n", b"A8 MD0 CASE FAIL\n",
               b"A8 eMMC BOOT 4K PASS\n", b"A530N PID 1: heartbeat\n")
    if any(s not in data for s in strings) or b"/sbin/a8launchd\0" in data:
        raise ValueError("expected the MockFS BOOT read diagnostic only")
    check_lookup(data)
    # No external loader or libraries are available on this mount.
    offset = 32
    commands = []
    for _ in range(struct.unpack_from("<I", data, 16)[0]):
        cmd, size = struct.unpack_from("<II", data, offset)
        commands.append(cmd)
        if cmd == 0x1d:  # LC_CODE_SIGNATURE ends the CI executable
            if size != 16:
                raise ValueError("bad signature command")
            start, length = struct.unpack_from("<II", data, offset + 8)
            if not length or start + length != len(data):
                raise ValueError("truncated or padded executable")
        offset += size
    if (set(commands) != {0x19, 0x32, 0x5, 0x1d} or
            commands.count(0x5) != 1 or commands.count(0x1d) != 1):
        raise ValueError("expected the static diagnostic command list")


def check_devfs_order(startup, driver):
    """The zero-plane devfs template cannot accept the v48 link event."""
    if "devfs_make_link" in driver:
        raise ValueError("A8 driver must not link devices into the devfs template")
    call = "jackpotlte_vnode_probe(rootvnode);"
    guard = "devfs_error = devfs_kernel_mount(mounthere); if (devfs_error == 0) {"
    startup = " ".join(startup.split())
    if startup.count(call) != 1 or startup.count(guard) != 1:
        raise ValueError("expected one devfs success branch and one A8 vnode probe")
    branch = startup.split(guard, 1)[1].split("}", 1)[0]
    if call not in branch:
        raise ValueError("A8 vnode probe must follow successful devfs mount")


def check_source(original, prepared):
    """Compare with the pinned clean tree, including after DXB's patch pass."""
    # The BSD entry point checks the cache volume before the VM mapping.
    for name in ("bsd/kern/ubc_subr.c", "bsd/vm/vm_unix.c", "osfmk/vm/vm_shared_region.c",
                 "security/mac_base.c", "security/mac_internal.h", "security/mac_policy.h",
                 "osfmk/ipc/mach_kernelrpc.c"):
        if (original / name).read_bytes() != (prepared / name).read_bytes():
            raise ValueError(f"expected unmodified {name}")
    name = "bsd/kern/bsd_init.c"
    source = (original / name).read_text()
    output = (prepared / name).read_text()
    start = source.index("if (!bsd_rooted_ramdisk()) {")
    end = source.index("\n\t}\n", start) + len("\n\t}\n")
    if output.count(source[start:end]) != 1 or output.count("FSIOC_KERNEL_ROOTAUTH") != 1:
        raise ValueError("unexpected change to root authentication")
    check_devfs_order(output, (prepared / "bsd/dev/jackpotlte_emmc.c").read_text())
    print("Upstream UBC, VM shared region, MAC framework, Mach RPC and root authentication checks preserved")


def build_version(data, filetype=2):
    """Read LC_BUILD_VERSION from a thin arm64 executable or dynamic linker."""
    if len(data) < 32:
        raise ValueError("truncated Mach header")
    magic, cpu, subtype, kind, count, size = struct.unpack_from("<6I", data)
    if (magic, cpu, subtype, kind) != (0xfeedfacf, 0x100000c, 0, filetype):
        raise ValueError(f"expected thin arm64 Mach-O type {filetype}")
    offset, end = 32, 32 + size
    if end > len(data) or count > size // 8:
        raise ValueError("bad Mach-O command area")
    targets = []
    for _ in range(count):
        if offset + 8 > end:
            raise ValueError("short load command")
        cmd, length = struct.unpack_from("<II", data, offset)
        if length < 8 or length % 8 or offset + length > end:
            raise ValueError("bad load command length")
        if cmd == 0x32:  # LC_BUILD_VERSION
            if length < 24:
                raise ValueError("short LC_BUILD_VERSION")
            platform, minimum, sdk, tools = struct.unpack_from("<4I", data, offset + 8)
            if length != 24 + 8 * tools:
                raise ValueError("bad LC_BUILD_VERSION tools")
            targets.append((platform, minimum, sdk))
        elif cmd in (0x24, 0x25, 0x2f, 0x30):
            raise ValueError("unexpected legacy minimum version")
        offset += length
    if offset != end or len(targets) != 1:
        raise ValueError("expected exactly one LC_BUILD_VERSION")
    return targets[0]


def check(data, lines):
    display_driver(data)
    display_client(data)
    full_frame(data)
    if PAIR in data and not pair_capable(data):
        raise ValueError("incomplete two-file md0 support")
    platform, minimum, sdk = build_version(data)
    if (platform, minimum) != (2, 16 << 16):
        raise ValueError(f"expected iOS 16.0, got platform {platform}, min {minimum:#x}")
    if any(s not in data for s in (b"v45 iPhoneOS exec target\0", CONTROL, b"v45 MockFS lookup PASS\0")):
        raise ValueError("missing v45 iPhoneOS control or exec marker")
    seen = False
    for line in lines:
        if "/bsd/kern/kern_exec.c" not in line or "clang -c " not in line:
            continue
        words = line.split()
        args = set(words)
        overrides = args | {a + b for a, b in zip(words, words[1:]) if a in ("-D", "-U")}
        for flag in ("CONFIG_PROTECT", "CONFIG_UBSAN_MINIMAL"):
            if ("-D" + flag not in args or "-U" + flag in overrides
                    or any(a.startswith("-D" + flag + "=") for a in overrides)):
                raise ValueError(f"missing or overridden {flag} on kern_exec.c")
        if not {"-DXNU_TARGET_OS_IOS", "-DXNU_PLATFORM_iPhoneOS",
                "-miphoneos-version-min=16.0", "-DARM64_BOARD_CONFIG_A5XELTE",
                "-DMOCKFS", "-DCONFIG_EMBEDDED", "-DCONFIG_JETSAM"} <= args:
            raise ValueError("missing iPhoneOS target flags on kern_exec.c")
        if any(a.startswith(("-DXNU_TARGET_OS_OSX", "-DXNU_PLATFORM_MacOSX",
                             "-mmacosx-version-min=", "-DSWEET_HFS")) for a in args):
            raise ValueError("unexpected desktop target or HFS flag")
        seen = True
    if not seen:
        raise ValueError("missing kern_exec.c compile command")
    print(f"iPhoneOS arm64 kernel, minimum 16.0, SDK field {sdk:#x}, exec flags and stage 313 OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="store_true", help="compare clean and prepared XNU trees")
    parser.add_argument("kernel", type=Path, help="kernel or clean XNU tree")
    parser.add_argument("log", type=Path, help="build log or prepared XNU tree")
    args = parser.parse_args()
    if args.source:
        check_source(args.kernel, args.log)
    else:
        with args.log.open(encoding="utf-8", errors="replace") as log:
            check(args.kernel.read_bytes(), log)
