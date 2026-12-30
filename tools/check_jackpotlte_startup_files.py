#!/usr/bin/env python3
"""Build a *private PC fixture* for read-only early iOS 16 startup files.

Keep this off the phone. The v63 through v66 kernels accept only the original pair. No
extraction to host paths, execution of iOS programs or policy decisions.
"""
import argparse
from dataclasses import dataclass
from functools import lru_cache
import hashlib
from pathlib import Path
import posixpath
import stat
import struct
import tarfile

from a530n_boot import TARGET_BOOT_SIZE, parse_boot
from check_jackpotlte_launch import CACHE, LIMIT, absolute, jobs
from check_jackpotlte_launch_reads import CACHE_HASH, DISPLAY_JOBS, ORIGINAL, check_display_metadata
from inspect_jackpotlte_hfsx import require
from jackpotlte_pair import PAGE, SIZE, check_pair


PAIR = ("/sbin/launchd", "/usr/lib/dyld")
SPRING = posixpath.dirname(DISPLAY_JOBS["com.apple.SpringBoard"])
LINKS = {"/etc": "private/etc", "/var": "private/var", "/tmp": "private/var/tmp"}
# The only added route. Keep the original /System on the startup disk.
CACHE_LINK = "/System/Library/Caches"
EXTRA = {"/dev", "/private/var/mobile", "/private/var/tmp", "/private/var/run", "/private/var/db",
         "/private/etc/passwd", "/private/etc/group", "/System/Library/CoreServices/SystemVersion.plist"}
HEADER = struct.Struct("<8s6I")
ENTRY = struct.Struct("<4HII80s")  # parent, mode, uid, gid, offset, length, component
MAGIC = b"A8FILES1"
COMPACT = b"A8FILES2"
NATIVE = 4096
MAX_NODES = 768


def rounded(n, unit=PAGE):
    return (n + unit - 1) & -unit


def alignment(mode, unit):
    return PAGE if stat.S_ISREG(mode) and mode & 0o111 else unit


@dataclass(frozen=True)
class Node:
    mode: int
    uid: int
    gid: int
    data: bytes


CACHE_ALIAS = Node(stat.S_IFLNK | 0o755, 0, 0, ("/dev/a8hx" + CACHE_LINK).encode())


def validate(path, node):
    require(absolute(path) and "\\" not in path and path.isascii() and len(path) < 512 and
            all(0 < len(s) < 80 and s.isprintable() for s in path[1:].split("/")), "invalid pathname")
    require(0 <= node.uid <= 65535 and 0 <= node.gid <= 65535 and 0 < node.mode <= 65535,
            "invalid owner or mode")
    if path in PAIR:
        require(stat.S_ISREG(node.mode) and node.mode & 0o111, "expected executable")
    if path == CACHE_LINK:
        require(node == CACHE_ALIAS, "unexpected cache alias")
    elif path in LINKS:
        require(stat.S_ISLNK(node.mode) and node.data == LINKS[path].encode(), "unexpected alias")
    elif stat.S_ISDIR(node.mode):
        require(not node.data, "nonempty directory extent")
    else:
        require(stat.S_ISREG(node.mode) and 0 < len(node.data) <= LIMIT, "invalid file")


def collect(archive):
    """Select exact OS members. No filename or symlink is passed to the host filesystem."""
    members = {}
    for m in archive:
        path = "/" + m.name.removeprefix("./")
        if path in members:
            members[path] = None
        else:
            members[path] = m

    def fetch(path):
        m = members.get(path)
        require(m is not None and 0 <= m.size <= LIMIT, f"missing, duplicate or large member {path}")
        if m.isfile():
            with archive.extractfile(m) as fp:
                data = fp.read(LIMIT + 1)
            require(len(data) == m.size, "short file")
            kind = stat.S_IFREG
        elif m.isdir():
            kind, data = stat.S_IFDIR, b""
        else:
            require(m.issym() and path in LINKS, "unexpected archive member")
            kind, data = stat.S_IFLNK, m.linkname.encode()
        result = Node(kind | m.mode, m.uid, m.gid, data)
        validate(path, result)
        return result

    cache = fetch(CACHE).data
    require(hashlib.sha256(cache).hexdigest() == CACHE_HASH, "expected original launch database")
    entries = jobs(cache)
    bundle = {p for p in members if p == SPRING or p.startswith(SPRING + "/")}
    require(len(entries) == 532 and len(bundle) == 84, "unexpected 20H392 inventory")
    selected = set(PAIR) | EXTRA | LINKS.keys() | bundle | entries.keys() | set(DISPLAY_JOBS.values())
    selected.update((CACHE, CACHE + ".sig"))
    for path in tuple(selected):
        require(absolute(path), "invalid archive path")
        parent = posixpath.dirname(path)
        while parent != "/":
            selected.add(parent)
            parent = posixpath.dirname(parent)
    require(len(selected) <= MAX_NODES, "too many members")
    result, used = {}, 0
    for path in sorted(selected):
        node = fetch(path)
        used += rounded(len(node.data))
        require(used <= TARGET_BOOT_SIZE, "selected files too large")
        result[path] = node
    check_display_metadata(lambda p: result[p].data, entries)
    return result


