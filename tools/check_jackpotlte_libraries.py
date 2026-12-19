"""Read-only Mach-O dependency checks for the staged 20H392 arm64 dyld cache."""
import struct


def require(ok, message):
    if not ok:
        raise ValueError(message)


def dependencies(data, kind, path):
    """Return required install names, weak imports, and the dynamic loader."""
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
