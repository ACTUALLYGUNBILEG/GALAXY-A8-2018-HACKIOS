"""Read-only launch configuration comparison for the local 20H392 root."""
import hashlib
import plistlib
import tarfile
from pathlib import PurePosixPath


CACHE = "/System/Library/xpc/launchd.plist"
PROGRAMS = ("/sbin/launchd", "/usr/lib/dyld",
            "/System/Library/CoreServices/SpringBoard.app/SpringBoard")
LIMIT = 4 << 20


def jobs(blob):
    data = plistlib.loads(blob)
    if not isinstance(data, dict) or data.get("VersionNumber") != 7:
        raise ValueError("unexpected launch cache version")
    entries = data.get("LaunchDaemons")
    if not isinstance(entries, dict) or not entries:
        raise ValueError("missing launch jobs")
    for path, job in entries.items():
        if (not isinstance(path, str) or not path.startswith("/") or path.startswith("//")
                or ".." in PurePosixPath(path).parts or str(PurePosixPath(path)) != path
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