def build(nodes, compact=False):
    """Index by parent and basename. Entries 1..N, zero denotes the implicit root."""
    require(2 < len(nodes) <= MAX_NODES and all(p in nodes for p in PAIR), "wrong node count")
    unit = NATIVE if compact else PAGE
    paths = sorted(nodes)
    indices = {p: i for i, p in enumerate(paths, 1)}
    disk = bytearray()
    offsets = {}

    def append(path):
        node = nodes[path]
        validate(path, node)
        align = alignment(node.mode, unit)
        if node.data:
            disk.extend(bytes(-len(disk) % align))
        offsets[path] = len(disk) if node.data else 0
        require(len(disk) + rounded(len(node.data), align) <= TARGET_BOOT_SIZE, "too large")
        disk.extend(node.data)
        disk.extend(bytes(-len(node.data) % align))

    for path in PAIR:
        append(path)
    check_pair(disk)
    disk.extend(bytes(rounded(HEADER.size + len(nodes) * ENTRY.size)))
    for path in paths:
        if path not in PAIR:
            append(path)
    HEADER.pack_into(disk, SIZE, COMPACT if compact else MAGIC, len(paths), ENTRY.size, len(disk), unit,
                     indices[PAIR[0]], indices[PAIR[1]])
    for i, p in enumerate(paths):
        node = nodes[p]
        directory, name = posixpath.split(p)
        parent = indices.get(directory, 0)
        require(directory == "/" or (parent and parent <= i and stat.S_ISDIR(nodes[directory].mode)),
                "missing parent directory")
        ENTRY.pack_into(disk, SIZE + HEADER.size + ENTRY.size*i, parent, node.mode, node.uid, node.gid,
                        offsets[p], len(node.data), name.encode())
    return bytes(disk)


def parse(disk):
    """Validate all lengths, disjoint ranges, padding, node order and aliases on readback."""
    require(SIZE + HEADER.size <= len(disk) <= TARGET_BOOT_SIZE, "invalid size")
    check_pair(disk[:SIZE])
    magic, count, unit, size, page, init, dyld = HEADER.unpack_from(disk, SIZE)
    require((magic, page) in ((MAGIC, PAGE), (COMPACT, NATIVE)) and size == len(disk) and 2 < count <= MAX_NODES and unit == ENTRY.size
            and 1 <= init <= count and 1 <= dyld <= count, "invalid header")
    end = SIZE + HEADER.size + count*unit
    require(end <= size and not any(disk[end:rounded(end)]), "bad table or padding")
    paths, nodes = [""], {}
    used = 0
    for i in range(count):
        parent, mode, uid, gid, off, length, raw = ENTRY.unpack_from(disk, SIZE + HEADER.size + i*unit)
        require(parent <= i and b"\0" in raw and b"/" not in raw, "invalid component")
        name = raw.split(b"\0", 1)[0].decode("ascii")
        path = paths[parent] + "/" + name
        align = alignment(mode, page)
        require(path > paths[-1] and off+length <= size and off % align == 0, "bad node order or extent")
        used += rounded(length, align)
        require(used <= size and length <= LIMIT, "excess data")
        node = Node(mode, uid, gid, disk[off:off+length])
        validate(path, node)
        paths.append(path)
        nodes[path] = node
    require((paths[init], paths[dyld]) == PAIR and disk == build(nodes, compact=magic == COMPACT), "noncanonical extent table")
    return nodes


