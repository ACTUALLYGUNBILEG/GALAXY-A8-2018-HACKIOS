#!/usr/bin/env python3
"""Run linked indexed md0 mount, path traversal, reads and page-ins.

Provide synthetic vnode, UPL, allocation and UIO services. The signature
lookup is observed with and without a blob, not a trust verdict. Use the
linked HFSX extent reader with real private bytes behind the sector stub.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import zlib

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (UC_ARM64_REG_PC, UC_ARM64_REG_LR, UC_ARM64_REG_SP,
                                 UC_ARM64_REG_X0, UC_ARM64_REG_X1)
from a530n_boot import parse_boot
from check_jackpotlte_cache_reads import Catalog, REGS, cache_members, library_pages
from check_jackpotlte_console import ARGS, TOP
from check_jackpotlte_handoff import copies, overlay
from check_jackpotlte_package import verify_control
from jackpotlte_pair import (FDT_END, FDT_START, PAGE, PAIR_ARGS, check_fdt_gap, check_payload,
                             check_disk, STARTUP_SIZE)
from mkpayload_jackpotlte import parse_macho, reference_tools_path


def exercise(kernel, boot, disk, image):
    payload = parse_boot(boot)["ramdisk"]
    check_fdt_gap(payload)
    check_payload(payload, kernel)
    # The largest boot yet. A write anywhere in the reserved FDT window
    # must leave all kernel inputs, the extended disk and ADT untouched.
    transit = overlay(payload, b"\xa5" * (FDT_END - FDT_START))
    assert copies(transit) == copies(payload)
    check_payload(transit, kernel)
    check_disk(disk, kernel)
    assert verify_control(payload, disk, reference_tools_path(None), PAIR_ARGS) == STARTUP_SIZE
    reader = Catalog(kernel, image)
    edges = set()
    main, members, forks = cache_members(reader)
    headers = library_pages(reader, main, members, forks, edges=edges)
    # The two harnesses reuse ARGS for unrelated structures.
    reader = Catalog(kernel, image)
    cpu, sym = reader.cpu, reader.sym
    # The kernel's SHA implementation uses linked function pointers.
    for seg in parse_macho(kernel)["segments"]:
        if seg["name"] in ("__TEXT", "__TEXT_EXEC", "__DATA_CONST", "__DATA"):
            cpu.mem_map(seg["vmaddr"], seg["vmsize"])
            cpu.mem_write(seg["vmaddr"], kernel[seg["fileoff"]:seg["fileoff"] + seg["filesize"]])
    base, arena = 0x50000000, 0x60000000
    cpu.mem_map(base, len(disk))
    cpu.mem_write(base, disk)
    cpu.mem_map(arena, 16 << 20)
    mp, dev, spec, args, component, out, sector, stop, uio = [ARGS + 4096*i for i in range(9)]
    mount, index, meta = arena, arena + 0x20000, arena + 0x40000
    scratch, page, upl = arena + 0x700000, arena + 0x800000, arena + 0x900000
    nodes = [arena + 0x4000 + 80*i for i in range(697)]
    vnodes = {n: arena + 0xa00000 + i*512 for i, n in enumerate(nodes)}
    marks, allocations, steps = [], [], []
    io = {}
    digest = None
    blob = False
    locked = False

    def put(addr, fmt, *values):
        cpu.mem_write(addr, struct.pack("<" + fmt, *values))

    def word(addr):
        return struct.unpack("<Q", cpu.mem_read(addr, 8))[0]

    def call(name, *values):
        for reg, value in zip(REGS, values):
            cpu.reg_write(reg, value)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        try:
            cpu.emu_start(sym[name], stop, count=30000000)
        except Exception:
            pc = cpu.reg_read(UC_ARM64_REG_PC)
            print(name, hex(pc), max((v, k) for k, v in sym.items() if v <= pc))
            raise
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP, name
        return cpu.reg_read(UC_ARM64_REG_X0) & 0xffffffff

    def stub(mu, pc, size, name):
        nonlocal digest, locked
        a, b, c, d, e, f = (mu.reg_read(r) for r in REGS)
        result = 0
        if name == "_PE_parse_boot_argn":
            assert mu.mem_read(a, 7) == b"a8pair\0" and c == 4
            put(b, "I", 1)
            result = 1
        elif name == "_VNOP_IOCTL":
            assert (a, b) == (dev, 0x4018645a)
            mu.reg_write(UC_ARM64_REG_X0, 0)
            mu.reg_write(UC_ARM64_REG_PC, sym["_mdevbioctl"])
            return
        elif name == "_buf_meta_bread":
            assert (a, c) == (dev, 512) and b*512 in (0, 557056)
            put(e, "Q", sector)
        elif name == "_buf_dataptr":
            result = base + (0 if not steps else 557056)
            steps.append(result)
        elif name == "_sweet_early_mark":
            marks.append(a)
        elif name == "_kalloc_type_impl_internal":
            n, = struct.unpack("<I", mu.mem_read(a + 44, 4))
            assert n == (72 if allocations else 72 + len(nodes)*8), n
            result = nodes[len(allocations)-1] if allocations else mount
            allocations.append(result)
            mu.mem_write(result, bytes(n))
        elif name == "_kalloc_ext":
            result = {81920: index, 14270464-8896512: meta, PAGE: scratch}[b]
            mu.reg_write(UC_ARM64_REG_X1, b)
        elif name == "_SHA256_Init":
            digest = hashlib.sha256()
        elif name == "_SHA256_Update":
            digest.update(mu.mem_read(b, c))
        elif name == "_SHA256_Final":
            mu.mem_write(a, digest.digest())
        elif name == "_vnode_create":
            node = word(c + 32)
            assert a == 0 and b == 88 and word(c) == mp and d == node + 24
            assert word(c + 64) == word(node)
            if node != nodes[0]:
                assert word(c + 24) == vnodes[word(node + 32)]
            put(d, "Q", vnodes[node])
            put(vnodes[node] + 0x70, "H", word(c + 8) & 0xffff)
            put(vnodes[node] + 0xd8, "QQ", mp, node)
        elif name == "_vnode_get":
            assert a in vnodes.values()
        elif name in ("_lck_mtx_lock", "_lck_mtx_unlock") and a != mount:
            assert a == sym["_jackpotlte_emmc_lock"] and locked == (name == "_lck_mtx_unlock")
            locked = not locked
        elif name == "_ubc_cs_blob_get":
            assert c & 0xffffffff == b & 0xffffffff == 0xffffffff and d == 0
            result = int(blob)
        elif name == "_uio_resid":
            result = io["left"]
        elif name == "_uio_offset":
            result = io["pos"]
        elif name == "_uiomove":
            assert c == uio and not locked
            n = min(b, io["left"])
            io["data"].extend(mu.mem_read(a, n))
            io["pos"] += n
            io["left"] -= n
        elif name.startswith("_ubc_upl_"):
            assert a == upl and b == PAGE and c == 2*PAGE
            if name == "_ubc_upl_map_range":
                assert d == 3
                mu.mem_write(page, b"\xa5"*c)
                put(e, "Q", page)
            if name == "_ubc_upl_commit_range":
                assert d == 3
            elif name == "_ubc_upl_abort_range":
                assert d == 12
            steps.append(name[9:])
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    hashes = []
    for name in """PE_parse_boot_argn VNOP_IOCTL proc_suser buf_meta_bread buf_dataptr buf_markinvalid
        buf_brelse sweet_early_mark kalloc_type_impl_internal kfree_type_impl_internal kalloc_ext
        kfree_ext SHA256_Init SHA256_Update SHA256_Final lck_mtx_init lck_mtx_lock lck_mtx_unlock
        vnode_create vnode_get ubc_cs_blob_get uiomove uio_resid uio_offset ubc_upl_map_range
        ubc_upl_unmap_range ubc_upl_commit_range ubc_upl_abort_range""".split():
        addr = sym["_" + name]
        handle = cpu.hook_add(UC_HOOK_CODE, stub, "_" + name, begin=addr, end=addr)
        if name.startswith("SHA256_"):
            hashes.append(handle)

    put(sym["_PAGE_SHIFT_CONST"], "I", 14)
    put(sym["_mdev"], "QIIII", base >> 12, len(disk) >> 12, 1, 512, 0)
    put(mp + 0x980, "Q", dev)
    put(mp + 0x91c, "I", 512)
    put(dev + 0x78, "Q", spec)
    put(spec + 32, "Q", 512)
    put(spec + 48, "Q", len(disk))
    for corruption in (1490944, 8896512, 8912896, None):
        put(mp + 0x8f8, "Q", 0)
        marks.clear()
        steps.clear()
        allocations.clear()
        if corruption:
            put(base + corruption, "B", disk[corruption] ^ 1)
        status = call("_mockfs_mountroot", mp, dev, 0)
        if corruption:
            assert status == 22 and marks == [491] and word(mp + 0x8f8) == 0
            put(base + corruption, "B", disk[corruption])
        else:
            assert status == 0 and marks == [545] and word(mp + 0x8f8) == mount, (status, marks)
    assert allocations == [mount, *nodes]
    assert call("_mockfs_root", mp, out, 0) == 0 and word(out) == vnodes[nodes[0]]
    print("Mounted 697 nodes after rejecting altered local index, extents and digests")

    # Speed up repeated mount rejections with host SHA above. Exercise the
    # kernel's own hash functions for the whole disk and each cache page.
    for handle in hashes:
        cpu.hook_del(handle)
    call("_SHA256_Init", args)
    for offset in range(0, len(disk), PAGE*4):
        call("_SHA256_Update", args, base + offset, min(PAGE*4, len(disk)-offset))
    call("_SHA256_Final", out, args)
    assert cpu.mem_read(out, 32) == hashlib.sha256(disk).digest()
    print("Linked SHA-256 matched the entire indexed disk")

    paths = {b"": 0}
    directories = {0: [(2, 4, b"."), (2, 4, b"..")]}
    for i in range(1, 697):
        entry = index + 32 + (i-1)*96
        parent, mode, uid, gid, pos, length, name = struct.unpack("<4HII80s", cpu.mem_read(entry, 96))
        name = name.split(b"\0")[0]
        path = next(p for p, n in paths.items() if n == parent) + b"/" + name
        assert path not in paths
        paths[path] = i
        directories[parent].append((i+2, mode >> 12, name))
        if mode >> 12 == 4:
            directories[i] = [(i+2, 4, b"."), (parent+2, 4, b"..")]
        node = nodes[i]
        assert (word(node), word(node + 16), word(node + 32)) == (length, mp, nodes[parent])
        put(args, "5Q", 0, vnodes[nodes[parent]], out, component, 0)
        put(component, "I", 0)
        put(component + 40, "QI", sector, len(name))
        cpu.mem_write(sector, name + b"/next\0")
        assert call("_mockfs_lookup", args) == 0 and word(out) == vnodes[node], path
        put(args, "4Q", 0, vnodes[node], 2, 0)
        assert call("_a8_pair_open", args) == 30
        put(args, "4Q", 0, vnodes[node], 1, 0)
        assert call("_a8_pair_open", args) == 0
        put(args, "4Q", 0, vnodes[node], out, 0)
        cpu.mem_write(out, bytes(1024))
        assert call("_mockfs_getattr", args) == 0
        assert word(out + 48) == length and word(out + 76) & 0xffff == mode & 0o7777, path
    assert paths[b"/System/Library/Caches/com.apple.dyld"] == 653
    assert paths[b"/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"] == 654
    assert all(paths.get(p) for p in (b"/dev", b"/sbin/launchd", b"/usr/lib/dyld"))
    print("All indexed paths, read-only opens and attributes matched")
    for folder, expected in directories.items():
        io.update(pos=0, data=bytearray())
        put(args, "7Q", 0, vnodes[nodes[folder]], uio, 0, out, out+4, 0)
        entries = []
        while True:
            io.update(left=384, data=bytearray())
            assert call("_a8_startup_readdir", args) == 0
            eof, n = struct.unpack("<II", cpu.mem_read(out, 8))
            raw = io["data"]
            for _ in range(n):
                ino, length, kind, size = struct.unpack_from("<IHBB", raw)
                assert 12 <= length <= len(raw) and length % 4 == 0 and size+9 <= length
                entries.append((ino, kind, bytes(raw[8:8+size])))
                assert not any(raw[8+size:length])
                raw = raw[length:]
            assert not raw and (n > 0 or eof)
            if eof:
                break
        assert entries == expected
        io.update(pos=4, left=384, data=bytearray())
        assert call("_a8_startup_readdir", args) == 22 and not io["data"]
    for path in (b"/etc", b"/var", b"/tmp"):
        put(args, "4Q", 0, vnodes[nodes[paths[path]]], uio, 0)
        io.update(pos=0, left=128, data=bytearray())
        assert call("_a8_pair_readlink", args) == 0
        assert io["data"] == (b"private/var/tmp" if path == b"/tmp" else b"private" + path)
    print(f"Enumerated {len(directories)} directories, rejected partial entries and verified three symlinks")
    for var in ("_emmc_ready", "_emmc_diag"):
        put(sym[var], "B", 1)
    put(sym["_emmc_catalog_stage"], "I", 320)

    def pagein(vp, offset, error=0):
        steps.clear()
        put(args, "7Q", 0, vp, upl, PAGE, offset, 2*PAGE, 0)
        result = call("_mockfs_pagein", args)
        assert result == error and not locked, (result, steps, marks)
        assert steps == ["map_range", "unmap_range", "abort_range" if error else "commit_range"], steps
        return bytes(cpu.mem_read(page, 2*PAGE))

    def read(vp, pos, count, error=0):
        io.update(pos=pos, left=count, data=bytearray())
        put(args, "4Q", 0, vp, uio, 0)
        result = call("_mockfs_read", args)
        assert result == error and not locked, (result, marks)
        return bytes(io["data"])

    programs = set()
    for path, i in paths.items():
        if not i or i > 652:
            continue
        _, mode, _, _, pos, length = struct.unpack_from("<4HII", disk, 1490944 + 32 + 96*(i-1))
        if mode & 0o170000 != 0o100000 or not mode & 0o111:
            continue
        programs.add(path.split(b"/")[-1])
        assert pos % PAGE == 0
        span = (length + PAGE - 1) & -PAGE
        for delta in range(0, length, 4096):
            put(args, "9Q", 0, vnodes[nodes[i]], delta, PAGE, out, out+8, 0, 1, 0)
            assert call("_mockfs_blockmap", args) == 0
            assert (word(out), word(out+8)) == ((pos+delta)//512, span-delta), path
        assert not any(disk[pos+length:pos+span])
    assert programs == {b"launchd", b"dyld", b"SpringBoard", b"backboardd", b"runningboardd",
                        b"SpringBoardDiagnosticExtension"}
    print("Verified 16 KiB placement and every 4 KiB block mapping of six indexed executables")

    for i in range(43):
        vp = vnodes[nodes[654+i]]
        name, fork, first, length = struct.unpack_from("<80s80sII", disk, 8896512 + 168*i)
        assert paths[b"/System/Library/Caches/com.apple.dyld/" + name.split(b"\0")[0]] == 654+i
        assert word(nodes[654+i] + 32) == nodes[653]
        assert struct.unpack("<H", cpu.mem_read(index + 32 + (653+i)*96 + 4, 2))[0] == 0
        assert fork == forks[i] and length == members[i][2]
        start = 4096 * struct.unpack_from(">I", fork, 16)[0]
        image.seek(start)
        head = image.read(2*PAGE)
        signature_at, signature_size = struct.unpack_from("<QQ", head, 40)
        assert signature_at + signature_size == length
        image.seek(start + signature_at)
        ref = image.read(signature_size)
        assert read(vp, signature_at, signature_size) == ref and not io["left"]
        assert read(vp, 0, PAGE) == head[:PAGE]
        table, = struct.unpack_from("<I", head, 392)
        image.seek(start + table)
        chunk = image.read(0xe00)
        assert len(chunk) == 0xe00 and read(vp, table, 0xe00) == chunk
        assert read(vp, PAGE-8, 32) == head[PAGE-8:PAGE+24]
        image.seek(start + length - PAGE)
        tail = image.read(PAGE)
        assert read(vp, length-128, 256) == tail[-128:] and read(vp, length, PAGE) == b""
        assert pagein(vp, 0) == head and pagein(vp, length-PAGE) == tail + bytes(PAGE)
        for prot, blob, error in ((1, False, 0), (5, False, 13), (5, True, 0), (3, True, 13), (7, True, 13)):
            put(args, "4Q", 0, vp, prot, 0)
            assert call("_a8_startup_mmap_check", args) == error
        put(args, "9Q", 0, vp, 0, PAGE, out, out + 8, 0, 1, 0)
        assert call("_mockfs_blockmap", args) == 45
    print("43 cache files matched at head, cross-page, signature tail and EOF. Checked mmap filters and UPL commits")
    # Cover the same launchd dependency graph and segment boundaries as
    # the standalone HFSX test, now via MockFS reads and VM page-ins.
    crc = 0
    for i, offset in headers:
        data = read(vnodes[nodes[654+i]], offset, 4096)
        assert len(data) == 4096
        crc = zlib.crc32(data, crc)
    assert len(headers) == 38 and crc == 0x93383ee4
    crc = 0
    for i, offset in sorted(edges):
        data = pagein(vnodes[nodes[654+i]], offset)
        crc = zlib.crc32(data[:PAGE], crc)
    assert len(edges) == 119 and crc == 0xa8016026
    print("Matched 38 library header reads and 119 segment page-ins for 36 launchd dependencies")
    vp = vnodes[nodes[654]]
    put(meta + PAGE, "B", disk[8912896] ^ 1)
    assert not read(vp, 0, PAGE, 5) and marks[-1] == 549
    assert pagein(vp, 0, 5) == bytes(2*PAGE) and marks[-1] == 549
    put(sym["_emmc_ready"], "B", 0)
    assert pagein(vp, 0, 5) == bytes(2*PAGE) and marks[-1] == 548
    print("Rejected mismatched cache data and unavailable storage without returning stale bytes")
    for path, i in paths.items():
        if not i or i > 652:
            continue
        _, mode, _, _, pos, length = struct.unpack_from("<4HII", disk, 1490944 + 32 + 96*(i-1))
        if mode & 0o170000 != 0o100000 or mode & 0o111:
            continue
        vp = vnodes[nodes[i]]
        assert read(vp, 0, length) == disk[pos:pos+length], path
        assert pagein(vp, 0) == disk[pos:pos+min(length, 2*PAGE)].ljust(2*PAGE, b"\0"), path
    print("Compact local data read and page-in zero fill matched")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("kernel", "boot", "disk", "root"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    with args.root.open("rb") as image:
        exercise(args.kernel.read_bytes(), args.boot.read_bytes(), args.disk.read_bytes(), image)
