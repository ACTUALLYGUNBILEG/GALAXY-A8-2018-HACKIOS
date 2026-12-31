"""Read the original 20H392 launch configuration with the linked ARM64 catalog.

Use the separate PC reference with the original launch cache. Never edit the
working image on the phone. The simulated controller reads a regular file.
"""
import argparse
from functools import lru_cache
import hashlib
import plistlib
from pathlib import Path
import struct

from check_jackpotlte_cache_reads import Catalog, MissingComponent, PRIVATE, cache_members, dependency_pages
from check_jackpotlte_launch import (CACHE, CRYPTEXES, LIMIT, PROGRAM_LIMIT, absolute, check_programs,
                                     arm64, compare, program_paths)
from check_jackpotlte_libraries import dependencies, image_table
from inspect_jackpotlte_hfsx import require


ORIGINAL = "49ec179382565256769f6d07d017dab006fbb64eaf2309f6eeb195684effbb0b"
CACHE_HASH = "810070302b5c4d7c5f00bdc8df20aaea2dd33cd8342d2402fcdf7ff6397d374c"


def paths(reader):
    @lru_cache(maxsize=1024)
    def parent(parts):
        if not parts:
            return 2
        data = reader.lookup(parent(parts[:-1]), parts[-1], 1)
        cnid, = struct.unpack_from(">I", data, 8)
        require(cnid > 2, "invalid folder ID")
        return cnid

    def lookup(path):
        require(absolute(path) and path.isascii() and len(path) < 1024, "invalid launch path")
        parts = path[1:].encode().split(b"/")
        require(len(parts) <= 32 and all(0 < len(p) <= 255 for p in parts), "invalid component")
        return reader.lookup(parent(tuple(parts[:-1])), parts[-1], 2)

    def contents(body, limit, path):
        fork = body[88:168]
        length, = struct.unpack_from(">Q", fork)
        require(0 < length <= limit, f"unexpected size at {path}")
        data = b"".join(reader.read(fork, pos, min(length - pos, 0x60000))
                        for pos in range(0, length, 0x60000))
        require(len(data) == length, f"short read at {path}")
        return data

    def read_file(path):
        body = lookup(path)
        mode, = struct.unpack_from(">H", body, 42)
        require(mode & 0o170000 == 0o100000 and body[48:56] != b"hlnkhfs+",
                f"expected a direct regular file at {path}")
        data = contents(body, LIMIT, path)
        if path == CACHE:
            require(hashlib.sha256(data).hexdigest() == CACHE_HASH, "expected original launch cache")
        return data

    def program(path):
        # Only the two known Cryptex roots may redirect lookup. Never
        # pass a pathname read from the image to the host filesystem.
        for prefix in CRYPTEXES:
            if path.startswith(prefix):
                alias = prefix.rstrip("/")
                link = lookup(alias)
                target = alias.replace("/System/", "/private/preboot/")
                mode, = struct.unpack_from(">H", link, 42)
                require(mode & 0o170000 == 0o120000 and
                        contents(link, 1024, alias) == ("../.." + target).encode(),
                        f"unexpected Cryptex alias at {alias}")
                path = target + path[len(alias):]
                break
        try:
            body = lookup(path)
        except MissingComponent:
            return None
        if body[48:56] == b"hlnkhfs+":
            inode, = struct.unpack_from(">I", body, 44)
            require(inode, "invalid link ID")
            body = reader.lookup(parent((PRIVATE,)), f"iNode{inode}".encode(), 2)
            require(struct.unpack_from(">I", body, 44)[0] >= 2 and body[48:56] != b"hlnkhfs+",
                    "invalid hard link target")
        uid, gid, mode = struct.unpack_from(">II2xH", body, 32)
        require(mode & 0o170000 == 0o100000, f"expected regular program at {path}")
        return uid, gid, mode & 0o7777, contents(body, PROGRAM_LIMIT, path)

    return read_file, program


DISPLAY_JOBS = {
    "com.apple.SpringBoard": "/System/Library/CoreServices/SpringBoard.app/SpringBoard",
    "com.apple.backboardd": "/usr/libexec/backboardd",
    "com.apple.runningboardd": "/usr/libexec/runningboardd",
}