def crosscheck(reader, nodes):
    """Independently resolve each selected fork in the restored PC HFSX reference."""
    @lru_cache(maxsize=MAX_NODES)
    def folder(path):
        if path == "/":
            return 2
        parent, name = posixpath.split(path)
        return struct.unpack_from(">I", reader.lookup(folder(parent), name.encode(), 1), 8)[0]

    for path, node in nodes.items():
        parent, name = posixpath.split(path)
        directory = stat.S_ISDIR(node.mode)
        raw = reader.lookup(folder(parent), name.encode(), 1 if directory else 2)
        uid, gid, mode = struct.unpack_from(">II2xH", raw, 32)
        # The HFSX copy normalizes symlink permissions to 0777.
        expected = (stat.S_IFLNK | 0o777) if path in LINKS else node.mode
        require((uid, gid, mode) == (node.uid, node.gid, expected), f"metadata mismatch at {path}")
        if not directory:
            fork = raw[88:168]
            length = struct.unpack_from(">Q", fork)[0]
            require(length == len(node.data), f"size mismatch at {path}")
            for start in range(0, length, 0x60000):
                data = node.data[start:start+0x60000]
                require(reader.read(fork, start, len(data)) == data, f"data mismatch at {path}")
    print(f"Matched {len(nodes)} files, links and directories through the linked HFSX reader")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("kernel", "boot", "archive", "reference", "output"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--compact", action="store_true", help="use 4 KiB extents for non-executables")
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions for emulation")
    from check_jackpotlte_cache_reads import Catalog
    from check_jackpotlte_console import SLIDE, machine, read_symbols
    from check_jackpotlte_mockfs import check_memdev
    from mkpayload_jackpotlte import parse_macho

    require(args.output.suffix == ".fixture" and not args.output.exists(), "need new local .fixture path")
    kernel, boot = args.kernel.read_bytes(), args.boot.read_bytes()
    require(hashlib.sha256(boot).hexdigest() == "ee97bd81e665bcd2c7960604e87ab308ba6caf3029987fb2c7eaf6dddf064967"
            and hashlib.sha256(kernel).hexdigest() == "d37d4e0b9cefa0e8fab193fe72664a15d6c15c8f047019c0451de27c9e244f2b",
            "expected v63 reference BOOT and kernel")
    require(args.archive.is_file() and args.reference.is_file()
            and args.reference.stat().st_size == 16 << 30, "expected regular source files")
    with tarfile.open(args.archive, "r:") as archive:
        nodes = collect(archive)
    require(CACHE_LINK not in nodes, "cache route would shadow an original entry")
    routed = {**nodes, CACHE_LINK: CACHE_ALIAS}
    disk = build(routed, compact=args.compact)
    require(parse(disk) == routed and parse_boot(boot)["ramdisk"].count(disk[:SIZE]) == 1, "wrong pair")
    projected = len(boot) - SIZE + len(disk)
    print(f"Private fixture {len(disk)} bytes, v63 size projection {projected}, margin {TARGET_BOOT_SIZE-projected}")
    require(projected <= TARGET_BOOT_SIZE, "exceeds BOOT size")
    with args.reference.open("rb") as fp:
        require(hashlib.file_digest(fp, "sha256").hexdigest() == ORIGINAL, "wrong reference digest")
        crosscheck(Catalog(kernel, fp), nodes)
    cpu = machine(kernel, parse_macho(kernel)["segments"])
    symbols = {k: v - SLIDE for k, v in read_symbols(kernel)[1].items()}
    requests = {sector: [(offset, offset // sector) for offset in range(0, len(disk), 4096)]
                for sector in (512, 4096)}
    check_memdev(cpu, symbols, disk, requests)
    with args.output.open("xb") as f:
        f.write(disk)
    require(args.output.read_bytes() == disk, "fixture readback failed")
    print(f"{len(nodes)} original entries and one cache alias, {len(disk)//4096} pages at both sector sizes, SHA-256 {hashlib.sha256(disk).hexdigest()}")
    print("Private PC data only. The v63 through v66 kernels cannot mount this fixture.")


if __name__ == "__main__":
    main()
