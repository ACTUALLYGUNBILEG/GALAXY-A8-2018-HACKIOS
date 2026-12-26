#!/usr/bin/env python3
"""Read-only structural checks for the locally staged raw iOS HFSX image.

Checks the header pair, allocation counts, catalog leaf chain, file/folder
threads, folder counts and selected executables. Does not mount, replay or
repair anything. Directory hard links are outside this staging layout.
Only supports metadata forks covered by their inline extents. This is not a
substitute for fsck or for testing the target kernel's HFS implementation.
"""
import argparse
from collections import Counter
import hashlib
import struct
from pathlib import Path

from check_jackpotlte_target import build_version
from check_jackpotlte_libraries import check_libraries
from check_jackpotlte_launch import CRYPTEXES, PROGRAM_LIMIT, check_programs, compare as compare_launch


# Unmodified arm64 executables from the local iPhone10,6 20H392 OS image.
IOS16_FILES = {
    "/sbin/a8launchd": (541600, "12370e5ee35bf28ae479b6c4b4455f4f4693ab803e37c5eb3032537c18cac61c"),
    "/usr/lib/dyld": (922912, "5806834564fe6462ae981d0915d612b1eb2f6f168822b5d278bee56254933757"),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_cache_layout(members):
    """Check the 20H392 runtime mappings, excluding the separate symbols file.

    XNU 8796.141.3 limits from osfmk/mach/shared_region.h and bsd/vm/vm_unix.c.
    These are virtual ranges, independent of the A8's physical RAM window.
    """
    base, window = 0x180000000, 0x100000000
    # dyld-1066.8 SharedCacheRuntime.cpp passes one extra file entry
    # (fd -1) and mapping for its dynamic configuration.
    require(0 < len(members) and len(members) + 1 <= 256, "invalid shared region file count")
    ranges = []
    for index, (offset, header, length) in enumerate(members):
        require(len(header) >= 512 and length >= len(header), "short cache header")
        platform, _, start, size, slide = struct.unpack_from("<IIQQQ", header, 216)
        require(platform == 2 and start == base + offset, "bad cache platform or VM offset")
        if index == 0:
            require(offset == 0 and size > 0 and (size | slide) & 4095 == 0
                    and size + slide <= window, "invalid ARM64 shared region")
            span, max_slide = size, slide
            dynamic, capacity = struct.unpack_from("<QQ", header, 496)
            require(capacity == 0x4000 and dynamic + capacity == span,
                    "invalid dynamic configuration area")
        else:
            require(offset and not size and not slide, "bad subcache region fields")
        table, count = struct.unpack_from("<II", header, 16)
        extended, n = struct.unpack_from("<II", header, 312)
        require(0 < count == n and 512 <= table and table + count * 32 <= extended
                and extended + n * 56 <= len(header), "invalid cache mapping tables")
        cursor = 0
        for i in range(count):
            addr, extent, pos, maximum, initial = struct.unpack_from("<QQQII", header, table + 32 * i)
            a, e, p, info, info_size, _, m, v = struct.unpack_from(
                "<QQQQQQII", header, extended + 56 * i)
            require((addr, extent, pos, maximum, initial) == (a, e, p, m, v),
                    "cache mapping tables disagree")
            require(0 < extent and (addr | extent | pos) & 4095 == 0
                    and pos == cursor and pos + extent <= length, "bad cache file range")
            require((i or addr == start) and start <= addr and addr + extent <= base + dynamic,
                    "bad cache VM range")
            require(not (maximum & ~7 or initial & ~maximum), "bad cache protections")
            require(bool(info) == bool(info_size) and info + info_size <= length,
                    "bad slide info range")
            ranges.append((addr, addr + extent))
            cursor += extent
    require(len(ranges) + 1 <= 256 * 8, "too many shared region mappings")
    ranges.sort()
    require(all(a[1] <= b[0] for a, b in zip(ranges, ranges[1:])), "overlapping cache mappings")
    require(ranges[-1][1] == base + dynamic, "inconsistent shared region span")
    return len(ranges), span, max_slide


def check_ios_cache(selected, read, fork, bs, total, *, libraries=False):
    """Verify the 20H392 cache set and both aliases of each HFSX hard link.

    Uses the dyld_cache_header and dyld_subcache_entry layouts in
    https://github.com/apple-oss-distributions/dyld/blob/main/include/mach-o/dyld_cache_format.h
    This is specific to the staged iPhone10,6 image, not a general cache parser.
    """
    base = "/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
    cryptex = "/private/preboot/Cryptexes/OS"
    link = selected.get("/System/Cryptexes/OS")
    require(link and struct.unpack_from(">H", link, 42)[0] & 0o170000 == 0o120000
            and fork(link[88:168], bs) == b"../../private/preboot/Cryptexes/OS",
            "missing SystemOS symlink")
    inodes = set()
    sizes = []
    runtime = []
    files = []

    def member(suffix, uuid, vm_offset):
        path = base + suffix
        a, b = selected.get(path), selected.get(cryptex + path)
        require(a and b and a[48:56] == b[48:56] == b"hlnkhfs+"
                and a[44:48] == b[44:48], f"bad hard link pair for {path}")
        ino, = struct.unpack_from(">I", a, 44)
        body = selected.get(f"/\0\0\0\0HFS+ Private Data/iNode{ino}")
        require(body and ino and ino not in inodes, f"missing or reused inode for {path}")
        inodes.add(ino)
        require(struct.unpack_from(">I", body, 44)[0] == 2
                and struct.unpack_from(">H", body, 42)[0] & 0o170000 == 0o100000,
                f"unexpected cache link count or mode at {path}")
        desc = body[88:168]
        length, _, count = struct.unpack_from(">QII", desc)
        extents = [(a, n) for a, n in struct.iter_unpack(">II", desc[16:80]) if n]
        require(bs <= length <= count * bs and sum(n for _, n in extents) == count
                and all(0 < a and a + n <= total for a, n in extents),
                f"bad cache extents at {path}")
        sizes.append(length)
        for i, (start, blocks) in enumerate(extents):
            header = read(start * bs, bs)
            read((start + blocks - 1) * bs, bs)
            if i == 0:
                require(header[:16] == b"dyld_v1   arm64\0" and header[88:104] == uuid,
                        f"cache UUID or architecture mismatch at {path}")
                if vm_offset is not None:
                    runtime.append((vm_offset, header, length))
                    files.append((header, extents))
        return desc

    main = fork(member("", bytes.fromhex("8f970452c9e33e88b114feb1864bc9e0"), 0), 1 << 20)
    table, count = struct.unpack_from("<II", main, 392)
    require(count == 42 and table + 56 * count <= len(main), "invalid subcache table")
    uuids = {main[88:104], main[400:416]}
    for i in range(count):
        uuid, vm_offset, suffix = struct.unpack_from("<16sQ32s", main, table + 56 * i)
        name = suffix.split(b"\0", 1)[0].decode("ascii")
        require(name.split(".")[1:2] == [f"{i+1:02}"] and uuid not in uuids and any(uuid),
                f"bad subcache entry {i+1}")
        uuids.add(uuid)
        member(name, uuid, vm_offset)
    member(".symbols", main[400:416], None)
    require(len(uuids) == 44 and sum(sizes) == 3330359296, "incomplete 20H392 cache set")
    mappings, span, slide = check_cache_layout(runtime)
    print(f"ARM64 cache layout OK, {len(runtime)} runtime files, {mappings} file mappings "
          f"plus dynamic configuration, "
          f"span {span:#x}, maximum slide {slide:#x}")
    for library in (b"/usr/lib/libSystem.B.dylib", b"/usr/lib/libobjc.A.dylib"):
        require(library + b"\0" in main, f"missing cache path {library!r}")
    print(f"20H392 cache headers and hard links OK, {len(sizes)} files, {sum(sizes)} bytes")
    if libraries:
        programs = {}
        for path in ("/sbin/launchd", "/System/Library/CoreServices/SpringBoard.app/SpringBoard"):
            require(path in selected, f"missing {path}")
            programs[path] = fork(selected[path][88:168], 64 << 20)
        return check_libraries(main, files, read, bs, programs)


def read_program(path, selected, fork, bs):
    """Resolve the two known Cryptex aliases and HFS file links in this image."""
    for prefix in CRYPTEXES:
        if path.startswith(prefix):
            alias = prefix.rstrip("/")
            link = selected.get(alias)
            target = alias.replace("/System/", "/private/preboot/")
            require(link and struct.unpack_from(">H", link, 42)[0] & 0o170000 == 0o120000
                    and fork(link[88:168], bs) == ("../.." + target).encode(),
                    f"unexpected Cryptex alias at {alias}")
            path = target + path[len(alias):]
            break
    body = selected.get(path)
    if body is None:
        return None
    if body[48:56] == b"hlnkhfs+":
        ino, = struct.unpack_from(">I", body, 44)
        body = selected.get(f"/\0\0\0\0HFS+ Private Data/iNode{ino}")
        require(ino and body and struct.unpack_from(">I", body, 44)[0] >= 2,
                f"bad program hard link at {path}")
    uid, gid, mode = struct.unpack_from(">II2xH", body, 32)
    require(mode & 0o170000 == 0o100000, f"non-regular program at {path}")
    return uid, gid, mode & 0o7777, fork(body[88:168], PROGRAM_LIMIT)


def inspect(path, diagnostic=None, *, plan_root_count=False, sectors=None, ios_cache=False,
            libraries=False, launch_source=None, programs=False):
    """Return proposed field edits only for an uninitialized root folder count."""
    if programs and (not launch_source or launch_source.name != "os-root.tar" or diagnostic):
        raise ValueError("--programs requires --launch-source pointing to the original os-root.tar")
    libraries = libraries or programs
    ios_cache = ios_cache or libraries
    with path.open("rb") as stream:
        size = stream.seek(0, 2)

        def read(pos, length):
            require(0 <= pos <= size and 0 <= length <= size - pos, "read outside image")
            if sectors is not None and length:
                sectors.update(range(pos // 4096, (pos + length - 1) // 4096 + 1))
            stream.seek(pos)
            data = stream.read(length)
            require(len(data) == length, "short image read")
            return data

        vh = read(1024, 512)
        require(vh == read(size - 1024, 512), "header copies differ")
        require(vh[:4] == b"HX\x00\x05", "expected HFSX version 5")
        flags, jib = struct.unpack_from(">I4xI", vh, 4)
        files, folders, bs, total, free = struct.unpack_from(">5I", vh, 32)
        require(bs == 4096 and total * bs == size, "unexpected block geometry")
        print(f"HFSX matching headers, {total} x {bs} bytes, flags {flags:#x}")
        if flags & 0x2000:
            jflags, start, length = struct.unpack(">I32xQQ", read(jib * bs, 52))
            require(jflags & 1 and length and start + length <= size, "invalid journal range")
            print(f"journal flags {jflags:#x}, offset {start}, size {length}, "
                  f"needs initialization {bool(jflags & 4)}")
        require(flags & 0x100 and not (flags & 0x800), "unclean unmount or inconsistent volume")

        def fork(desc, limit):
            length, _, count = struct.unpack_from(">QII", desc)
            require(0 < length <= count * bs <= limit, "unexpected fork length")
            parts = []
            for start, blocks in struct.iter_unpack(">II", desc[16:80]):
                if blocks:
                    require(start and start + blocks <= total, "invalid inline extent")
                    parts.append((start, blocks))
            require(sum(n for _, n in parts) == count, "fork needs extent overflow records")
            return b"".join(read(a * bs, n * bs) for a, n in parts)[:length]

        # Small volumes pad the bitmap to an allocation block. Ignore slack
        # beyond the recorded number of allocation blocks, including tail bits.
        valid = (total + 7) // 8
        bitmap = fork(vh[112:192], ((valid + bs - 1) // bs) * bs)
        require(len(bitmap) >= valid, "bitmap size mismatch")
        used = sum(b.bit_count() for b in bitmap[:total // 8])
        if total % 8:
            used += (bitmap[total // 8] >> (8 - total % 8)).bit_count()
        require(total - used == free, "free block mismatch")
        print(f"bitmap matches header, {free} free allocation blocks")

        cat = memoryview(fork(vh[272:352], 512 << 20))
        # BTHeaderRec.keyCompareType after the 14-byte BTNodeDescriptor.
        require(len(cat) >= 52 and cat[51] == 0xBC, "catalog is not binary case-sensitive")
        records, first, last, ns, _, nodes = struct.unpack_from(">IIIHHI", cat, 20)
        require(ns in (4096, 8192, 16384, 32768) and nodes * ns <= len(cat), "bad B-tree size")
        current, previous, seen = first, 0, set()
        objects, threads, targets = {}, {}, {}
        directories, entries, children = {}, Counter(), Counter()
        root_offset = None
        names = {"launchd", "SpringBoard", "dyld", "a8launchd"}
        count = nf = nd = 0
        while current:
            require(current < nodes and current not in seen, "catalog loop or invalid node")
            seen.add(current)
            node = cat[current * ns:(current + 1) * ns]
            nxt, prev, kind, height, nr = struct.unpack_from(">IIbBH", node)
            require(prev == previous and kind == -1 and height == 1, "invalid catalog leaf")
            require(0 < nr < ns // 2, "invalid record count")
            offsets = struct.unpack_from(f">{nr+1}H", node, ns - 2 * (nr + 1))[::-1]
            require(offsets[0] >= 14 and offsets[-1] <= ns - 2 * (nr + 1), "bad offsets")
            for a, b in zip(offsets, offsets[1:]):
                require(a + 10 <= b, "short or unordered catalog record")
                length, parent, chars = struct.unpack_from(">HIH", node, a)
                require(length == 6 + 2 * chars and a + length + 4 <= b, "invalid key")
                name = bytes(node[a + 8:a + length + 2]).decode("utf-16-be")
                body = node[a + length + 2:b]
                typ = struct.unpack_from(">H", body)[0]
                if typ in (1, 2):
                    require(len(body) >= (88 if typ == 1 else 248), "short catalog object")
                    cnid = struct.unpack_from(">I", body, 8)[0]
                    require(cnid not in objects, "duplicate catalog ID")
                    objects[cnid] = (typ, parent, name)
                    entries[parent] += 1
                    recflags = struct.unpack_from(">H", body, 2)[0]
                    if typ == 1:
                        children[parent] += 1
                        valence, subdirs = struct.unpack_from(">I76xI", body, 4)
                        directories[cnid] = (recflags, valence, subdirs)
                        if cnid == 2:
                            require(parent == 1, "bad root parent")
                            root_offset = current * ns + a + length + 2
                    else:
                        require(not (recflags & 0x20 and body[48:56] == b"fdrpMACS"),
                                "directory hard links unsupported")
                    nf += typ == 2
                    nd += typ == 1
                    if typ == 2 and (programs or name in names or
                            (launch_source and name.endswith((".plist", ".plist.sig"))) or (ios_cache and
                            (name == "OS" or name.startswith(("iNode", "dyld_shared_cache_arm64"))))):
                        targets[cnid] = bytes(body)
                else:
                    require(typ in (3, 4) and not chars and parent not in threads, "bad thread")
                    require(len(body) >= 10, "short catalog thread")
                    pid, n = struct.unpack_from(">IH", body, 4)
                    require(10 + 2 * n <= len(body), "short thread name")
                    label = bytes(body[10:10 + 2 * n]).decode("utf-16-be")
                    threads[parent] = (typ - 2, pid, label)
                count += 1
            previous, current = current, nxt
        require(previous == last and count == records, "leaf tail or record count mismatch")
        require((nf, nd - 1) == (files, folders), "catalog/header count mismatch")
        require(threads == objects, "catalog threads and objects differ")
        print(f"{len(seen)} leaves, {count} records, {nf} files, {nd - 1} folders plus root")
        require(root_offset is not None and entries[1] == 1, "missing or duplicate root")
        require(all(p == 1 or p in directories for p in entries), "bad catalog parent")
        edits = ()
        for cnid, (recflags, valence, subdirs) in directories.items():
            require(valence == entries[cnid], f"bad valence for directory {cnid}")
            if not recflags & 0x10:
                require(plan_root_count and cnid == 2 and subdirs == 0,
                        f"missing folder count flag for directory {cnid}")
                # Both known images have the root record in the first inline extent.
                start, blocks = struct.unpack_from(">II", vh, 288)
                require(root_offset + 88 <= blocks * bs, "root outside first extent")
                pos = start * bs + root_offset
                edits = ((pos + 2, struct.pack(">H", recflags), struct.pack(">H", recflags | 0x10)),
                         (pos + 84, bytes(4), struct.pack(">I", children[2])))
            else:
                require(subdirs == children[cnid], f"wrong folder count for directory {cnid}")
        print(f"{nd} directories checked, {entries[2]} root entries, {children[2]} subfolders")

        selected = {}
        for cnid, body in targets.items():
            parts = []
            for _ in range(256):
                if cnid == 2:
                    break
                _, cnid, name = objects[cnid]
                parts.append(name)
            require(cnid == 2, "bad parent chain")
            pathname = "/" + "/".join(reversed(parts))
            require(pathname not in selected, "duplicate catalog path")
            selected[pathname] = body
        if launch_source:
            def local_file(name):
                body = selected.get(name)
                require(body and struct.unpack_from(">H", body, 42)[0] & 0o170000 == 0o100000,
                        f"missing regular file at {name}")
                return fork(body[88:168], 4 << 20)

            entries_by_path = compare_launch(launch_source, local_file)
        if ios_cache:
            cache_names = check_ios_cache(selected, read, fork, bs, total, libraries=libraries)
        if programs:
            check_programs(launch_source.parent, entries_by_path,
                           lambda path: read_program(path, selected, fork, bs), cache_names)
        paths = ["/sbin/launchd"]
        if diagnostic is None:
            paths.append("/usr/lib/dyld")
            paths.append("/System/Library/CoreServices/SpringBoard.app/SpringBoard")
        else:
            require((1, 2, "dev") in objects.values(), "missing /dev directory")
            child = b"/sbin/a8launchd\0" in diagnostic.read_bytes()
            layout = (3, 6) if child else (1, 4)
            require(threads[2][1] == 1 and (nf, nd) == layout, "unexpected fixture layout")
            if child:
                paths.extend(IOS16_FILES)
            require(not flags & 0x2000, "expected an unjournaled test disk")
        for name in paths:
            require(name in selected, f"missing {name}")
            body = selected[name]
            uid, gid, mode = struct.unpack_from(">II2xH", body, 32)
            require(mode & 0o111, f"missing execute bits for {name}")
            data = fork(body[88:168], 64 << 20)
            require(data[:8] == b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01", f"unexpected Mach-O in {name}")
            if ios_cache and diagnostic is None:
                # Check the actual bytes read from the full HFSX volume. The
                # v41 fixture used the same launchd under a different name.
                source = "/sbin/a8launchd" if name == "/sbin/launchd" else name
                if source in IOS16_FILES:
                    require((len(data), hashlib.sha256(data).hexdigest()) == IOS16_FILES[source],
                            f"wrong 20H392 file at {name}")
                platform, minimum, sdk = build_version(data, 7 if name == "/usr/lib/dyld" else 2)
                require(platform == 2 and minimum >> 16 == 16, f"wrong iOS target at {name}")
                print(f"{name} iOS minimum {minimum:#x}, SDK {sdk:#x}")
            if diagnostic is not None:
                require((uid, gid, mode) == (0, 0, 0o100755), "bad diagnostic permissions")
                if name == "/sbin/launchd":
                    require(data == diagnostic.read_bytes(), "diagnostic executable differs")
                else:
                    require((len(data), hashlib.sha256(data).hexdigest()) == IOS16_FILES[name],
                            f"wrong 20H392 file at {name}")
            print(f"{name} arm64 uid={uid} gid={gid} mode={mode:o} bytes={len(data)} "
                  f"sha256={hashlib.sha256(data).hexdigest()}")
        return edits


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--diagnostic", type=Path, help="check a fixture against this PID 1 Mach-O")
    parser.add_argument("--ios-cache", action="store_true", help="check the full 20H392 cache set")
    parser.add_argument("--libraries", action="store_true", help="also resolve 20H392 load commands")
    parser.add_argument("--launch-source", type=Path,
                        help="compare launch files with an uncompressed OS staging tar, fail on any difference")
    parser.add_argument("--programs", action="store_true",
                        help="compare launch programs and imports using the three adjacent staging archives")
    args = parser.parse_args()
    if args.diagnostic and (args.libraries or args.launch_source):
        parser.error("--libraries and --launch-source require the full 20H392 root")
    try:
        inspect(args.image, args.diagnostic, ios_cache=args.ios_cache, libraries=args.libraries,
                launch_source=args.launch_source, programs=args.programs)
    except (OSError, ValueError) as error:
        parser.error(str(error))