def check_display_metadata(read_file, entries):
    """Resolve bundle, service ownership and mobile account in the original image.

    This is an inventory of prerequisites. No jobs or service ports are created.
    """
    version = plistlib.loads(read_file("/System/Library/CoreServices/SystemVersion.plist"))
    require((version.get("ProductVersion"), version.get("ProductBuildVersion")) == ("16.7.16", "20H392"),
            "unexpected SystemVersion")
    spring = "com.apple.SpringBoard"
    back = "com.apple.backboardd"
    running = "com.apple.runningboardd"
    # Check that the scheduled program and bundle metadata select the same app.
    directory, executable = DISPLAY_JOBS[spring].rsplit("/", 1)
    info = plistlib.loads(read_file(directory + "/Info.plist"))
    require(info.get("CFBundleIdentifier") == "com.apple.springboard"
            and info.get("CFBundleExecutable") == executable and info.get("NSPrincipalClass") == executable
            and info.get("CFBundleSupportedPlatforms") == ["iPhoneOS"] and info.get("MinimumOSVersion") == "16.7"
            and info.get("UIRequiredDeviceCapabilities") == ["arm64"]
            and info.get("UIApplicationShowsViewsWhileLocked") is True, "wrong SpringBoard metadata")
    roles = {spring: {"PurpleSystemAppPort", "com.apple.springboard.services"},
             back: {"PurpleSystemEventPort", "com.apple.CARenderServer", "com.apple.iohideventsystem"},
             running: {"com.apple.runningboard"}}
    owners = {}
    for label, services in roles.items():
        job = entries.get(f"/System/Library/LaunchDaemons/{label}.plist", {})
        require(job.get("Label") == label and job.get("RunAtLoad") is True and job.get("KeepAlive") is True,
                f"unexpected startup settings for {label}")
        require(job.get("UserName") == (None if label == running else "mobile"), f"wrong user for {label}")
        if label == spring:
            require(job.get("EmbeddedHomeScreen") is True and job.get("CFBundleIdentifier") ==
                    info["CFBundleIdentifier"], "bundle and launch job disagree")
        provided = job.get("MachServices")
        require(isinstance(provided, dict) and services <= provided.keys(), f"missing service for {label}")
        for name, config in provided.items():
            require(isinstance(name, str) and name and name not in owners and
                    (config is True or isinstance(config, dict)), f"invalid or duplicate service for {label}")
            owners[name] = label
    require(len(owners) == 54, "unexpected 20H392 display service count")

    def mobile(path):
        rows = [row.split(b":") for row in read_file(path).splitlines() if row.startswith(b"mobile:")]
        require(len(rows) == 1, f"missing or duplicate mobile record in {path}")
        return rows[0]

    account, group = mobile("/private/etc/passwd"), mobile("/private/etc/group")
    require(len(account) == 7 and account[2:4] == [b"501", b"501"] and account[5] == b"/var/mobile"
            and len(group) == 4 and group[2] == account[3], "unexpected mobile identity")
    print("20H392 SpringBoard bundle, mobile UID/GID 501 and 54 display service declarations matched")
    return owners


def check_display_jobs(reader, entries, program):
    """Static prerequisites only. No launchd job is submitted to the host."""
    main, members, forks = cache_members(reader)
    shared = set()
    for label, path in DISPLAY_JOBS.items():
        plist = f"/System/Library/LaunchDaemons/{label}.plist"
        job = entries.get(plist)
        require(job and job.get("Label") == label and program_paths({plist: job}) == {path}
                and job.get("RunAtLoad") is True, f"unexpected launch job for {label}")
        file = program(path)
        require(file and file[2] & 0o111, f"missing executable for {label}")
        required, _ = dependencies(arm64(file[3]), 2, path)
        require(required, f"no required dependencies for {label}")
        windows = set()
        names, pages, count = dependency_pages(reader, main, members, forks, required, edges=windows)
        shared.update(names)
        print(f"{label} has {len(required)} direct imports and {len(names)} required cache images, "
              f"{len(pages)} header pages, {count} segments and {len(windows)} boundary windows")
    print(f"Combined display jobs reference {len(shared)} distinct required cache images")
    return shared


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("os_tar", type=Path)
    parser.add_argument("--programs", action="store_true", help="check programs in all three staging archives")
    parser.add_argument("--display", action="store_true", help="resolve display job dependencies")
    args = parser.parse_args()
    require(args.reference.is_file() and args.reference.stat().st_size == 16 << 30,
            "expected the original-launch PC reference")
    require(args.os_tar.is_file(), "expected local staging archive")
    with args.reference.open("rb") as image:
        require(hashlib.file_digest(image, "sha256").hexdigest() == ORIGINAL, "wrong PC reference")
        reader = Catalog(args.kernel.read_bytes(), image)
        read_file, program = paths(reader)
        jobs = compare(args.os_tar, read_file)
        programs = program_paths(jobs)
        require((len(jobs), len(programs)) == (532, 524), "unexpected job inventory")
        print(f"Linked ARM64 catalog, {len(jobs)} jobs, {len(programs)} paths, {reader.sectors} sectors")
        if args.display:
            check_display_metadata(read_file, jobs)
            check_display_jobs(reader, jobs, program)
        if args.programs:
            require(args.os_tar.name == "os-root.tar", "expected staging/os-root.tar")
            main_cache, _, _ = cache_members(reader)
            names = set(image_table(main_cache))
            require(len(names) == 2710, "unexpected shared cache")
            missing, outside = check_programs(args.os_tar.parent, jobs, program, names)
            require(len(missing) == 4 and set(outside) == {"/usr/libexec/fusiond"},
                    "program inventory differs from the 20H392 comparison")
            print(f"Linked ARM64 catalog including programs, {reader.sectors} sectors")


if __name__ == "__main__":
    main()
