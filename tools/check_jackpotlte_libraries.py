"""Read-only Mach-O dependency checks for the staged 20H392 arm64 dyld cache."""
import struct


def require(ok, message):
    if not ok:
        raise ValueError(message)


def dependencies(data, kind, path, *, segments=None):
    """Return required and weak imports. Optionally collect 20H392 cached segments."""
    require(len(data) >= 32, f"short Mach header in {path}")
    magic, cpu, subtype, typ, count, length = struct.unpack_from("<6I", data)
    require((magic, cpu, subtype, typ) == (0xfeedfacf, 0x100000c, 0, kind),
            f"wrong arm64 image type in {path}")
    end = 32 + length
    require(0 < count <= length // 8 and end <= len(data), f"bad command area in {path}")
    strong, weak, ids, loaders = set(), set(), [], []
    pos = 32
    for _ in range(count):
        require(pos + 8 <= end, f"short load command in {path}")
        cmd, size = struct.unpack_from("<II", data, pos)
        require(8 <= size <= end - pos and size % 8 == 0, f"bad command size in {path}")
        if cmd == 0x19 and segments is not None:  # LC_SEGMENT_64
            require(kind == 6 and size >= 72, f"short cached segment in {path}")
            name, addr, span, offset, length, maximum, initial, sections = struct.unpack_from(
                "<16s4Q3I", data, pos + 8)
            require(size == 72 + sections * 80 and span == length,
                    f"wrong cached segment size in {path}")
            require(not (initial & ~maximum or maximum & ~7), f"bad protections in {path}")
            if length:
                segments.append((name.rstrip(b"\0"), addr, offset, length, maximum))
            else:
                # 20H392 libusd_ms contains one zero-length __tf_func.
                # It has no bytes to sample. Verify the section geometry
                # instead of computing an edge at fileoff - 1.
                require(path == "/usr/lib/usd/libusd_ms.dylib" and sections == 1 and
                        name.rstrip(b"\0") == b"__DATA_DIRTY" and
                        struct.unpack_from("<16s16sQQI", data, pos + 72) ==
                        (b"__tf_func".ljust(16, b"\0"), name, addr, 0, offset),
                        f"unexpected empty segment in {path}")
        # LC_LOAD_DYLIB, LC_ID_DYLIB, LC_LOAD_DYLINKER, LC_LOAD_WEAK_DYLIB,
        # LC_REEXPORT_DYLIB, LC_LAZY_LOAD_DYLIB, LC_LOAD_UPWARD_DYLIB.
        if cmd in (0xc, 0xd, 0xe, 0x80000018, 0x8000001f, 0x20, 0x80000023):
            minimum = 12 if cmd == 0xe else 24
            require(size > minimum, f"short path command in {path}")
            offset, = struct.unpack_from("<I", data, pos + 8)
            require(minimum <= offset < size, f"bad path offset in {path}")
            value, terminator, _ = data[pos + offset:pos + size].partition(b"\0")
            require(value and terminator, f"invalid load path in {path}")
            name = value.decode()
            if cmd == 0xd:
                ids.append(name)
            elif cmd == 0xe:
                loaders.append(name)
            elif cmd == 0x80000018:
                weak.add(name)
            else:
                strong.add(name)
        pos += size
    require(pos == end, f"wrong command count in {path}")
    require(ids == ([path] if kind == 6 else []), f"wrong install name at {path}")
    require(loaders == (["/usr/lib/dyld"] if kind == 2 else []), f"wrong loader at {path}")
    return strong, weak


def slide_page_v2(raw, first, slide):
    """Independent expected bytes for a single 64-bit 20H392 v2 chain."""
    require(len(raw) == 4096, "unexpected relocation page size")
    if first == 0x4000:
        return raw
    block = bytearray(raw)
    pos = 4 * first
    while pos <= 4088:
        value, = struct.unpack_from("<Q", raw, pos)
        step = ((value >> 40) & 0xffff) * 4
        value &= ~0xffff0000000000
        struct.pack_into("<Q", block, pos, value + slide if value else 0)
        if not step:
            return block
        require(step >= 8, "overlapping fixups")
        pos += step
    # For a pointer split across two pages, this page holds its low word.
    require(pos == 4092, "relocation past page")
    low, = struct.unpack_from("<I", raw, pos)
    struct.pack_into("<I", block, pos, (low + slide) & 0xffffffff)
    return block


def segment_windows(segments, mappings, image_address):
    """Resolve cached library ranges by unslid VM address, then check member file offsets."""
    windows = set()
    names = set()
    for name, address, offset, length, maximum in segments:
        require(name and name not in names, "missing or duplicate segment name")
        names.add(name)
        if name == b"__TEXT":
            require(image_address == address and maximum & 4, "misplaced library header")
        matches = [m for m in mappings if m[0] <= address and address + length <= m[1]]
        require(len(matches) == 1, "segment outside a unique cache mapping")
        base, _, pos, member, allowed = matches[0]
        require(offset == pos + address - base and not maximum & ~allowed,
                "segment file offset or permissions disagree with mapping")
        for edge in (offset, offset + length - 1):
            windows.add((member, edge & ~16383))
    require({b"__TEXT", b"__LINKEDIT"}.issubset(names), "missing text or linkedit")
    return windows


def read_extent(read, extents, bs, pos, size):
    """Read a bounded range of a catalog fork, including split commands."""
    require(pos >= 0 and size > 0, "invalid cache read")
    output = bytearray()
    for start, count in extents:
        if pos >= count * bs:
            pos -= count * bs
            continue
        take = min(size, count * bs - pos)
        output.extend(read(start * bs + pos, take))
        size -= take
        if not size:
            return bytes(output)
        pos = 0
    raise ValueError("cache read past last extent")


def image_table(main):
    # dyld_cache_header.imagesOffset and imagesCount in the iOS 16 layout.
    require(len(main) >= 456, "truncated cache header")
    start, count = struct.unpack_from("<II", main, 448)
    require(start >= 512 and 0 < count <= (len(main) - start) // 32, "bad image table")
    names, addresses = {}, set()
    for i in range(count):
        address, _, _, offset, _ = struct.unpack_from("<QQQII", main, start + i * 32)
        require(start + count * 32 <= offset < len(main), "bad cache name offset")
        end = main.find(b"\0", offset, offset + 1024)
        require(end > offset and main[offset] == 47, "bad cache path")
        path = main[offset:end].decode()
        require(path not in names and address not in addresses, "duplicate image in cache")
        names[path] = address
        addresses.add(address)
    return names


def check_libraries(main, runtime, read, bs, programs):
    """Resolve load commands against the actual cached images, without mapping code."""
    names = image_table(main)
    require(len(names) == 2710 and "/usr/lib/dyld" in names, "unexpected 20H392 image set")
    executable = []
    for header, extents in runtime:
        offset, count = struct.unpack_from("<II", header, 16)
        for i in range(count):
            address, size, fileoff, _, initial = struct.unpack_from("<QQQII", header, offset + 32*i)
            if initial & 4:
                executable.append((address, address + size, fileoff, extents))
    imports = {}
    missing_weak = 0
    for path, address in names.items():
        locations = [item for item in executable if item[0] <= address < item[1]]
        require(len(locations) == 1, f"expected one executable mapping for {path}")
        start, end, offset, extents = locations[0]
        pos = offset + address - start
        require(address + 32 <= end, f"short image header at {path}")
        header = read_extent(read, extents, bs, pos, 32)
        size, = struct.unpack_from("<I", header, 20)
        require(0 < size <= 65536 and address + 32 + size <= end, f"bad image length at {path}")
        code = header + read_extent(read, extents, bs, pos + 32, size)
        strong, weak = dependencies(code, 7 if path == "/usr/lib/dyld" else 6, path)
        require(strong <= names.keys(), f"unresolved library in {path}: {strong - names.keys()}")
        imports[path] = strong
        missing_weak += len(weak - names.keys())
    print(f"20H392 cache validated {len(names)} Mach headers and install names, "
          f"{missing_weak} weak references outside cache")
    for path, code in programs.items():
        strong, weak = dependencies(code, 2, path)
        require(strong and strong <= names.keys(), f"missing dependency in {path}: {strong - names.keys()}")
        seen, pending = set(), set(strong)
        while pending:
            name = pending.pop()
            seen.add(name)
            pending.update(imports[name] - seen)
        print(f"{path} resolves {len(strong)} direct and {len(seen)} total required libraries, "
              f"{len(weak - names.keys())} weak references outside cache")
    return set(names)
