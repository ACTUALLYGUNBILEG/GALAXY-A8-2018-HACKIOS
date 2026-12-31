"""Read-only launch configuration comparison for the local 20H392 root."""
import hashlib
import plistlib
import struct
import tarfile
from pathlib import PurePosixPath

from check_jackpotlte_libraries import dependencies
from check_jackpotlte_target import build_version


CACHE = "/System/Library/xpc/launchd.plist"
PROGRAMS = ("/sbin/launchd", "/usr/lib/dyld",
            "/System/Library/CoreServices/SpringBoard.app/SpringBoard")
LIMIT = 4 << 20
PROGRAM_LIMIT = 64 << 20
CRYPTEXES = {"/System/Cryptexes/App/": "appos-root.tar",
             "/System/Cryptexes/OS/": "systemos-root.tar"}


def absolute(path):
    return (isinstance(path, str) and path.startswith("/") and path != "/"
            and not path.startswith("//") and "\0" not in path
            and ".." not in PurePosixPath(path).parts and str(PurePosixPath(path)) == path)


def jobs(blob):
    data = plistlib.loads(blob)
    if not isinstance(data, dict) or data.get("VersionNumber") != 7:
        raise ValueError("unexpected launch cache version")
    entries = data.get("LaunchDaemons")
    if not isinstance(entries, dict) or not entries:
        raise ValueError("missing launch jobs")
    for path, job in entries.items():
        if (not absolute(path)
                or not path.endswith(".plist") or path in (CACHE, CACHE + ".sig")
                or not isinstance(job, dict) or not isinstance(job.get("Label"), str)):
            raise ValueError("invalid launch job")
    return entries


def compare(source, read_file):
    """Compare catalog bytes with regular tar members, never extracting to disk."""
    image = read_file(CACHE)
    staged = jobs(image)
    baseline = {CACHE, CACHE + ".sig", *PROGRAMS}
    entries, changed = {}, []
    with tarfile.open(source, "r:") as archive:
        for item in archive:
            path = "/" + item.name.removeprefix("./").lstrip("/")
            if path in baseline or path.endswith(".plist"):
                entries[path] = None if path in entries else item

        def read_member(path):
            item = entries.get(path)
            if item is None or not item.isfile() or not 0 < item.size <= LIMIT:
                raise ValueError(f"unexpected archive entry for {path}")
            with archive.extractfile(item) as member:
                original = member.read(LIMIT + 1)
            if len(original) != item.size:
                raise ValueError(f"truncated archive entry for {path}")
            return original

        original = read_member(CACHE)
        reference = jobs(original)
        for name, data in (("archive", original), ("image", image)):
            print(f"{name} cache: {len(data)} bytes SHA-256 {hashlib.sha256(data).hexdigest()}")
        common = staged.keys() & reference.keys()
        differences = sum(staged[k] != reference[k] for k in common)
        print(f"LaunchDaemons: archive {len(reference)}, image {len(staged)}, "
              f"missing {len(reference) - len(common)}, added {len(staged) - len(common)}, "
              f"changed {differences}")
        # Use both lists so dropping a job from the image cannot hide its plist.
        expected = baseline | staged.keys() | reference.keys()
        for path in sorted(expected, key=lambda p: entries[p].offset if entries.get(p) else -1):
            if read_member(path) != read_file(path):
                changed.append(path)
    print(f"{len(expected) - len(changed)} of {len(expected)} files match the OS staging archive")
    if changed:
        raise ValueError("source mismatch at " + ", ".join(sorted(changed)))
    return reference


def program_paths(entries):
    result = set()
    for name, job in entries.items():
        args = job.get("ProgramArguments")
        path = job.get("Program", args[0] if isinstance(args, list) and args else None)
        if not absolute(path):
            raise ValueError(f"missing or noncanonical program path in {name}")
        result.add(path)
    return result


def arm64(data):
    """Return the ordinary arm64 slice of a 20H392 executable for static inspection."""
    if not data.startswith(b"\xca\xfe\xba\xbe"):
        return data
    count = int.from_bytes(data[4:8], "big")
    end = 8 + count * 20
    if not 1 <= count <= 32 or end > len(data):
        raise ValueError("invalid universal program header")
    selected, ranges = [], []
    for cpu, subtype, start, size, align in struct.iter_unpack(">5I", data[8:end]):
        if (start < end or size < 32 or start + size > len(data) or align > 31
                or start % (1 << align) or any(start < b and start + size > a for a, b in ranges)):
            raise ValueError("invalid or overlapping universal program slice")
        ranges.append((start, start + size))
        if (cpu, subtype) == (0x100000c, 0):
            selected.append((start, start + size))
    if len(selected) != 1:
        raise ValueError("expected one baseline arm64 program slice")
    start, end = selected[0]
    return data[start:end]


def check_programs(staging, entries, image_program, libraries):
    """Compare executable content and metadata, then inventory static imports.

    Report paths absent on both sides separately from image mismatches. Some
    jobs are conditional. This does not decide which jobs launchd will start.
    """
    paths = program_paths(entries)
    checked, outside, weak = set(), {}, set()
    fat = total = 0
    for prefix, filename in (("", "os-root.tar"), *CRYPTEXES.items()):
        wanted = {p for p in paths if p.startswith(prefix)}
        if not prefix:
            wanted = {p for p in wanted if not p.startswith(tuple(CRYPTEXES))}
        with tarfile.open(staging / filename, "r:") as archive:
            for member in archive:
                path = prefix.rstrip("/") + "/" + member.name.removeprefix("./").lstrip("/")
                if path not in wanted:
                    continue
                if (path in checked or not member.isfile() or not 0 < member.size <= PROGRAM_LIMIT
                        or not member.mode & 0o111):
                    raise ValueError(f"invalid or duplicate source program at {path}")
                image = image_program(path)
                if image is None or image[:3] != (member.uid, member.gid, member.mode):
                    raise ValueError(f"missing program or metadata mismatch at {path}")
                data = image[3]
                with archive.extractfile(member) as source:
                    if len(data) != member.size or data != source.read(PROGRAM_LIMIT + 1):
                        raise ValueError(f"program data mismatch at {path}")
                code = arm64(data)
                if build_version(code)[0] != 2:
                    raise ValueError(f"unexpected program platform at {path}")
                required, optional = dependencies(code, 2, path)
                if required - libraries:
                    outside[path] = sorted(required - libraries)
                weak.update(optional - libraries)
                checked.add(path)
                fat += int(code is not data)
                total += len(data)
    missing = paths - checked
    for path in sorted(missing):
        if image_program(path) is not None:
            raise ValueError(f"unexpected image-only program at {path}")
        print(f"Absent in source and image: {path}")
    for path, unresolved in sorted(outside.items()):
        print(f"Required outside cache: {path} -> {', '.join(unresolved)}")
    print(f"{len(entries)} jobs, {len(paths)} distinct paths, {len(checked)} matching programs "
          f"({total} bytes, {fat} universal), {len(missing)} absent on both sides")
    print(f"{len(checked) - len(outside)} programs have all required names in the cache, "
          f"{len(weak)} distinct weak imports outside the cache")
    return missing, outside
