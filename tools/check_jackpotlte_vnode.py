"""Exercise the linked v47 through v56 filesystem callbacks with simulated XNU services.

Use the same ARM64 machine and sampled p25 device as the catalog test.
No host mount or phone write occurs. The simulator substitutes the kernel's
vnode allocation, namei, mount management, dispatch, context, UPL, cache and uio.
"""
import hashlib
import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                                 UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5,
                                 UC_ARM64_REG_X6, UC_ARM64_REG_X7, UC_ARM64_REG_SP,
                                 UC_ARM64_REG_PC, UC_ARM64_REG_LR)
from check_jackpotlte_console import ARGS, SLIDE, TOP
from inspect_jackpotlte_hfsx import IOS16_FILES


def check_vnodes(cpu, symbols, call, marks, outcome, *, mount=False, cache_pages=None, page_bytes=4096):
    assert page_bytes in (4096, 16384)
    users = mount in (b"v51", b"v52", b"v53", b"v54", b"v55", b"v56")
    paging = users or mount == b"v50"
    retained = users and outcome == "valid"
    user_ctx, other_ctx = ARGS + 160, ARGS + 184
    user_file = None
    system_link = "_a8_pair_readlink" in symbols
    mkdir = paging or mount == b"v49"
    scratch = ARGS + 0x3000
    ops, ctx, mp = scratch + 128, scratch + 256, scratch + 512
    cred, proc, uio = ctx + 8, ctx + 16, ctx + 24
    live, lookups, samples, recycled, released = {}, [], [], [], []
    io = {}
    registers = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3,
                 UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X6, UC_ARM64_REG_X7)

    def word(addr):
        return struct.unpack("<Q", cpu.mem_read(addr, 8))[0]

    def integer(addr):
        return struct.unpack("<I", cpu.mem_read(addr, 4))[0]

    # Check the actual linked vector descriptor before substituting dispatch.
    desc = symbols["_a8_hx_opv_desc"]
    vector, table = word(desc) - SLIDE, word(desc + 8) - SLIDE
    assert vector == symbols["_a8_hx_ops"]
    entries = {}
    for i in range(13):
        key, fn = struct.unpack("<QQ", cpu.mem_read(table + i * 16, 16))
        if not key:
            break
        entries[key - SLIDE] = fn - SLIDE
    expected = dict(default="vn_default_error", lookup="a8_hx_vlookup", read="a8_hx_vread",
                    inactive="nop_inactive", fsync="nop_fsync", reclaim="a8_hx_reclaim")
    if mount:
        expected.update(open="a8_hx_vopen", close="nop_close", getattr="a8_hx_vgetattr")
    if paging:
        expected["pagein"] = "a8_hx_pagein"
    if users:
        expected.update(mmap_check="a8_hx_mmap_check", mmap="nop_mmap")
    assert entries == {symbols["_vnop_" + key + "_desc"]: symbols["_" + name]
                       for key, name in expected.items()}
    cpu.mem_write(vector, struct.pack("<Q", ops))

    # Model VFS service dispatch. Run each callback in the kernel itself,
    # returning through an emulated trampoline instead of nesting emu_start.
    secondary, stat, cn, out = mp + 64, ARGS + 0x4000, scratch + 640, scratch + 760
    resume = stat + 0xf00
    pending = []
    mounted = []
    stream = bytearray()
    flags = 0x10001d  # DONTBROWSE | NODEV | NOSUID | NOEXEC | RDONLY
    fsid = 0x6138687800001234
    if mount:
        cpu.mem_map(stat, 4096)
        table = symbols["_a8_hx_vfsops"]
        # XNU 8796 ARM64 struct vfstable is 96 bytes. No root callback,
        # VFC_VFSCANMOUNTROOT or VFC_VFSLOCALARGS on the secondary view.
        slots = integer(symbols["_maxvfsslots"])
        assert 0 < slots < 64
        rows = [symbols["_vfstbllist"] + i * 96 for i in range(slots)]
        row, = [r for r in rows if word(r) == table + SLIDE]
        assert bytes(cpu.mem_read(row + 8, 5)) == b"a8hx\0"
        assert (integer(row + 24), integer(row + 32), word(row + 40), integer(row + 64)) == (
            0x61386878, 0x1000, 0, 0x104)
        assert word(row + 96) == symbols["_mockfs_vfsops"] + SLIDE
        assert word(row + 96 + 40) == symbols["_mockfs_mountroot"] + SLIDE
        vfs = {}
        for index, op in ((0, "mount"), (2, "unmount"), (3, "root"), (5, "stats")):
            vfs[op] = word(table + 8 * index) - SLIDE
            assert vfs[op] == symbols["_a8_hx_" + op]
        assert word(table + 80) - SLIDE == symbols["_a8_hx_init"]

    def string(addr):
        return bytes(cpu.mem_read(addr, 48)).split(b"\0", 1)[0]

    def vnop(op, *args):
        key = symbols["_vnop_" + op + "_desc"]
        cpu.mem_write(scratch, struct.pack("<" + "Q" * (1 + len(args)), key, *args))
        return entries[key], (scratch,)

    def dispatch(op, args):
        target, (arg,) = vnop(op, *args)
        cpu.reg_write(UC_ARM64_REG_X0, arg)
        cpu.reg_write(UC_ARM64_REG_PC, target)

    # ARM64 XNU 8796 nameidata has ni_vp/ni_dvp at 40/48 and a
    # 256-byte path buffer before ni_loopcnt and ni_cnd at offset 336.
    parent_vp, child_vp = scratch + 2048, scratch + 2816
    directory = {}
    refs = []
    mkdir_errors = {
        "namei-failed": b"devfs lookup failed",
        "path-exists": b"mountpoint unavailable",
        "wrong-parent": b"parent is not devfs",
        "mkdir-denied": b"mkdir authorization failed",
        "mkdir-failed": b"devfs mkdir failed",
    }
    if paging:
        mkdir_errors["dev-lookup-failed"] = b"/dev lookup failed"
        mkdir_errors["namei-failed"] = b"devfs leaf lookup failed"
        pl, page = stat + 0xb00, stat + 4096
        cpu.mem_map(page, 0x20000 if users else 4096)
        upl, cache = {}, {}
        offsets = tuple(pos & -page_bytes for pos in (0, 541600 // 2, 541599))
        # Model the selected VM page size separately from 4 KiB storage blocks.
        # Let the real vnode_pagein and VNOP_PAGEIN build the argument
        # record, walk the one-page list and propagate callback errors.
        cpu.mem_write(symbols["_PAGE_SHIFT_CONST"], struct.pack("<I", page_bytes.bit_length() - 1))
        desc = symbols["_vnop_pagein_desc"]
        cpu.mem_write(desc, bytes(4))
        cpu.mem_write(ops, struct.pack("<Q", entries[desc]))
        cpu.mem_write(secondary + 48, struct.pack("<Q", row))

    def service(name, a, b, c, d, e, f, g, h):
        nonlocal flags
        if paging and name == "_vnode_lookup" and not mounted:
            assert string(a) == b"/dev" and (b, d) == (1, ctx)
            assert not live and not refs and not directory and marks[-1][0] == 340
            if outcome == "dev-lookup-failed":
                return 2
            cpu.mem_write(c, struct.pack("<Q", parent_vp))
            refs.append(parent_vp)
            return 0
        if name == "_kernel_mount":
            assert not live and len(released) == 3 and not mounted
            if mkdir:
                assert directory["ready"] and directory["done"] and not refs
                assert outcome not in mkdir_errors
            assert string(a) == b"a8hx" and string(d) == b"/dev/a8hx"
            assert (b, c, e, f, g, h) == (0, 0, 0, 0, flags, 0)
            assert word(cpu.reg_read(UC_ARM64_REG_SP)) == ctx
            # Check the new mount cannot be enabled without MNT_NOEXEC.
            flags &= ~4
            assert (yield vfs["mount"], (secondary, 0, 0, ctx)) == 1
            flags |= 4
            if outcome == "mount-refused":
                return 1
            assert (yield vfs["mount"], (secondary, 0, 0, ctx)) == 0
            assert b"a8ios16.img\0" in bytes(cpu.mem_read(stat, 2304))
            mounted.append(secondary)
            assert (yield vfs["stats"], (secondary, stat + 2304, ctx)) == 0
            assert integer(stat + 2304 + 48) == 4096
            return 0
        if name == "_vfs_unmountbyfsid":
            assert word(a) == fsid and (b, c) == (0, ctx) and mounted and not live
            rc = yield vfs["unmount"], (secondary, 0, ctx)
            if not rc:
                mounted.clear()
            return rc
        assert mounted and not live
        wrong = name == "_vnode_lookup"
        if wrong:
            assert (b, d) == (1, ctx)
            output = c
        else:
            assert name == "_vnode_open" and (b, c, d, f) == (1, 0, 1, ctx)
            output = e
        path = string(a)
        assert path == b"/dev/a8hx/sbin/" + (b"Launchd" if wrong else b"launchd")
        assert (yield vfs["root"], (secondary, out, ctx)) == 0
        parent = word(out)
        for part in path.split(b"/")[-2:]:
            cpu.mem_write(cn + 64, part + b"\0")
            cpu.mem_write(cn + 40, struct.pack("<QI", cn + 64, len(part)))
            rc = yield vnop("lookup", parent, out, cn, ctx)
            if rc:
                assert wrong and part == b"Launchd" and rc == 2 and not word(out)
                live.clear()
                return rc
            parent = word(out)
        assert not wrong and len(live) == 3
        assert (yield vnop("getattr", parent, stat + 2944, ctx)) == 0
        assert (yield vnop("open", parent, 2, ctx)) == 30  # EROFS
        if outcome == "open-failed" or (users and outcome == "unmount-busy"):
            live.clear()
            return 13
        assert (yield vnop("open", parent, 1, ctx)) == 0
        cpu.mem_write(output, struct.pack("<Q", parent))
        return 0

    def advance(value):
        generator, lr = pending[-1]
        try:
            target, args = generator.send(value)
        except StopIteration as done:
            pending.pop()
            cpu.reg_write(UC_ARM64_REG_X0, done.value)
            cpu.reg_write(UC_ARM64_REG_LR, lr)
            cpu.reg_write(UC_ARM64_REG_PC, lr)
            return
        for reg, val in zip(registers, args):
            cpu.reg_write(reg, val)
        cpu.reg_write(UC_ARM64_REG_LR, resume)
        cpu.reg_write(UC_ARM64_REG_PC, target)

    def hook(mu, addr, size, name):
        a, b, c, d, e, f, g, h = (mu.reg_read(reg) for reg in registers)
        result = 0
        if name == "_resume":
            return advance(a & 0xffffffff)
        if name in ("_kernel_mount", "_vnode_lookup", "_vnode_open", "_vfs_unmountbyfsid"):
            assert not pending
            pending.append((service(name, a, b, c, d, e, f, g, h), mu.reg_read(UC_ARM64_REG_LR)))
            return advance(None)
        if name == "_snprintf":
            assert b == 48 and string(c) == b"%s (%d)"
            sp = mu.reg_read(UC_ARM64_REG_SP)
            label = string(c) % (string(word(sp)), integer(sp + 8))
            assert len(label) < b
            mu.mem_write(a, label + b"\0")
            result = len(label)
        elif name == "_namei":
            assert not live and len(released) == 3 and not directory
            assert marks[-1][0] == (342 if paging else 340)
            assert string(word(a)) == (b"a8hx" if paging else b"/dev/a8hx") and integer(a + 8) == 2
            if paging:
                assert word(a + 48) == parent_vp and refs == [parent_vp]
            comp = a + 336
            assert (integer(comp), integer(comp + 4), word(comp + 8), word(comp + 16)) == (
                1, 0x480008 if paging else 0x80008, ctx, a)  # v50 adds USEDVP
            if outcome == "namei-failed":
                result = 2
            else:
                existing = child_vp if outcome == "path-exists" else 0
                mu.mem_write(a + 40, struct.pack("<QQ", existing, parent_vp))
                mu.mem_write(comp + 40, struct.pack("<QII", word(a) + (0 if paging else 5), 4, 123))
                refs[:0] = [child_vp, parent_vp] if existing else [parent_vp]
                directory.update(nd=a, done=False, ready=False)
        elif name == "_vfs_name":
            assert a == mp and refs == [parent_vp]
            mu.mem_write(b, b"mockfs\0" if outcome == "wrong-parent" else b"devfs\0")
        elif name == "_vn_authorize_mkdir":
            assert refs == [parent_vp] * (2 if paging else 1) and not directory["done"]
            assert (a, b, d, e) == (parent_vp, directory["nd"] + 336, ctx, 0)
            assert (integer(c + 76) & 0xffff, integer(c + 224)) == (0o500, 2)
            if outcome == "mkdir-denied":
                result = 13
            else:
                directory["authorized"] = c
        elif name == "_vn_create":
            assert not word(b) and not directory["done"]
            assert (a, c, d, e, f, g, h) == (parent_vp, directory["nd"], directory["authorized"],
                                             0, 0, 0, ctx)
            if outcome == "mkdir-failed":
                result = 5
            else:
                mu.mem_write(b, struct.pack("<Q", child_vp))
                refs.insert(0, child_vp)
        elif name == "_vnode_update_identity":
            assert (a, b, string(c), d, e, f) == (child_vp, parent_vp, b"a8hx", 4, 123, 3)
            assert refs == [child_vp] + [parent_vp] * (2 if paging else 1) and not directory["done"]
            directory["ready"] = True
        elif name == "_nameidone":
            assert a == directory["nd"] and not directory["done"] and refs
            directory["done"] = True
        elif name in ("_vfs_getnewfsid", "_vfs_statfs", "_vfs_iskernelmount", "_vfs_flags", "_vflush"):
            assert a == secondary
            if name == "_vfs_getnewfsid":
                mu.mem_write(stat + 60, struct.pack("<Q", fsid))
            elif name == "_vflush":
                assert not b and not c and not live
                result = 16 if outcome == "unmount-busy" else 0
            else:
                result = {"_vfs_statfs": stat, "_vfs_iskernelmount": 1, "_vfs_flags": flags}[name]
        elif name == "_ubc_getsize":
            assert a == max(live) and mounted and marks[-1][0] == 335
            result = 541600
        elif name == "_vnode_getalways_from_pager":
            assert a == max(live) and mounted and not upl and len(stream) == 541600
            assert marks[-1][0] == 344 + len(cache)
            upl["state"] = "held"
        elif name == "_UBCINFOEXISTS":
            assert a == max(live) and upl["state"] == "held"
            result = 1
        elif name == "_ubc_create_upl_kernel":
            assert (a, b, c, f) == (max(live), offsets[len(cache)], page_bytes, 0x08000100)
            upl.update(offset=b, state="new")
            mu.mem_write(d, struct.pack("<Q", pl))
            mu.mem_write(e, struct.pack("<Q", pl + 16))
        elif name == "_ubc_upl_range_needed":
            assert (a, b, c) == (pl, 0, 1)
        elif name in ("_upl_page_present", "_upl_valid_page"):
            assert (a, b) == (pl + 16, 0) and upl["state"] == "new"
            result = int(name == "_upl_page_present")
        elif name == "_vfs_context_current":
            result = ctx
        elif name in ("_current_thread", "_thread_tid", "_set_thread_pagein_error", "_ktriage_record"):
            assert upl["state"] == "aborted"
            if name == "_set_thread_pagein_error":
                assert b == 5
            result = 1
        elif name == "_vnode_put_from_pager":
            assert a == max(live) and upl["state"] in ("committed", "aborted")
            upl.clear()
        elif name in ("_ubc_upl_map", "_ubc_upl_map_range"):
            if users:
                assert (b, c, d) == (upl.get("start", 0), upl.get("size", page_bytes), 3)
                b = e
            assert a == pl and upl["state"] == "new"
            if outcome == "map-failed":
                result = 5
            else:
                mu.mem_write(page, b"\xa5" * upl.get("size", page_bytes))
                mu.mem_write(b, struct.pack("<Q", page))
                upl["state"] = "mapped"
        elif name in ("_ubc_upl_unmap", "_ubc_upl_unmap_range"):
            if users:
                assert (b, c) == (upl.get("start", 0), upl.get("size", page_bytes))
            assert a == pl and upl["state"] == "mapped"
            upl["state"] = "unmapped"
        elif user_file and name == "_ubc_upl_commit_range":
            assert (a, b, c, d) == (pl, upl["start"], upl["size"], 3)
            assert upl["state"] == "unmapped"
            upl["state"] = "committed"
        elif name == "_ubc_upl_commit_range":
            assert (a, b, c, d) == (pl, 0, page_bytes, 3) and upl["state"] == "unmapped"
            pos = upl["offset"]
            data = bytes(mu.mem_read(page, page_bytes))
            assert data == bytes(stream[pos:pos + page_bytes]).ljust(page_bytes, b"\0")
            if outcome == "bad-padding" and pos == offsets[-1]:
                data = data[:-1] + b"\x01"
            cache[pos] = data
            upl["state"] = "committed"
        elif name == "_ubc_upl_abort_range":
            assert (a, b, c, d) == (pl, 0, page_bytes, 12)
            assert (outcome, upl["state"]) in (("map-failed", "new"), ("page-io", "unmapped"))
            if outcome == "page-io":
                assert not any(mu.mem_read(page, page_bytes))
            upl["state"] = "aborted"
        elif name == "_uio_create":
            assert (a, c, d) == (1, 2, 0) and b in cache and not upl and not io.get("allocated")
            io.update(allocated=True, count=0, offset=b)
            mu.mem_write(uio + 24, struct.pack("<QI", b, c))
            result = uio
        elif name == "_uio_addiov":
            assert a == uio and c == page_bytes and io["allocated"] and not io["count"]
            io.update(buf=b, count=c)
        elif name == "_ubc_getobject":
            assert a == max(live) and not b and io["allocated"]
            result = pl + 64
        elif name == "_memory_object_control_uiomove":
            # Run the linked cluster_copy_ubc_data, including the physical
            # segment conversion and residual accounting on a short copy.
            assert (a, b, c, d, e, f, g) == (pl + 64, io["offset"], uio, 0, page_bytes, 0, 1)
            assert integer(uio + 32) == 4
            assert io["count"] == page_bytes and io["allocated"]
            count = page_bytes - 1 if outcome == "cache-short" else page_bytes
            mu.mem_write(io["buf"], cache[io["offset"]][:count])
            io["offset"] += count
            io["count"] -= count
            mu.mem_write(uio + 24, struct.pack("<Q", io["offset"]))
        elif name == "_uio_free":
            assert a == uio and io.pop("allocated") and integer(uio + 32) == 2
        elif name == "_vnode_close":
            assert mounted and (a, b, c) == (max(live), 1, ctx)
            live.clear()
        elif name == "_vnode_mount":
            assert a == ARGS or a in live or (a == parent_vp and a in refs)
            result = secondary if mounted else mp
        elif name == "_vnode_create":
            assert (a, b, word(c), word(c + 40), integer(c + 80)) == (0, 88, secondary if mounted else mp, ops, 3)
            assert not word(c + 24) and not word(c + 72)
            assert word(c + 48) == int(bool(mounted) and not live)
            file = len(live) == {"cache": 5, "dyld": 3, "SpringBoard": 5}.get(user_file, 2)
            assert integer(c + 8) == (1 if file else 2)
            length = cache_size if user_file == "cache" else {"dyld": 922912, "SpringBoard": 112960}.get(user_file, 541600)
            assert word(c + 64) == (length if file else 0)
            vp = scratch + 1024 + 256 * len(live)
            live[vp] = word(c + 32)
            if paging:
                mu.mem_write(vp + 0xd0, struct.pack("<QQ", ops, word(c)))
            mu.mem_write(d, struct.pack("<Q", vp))
        elif name == "_vnode_fsnode":
            result = live[a]
        elif name == "_vfs_context_kernel":
            result = ctx
        elif name == "_vfs_context_iskernel":
            result = int(a == ctx)
        elif name in ("_vfs_context_ucred", "_vfs_context_proc"):
            assert a in (ctx, user_ctx, other_ctx)
            result = cred if name.endswith("ucred") else (proc + 8 if a == other_ctx else proc)
        elif name == "_proc_pid":
            assert a in (proc, proc + 8)
            result = 1 if a == proc else 2
        elif name == "_VNOP_LOOKUP":
            assert a in live and d == ctx and integer(c) == 0
            lookups.append(bytes(mu.mem_read(word(c + 40), integer(c + 48))))
            return dispatch("lookup", (a, b, c, d))
        elif name == "_vn_rdwr":
            assert (a, b, f, g, h) == (0, max(live), 2, 0, cred)
            sp = mu.reg_read(UC_ARM64_REG_SP)
            assert word(sp + 8) == proc
            samples.append((e, d))
            io.update(buf=c, count=d, offset=e, resid=word(sp))
            mu.mem_write(io["resid"], struct.pack("<I", d))
            return dispatch("read", (b, uio, 0, ctx))
        elif name in ("_uio_rw", "_uio_isuserspace", "_uio_resid", "_uio_offset"):
            assert a == uio
            result = {"_uio_isuserspace": int(bool(user_file)), "_uio_resid": io["count"], "_uio_offset": io["offset"]}.get(name, 0)
        elif name == "_uiomove":
            assert c == uio and 0 < b <= io["count"]
            chunk = bytes(mu.mem_read(a, b))
            if mounted and not user_file:
                assert io["offset"] == len(stream) and b <= 512
                stream.extend(chunk)
            mu.mem_write(io["buf"], chunk)
            io["buf"] += b
            io["offset"] += b
            io["count"] -= b
            mu.mem_write(io["resid"], struct.pack("<I", io["count"]))
        elif name == "_vnode_recycle":
            assert a in live
            recycled.append(a)
        elif name == "_vnode_put" and a in refs:
            assert directory.get("done") or (paging and not directory and outcome in ("wrong-parent", "namei-failed"))
            assert refs.pop(0) == a
        elif name == "_vnode_put":
            assert recycled[-1] == a
            released.append(live.pop(a))
        else:
            raise AssertionError(name)
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    if paging:
        maps = (("_ubc_upl_map_range", "_ubc_upl_unmap_range", "_proc_pid") if users else
                ("_ubc_upl_map", "_ubc_upl_unmap"))
        for name in ("_snprintf", "_ubc_getsize", *maps,
                     "_vnode_getalways_from_pager", "_vnode_put_from_pager", "_UBCINFOEXISTS",
                     "_ubc_create_upl_kernel", "_ubc_upl_range_needed", "_upl_page_present",
                     "_upl_valid_page", "_vfs_context_current", "_current_thread", "_thread_tid",
                     "_set_thread_pagein_error", "_ktriage_record",
                     "_ubc_upl_abort_range", "_ubc_upl_commit_range", "_uio_create", "_uio_addiov",
                     "_ubc_getobject", "_memory_object_control_uiomove", "_uio_free"):
            cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])
    if mkdir:
        for name in ("_namei", "_vfs_name", "_vn_authorize_mkdir", "_vn_create",
                     "_vnode_update_identity", "_nameidone"):
            cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])
    if mount:
        cpu.hook_add(UC_HOOK_CODE, hook, "_resume", begin=resume, end=resume)
        for name in ("_kernel_mount", "_vnode_lookup", "_vnode_open", "_vnode_close", "_vfs_statfs",
                     "_vfs_getnewfsid", "_vfs_unmountbyfsid", "_vfs_iskernelmount", "_vfs_flags", "_vflush"):
            cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])
    for name in ("_vnode_mount", "_vnode_create", "_vnode_fsnode", "_vfs_context_kernel",
                 "_vfs_context_iskernel", "_vfs_context_ucred", "_vfs_context_proc", "_VNOP_LOOKUP",
                 "_vn_rdwr", "_uio_rw", "_uio_isuserspace", "_uio_resid", "_uio_offset",
                 "_uiomove", "_vnode_recycle", "_vnode_put"):
        cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])
    first = len(marks)
    call("_jackpotlte_vnode_probe")
    assert not live and not refs and bool(integer(symbols["_a8_nruns"])) == retained
    assert not directory or directory["done"]
    if paging:
        assert not upl and not io.get("allocated")
    if mount:
        assert bool(cpu.mem_read(symbols["_a8_hx_active"], 1)[0]) == retained
    if users:
        assert bool(cpu.mem_read(symbols["_a8_hx_user"], 1)[0]) == retained
    if outcome == "skip":
        assert not lookups and len(marks) == first and not samples
        return
    assert lookups == [b"sbin", b"Launchd", b"launchd"] and len(set(released)) == 3
    if outcome == "bad-range":
        assert samples == [(0, 64), (509, 17)]
        assert [n for n, _ in marks[first:]] == [322, 323, 324, 320, 329, 265], marks
        assert marks[-2] == (329, b"v47 vnode probe FAILED")
    else:
        expected_reads = [(0, 64), (509, 17), (4091, 67), (541581, 64), (541600, 64), (541601, 64)]
        stages = list(range(322, 328))
        if mount:
            failures = {
                "mount-refused": ([330], b"kernel_mount failed"),
                "open-failed": ([330, 331, 332, 337], b"open failed"),
                "bad-stream": ([330, 331, 332, 333, 334, 336, 337], b"full read or EOF failed"),
                "unmount-busy": (list(range(330, 337)), b"unmount failed"),
            }
            if users:
                failures["unmount-busy"] = ([330, 331, 332], b"unmount failed")
            if mkdir:
                stages.append(340)
                if paging and outcome not in ("dev-lookup-failed", "wrong-parent"):
                    stages.append(342)
                    if outcome not in ("namei-failed", "path-exists"):
                        stages.append(343)
                if outcome not in mkdir_errors:
                    stages.append(341)
                failures.update({case: ([], reason) for case, reason in mkdir_errors.items()})
            page_failures = {"map-failed": 344, "page-io": 345, "bad-padding": 346, "cache-short": 344}
            if paging:
                failures.update({case: (list(range(330, 338)), b"UBC page check failed") for case in page_failures})
            passed = b"mounted read and UBC PASS" if paging else b"mounted file read PASS"
            extra, detail = failures.get(outcome, (list(range(330, 338)), passed))
            if retained:
                extra, detail = list(range(330, 337)), b"a8hx ready for PID 1"
            if paging and 335 in extra:
                extra[6:6] = range(344, page_failures.get(outcome, 347) + 1)
                if 347 in extra:
                    assert tuple(cache) == offsets
            stage = 348 if retained else 338 if outcome == "valid" else 339
            if paging and stage == 339:
                errors = {"mount-refused": 1, "open-failed": 13, "unmount-busy": 16,
                          "dev-lookup-failed": 2, "namei-failed": 2, "wrong-parent": 19,
                          "path-exists": 17, "mkdir-denied": 13}
                detail += b" (%d)" % errors.get(outcome, 5)
            assert marks[-2] == (stage, mount + b" " + detail), marks
            assert not pending and bool(mounted) == (retained or outcome == "unmount-busy")
            if 334 in extra:
                expected_reads.extend((pos, 4096) for pos in range(0, 541600, 4096))
                # Compare independently of the driver's CRC32. The damaged
                # stream case flips only bit zero of the first returned byte.
                assert len(stream) == 541600
                if outcome == "bad-stream":
                    stream[0] ^= 1
                assert hashlib.sha256(stream).hexdigest() == (
                    "12370e5ee35bf28ae479b6c4b4455f4f4693ab803e37c5eb3032537c18cac61c")
            else:
                assert not stream
            if 335 in extra:
                expected_reads.append((541600, 64))
            stages += extra + [320, 328, stage, 265]
        else:
            stages += [320, 328, 265]
        assert samples == expected_reads, (len(samples), samples[-4:])
        assert [n for n, _ in marks[first:]] == stages, marks
        assert (328, b"v47 vnode reads PASS") in marks[first:]
    assert (320, b"v46 HFSX four files PASS") in marks[first:]
    assert not integer(symbols["_a8_file_active"]) & 255
    end = len(marks)
    call("_jackpotlte_vnode_probe")
    assert len(marks) == end
    if not retained:
        print(f"{outcome} reached {marks[-2][0]}, released 3 private vnodes and dropped extent map")
        return

    # Drive the linked callbacks again as userspace with a second, denied
    # context. Match the assembled PID 1's read sizes and mapping request.
    def invoke(target, *args):
        stop = ARGS + 1024
        for reg, arg in zip(registers, args):
            cpu.reg_write(reg, arg)
        cpu.reg_write(UC_ARM64_REG_SP, TOP)
        cpu.reg_write(UC_ARM64_REG_LR, stop)
        cpu.emu_start(target, stop, count=5000000)
        assert cpu.reg_read(UC_ARM64_REG_PC) == stop and cpu.reg_read(UC_ARM64_REG_SP) == TOP
        return cpu.reg_read(UC_ARM64_REG_X0) & 0xffffffff

    def op(name, *args):
        target, params = vnop(name, *args)
        return invoke(target, *params)

    def lookup(part):
        cpu.mem_write(cn + 64, part + b"\0")
        cpu.mem_write(cn + 40, struct.pack("<QI", cn + 64, len(part)))
        return op("lookup", vp, out, cn, user_ctx)

    checks = [
        ("launchd", (b"sbin", b"launchd"), IOS16_FILES["/sbin/a8launchd"]),
        ("dyld", (b"usr", b"lib", b"dyld"), IOS16_FILES["/usr/lib/dyld"]),
    ]
    if mount == b"v56":
        from check_jackpotlte_services import SPRING_PATH, SPRING_INFO
        checks.append(("SpringBoard", SPRING_PATH[10:-1].split(b"/"), SPRING_INFO))
    for user_file, parts, (size, digest) in checks:
        assert invoke(vfs["root"], secondary, out, other_ctx) == 6
        assert invoke(vfs["root"], secondary, out, user_ctx) == 0
        vp = word(out)
        assert lookup(b"etc") == 2
        for part in parts:
            assert lookup(part.upper()) == 2
            assert lookup(part) == 0
            vp = word(out)
        assert op("open", vp, 1, other_ctx) == 13
        assert op("open", vp, 2, user_ctx) == 30
        assert op("open", vp, 1, user_ctx) == 0
        assert op("mmap_check", vp, 1, other_ctx) == 13
        for prot in (2, 4, 5):
            assert op("mmap_check", vp, prot, user_ctx) == 13
        assert op("mmap_check", vp, 1, user_ctx) == (0 if user_file == "dyld" else 13)
        content = bytearray()
        io.update(buf=page, count=4096, offset=0, resid=stat + 3000)
        assert op("read", vp, uio, 0, other_ctx) == 22
        assert io["count"] == 4096
        while True:
            io.update(buf=page, count=4096, offset=len(content))
            assert op("read", vp, uio, 0, user_ctx) == 0
            n = 4096 - io["count"]
            assert n == min(size - len(content), 4096)
            if not n:
                break
            content.extend(cpu.mem_read(page, n))
        assert hashlib.sha256(content).hexdigest() == digest
        if user_file == "SpringBoard":
            print("PID 1 mounted SpringBoard, 112960 bytes, SHA-256, EOF and mmap denial OK")
        if user_file == "dyld":
            assert op("mmap", vp, 1, user_ctx) == 0
            # Invalid caller-owned requests must return before touching the UPL.
            for start, off, length in ((1, 0, 4096), (0, 1, 4096), (0, 0, 4095),
                                       (0, 0, 0), (0, 226 * 4096, 4096), (0, 0, 1052672)):
                assert op("pagein", vp, pl, start, off, length, 2, ctx) == 5 and not upl
            # Alternate caller-owned and pager-owned commits. Return the
            # mapped subrange address as ubc_upl_map_range does in XNU.
            end = (size + page_bytes - 1) & -page_bytes
            for pos in range(0, end, 65536):
                length = min(end - pos, 65536)
                start = page_bytes if pos else 0
                flags_in = 2 if (pos // 65536) % 2 else 0
                upl.update(state="new", size=length, start=start)
                assert op("pagein", vp, pl, start, pos, length, flags_in, ctx) == 0
                assert upl["state"] == ("unmapped" if flags_in else "committed")
                assert cpu.mem_read(page, length) == content[pos:pos + length].ljust(length, b"\0")
                upl.clear()
        assert op("close", vp, 1, user_ctx) == 0
        live.clear()
    print("348 retained, PID 1 launchd and dyld, permissions, clustered dyld page-ins and EOF OK")

    if mount not in (b"v52", b"v53", b"v54", b"v55", b"v56"):
        return

    # Exercise every runtime path against p25. Compare both callbacks to
    # the linked reader on the independent, flat PC image, including the
    # nonzero offsets used by PID 1 and the four longer filenames.
    import zlib
    assert len(cache_pages) == 43
    user_file = "cache"
    nodes = {}
    requests = list(enumerate(cache_pages))
    if mount in (b"v53", b"v54", b"v55", b"v56"):
        assert len(cache_pages.libraries) == 11
        requests.extend((i, (*cache_pages[i][:2], samples))
                        for i, samples in cache_pages.libraries.items())
    if mount in (b"v54", b"v55", b"v56"):
        # Repeat both sets of VM faults without VNOP_READ after VNOP_CLOSE.
        requests.extend((i, (path, size, {p: chunk for p, chunk in samples.items() if len(chunk) == 4096}))
                        for i, (path, size, samples) in enumerate(cache_pages))
        segments = {}
        for i, pos in cache_pages.edges:
            segments.setdefault(i, {})[pos] = cache_pages.windows[i, pos]
        assert len(segments) == 14
        requests.extend((i, (*cache_pages[i][:2], pages)) for i, pages in segments.items())
    crc, checks = 0, 0
    for ordinal, (member, (path, cache_size, pages)) in enumerate(requests):
        assert not live and path.startswith(b"/dev/a8hx/System/")
        assert invoke(vfs["root"], secondary, out, user_ctx) == 0
        vp = word(out)
        parts = path.removeprefix(b"/dev/a8hx/").split(b"/")
        for part in parts[:-1]:
            assert lookup(part.lower() if part[0] < 97 else part.upper()) == 2
            assert lookup(part) == 0
            vp = word(out)
        if not nodes and system_link:
            assert op("open", vp, 1, other_ctx) == 13
            for mode in (2, 3, 0x401):
                assert op("open", vp, mode, user_ctx) == 30
            assert op("open", vp, 1, user_ctx) == 0
            assert marks[-1] == (498, b"v62 dyld cache directory opened")
            assert op("mmap_check", vp, 1, user_ctx) == 13
            assert op("close", vp, 1, user_ctx) == 0
        if not nodes:
            for bad in (b".00", b".27", b".41", b".28", b".42", b".43", b".1", b".01a",
                        b".01.dylddata", b".27.dyldlinkedit", b".symbols", b".42.dyldlinkeditX"):
                assert lookup(parts[-1] + bad) == 2
        assert lookup(parts[-1]) == 0
        vp = word(out)
        entry = live[vp]
        if ordinal < 43:
            assert integer(entry) and integer(entry) not in nodes.values()
            nodes[member] = integer(entry)
        else:
            assert nodes[member] == integer(entry)
        assert op("open", vp, 1, other_ctx) == 13
        assert op("open", vp, 2, user_ctx) == 30
        assert op("open", vp, 1, user_ctx) == 0
        assert op("mmap_check", vp, 1, other_ctx) == 13
        for prot in (0, 2, 4, 5):
            assert op("mmap_check", vp, prot, user_ctx) == 13
        assert op("mmap_check", vp, 1, user_ctx) == 0
        if system_link and ordinal == 0:
            assert marks[-1] == (499, b"v62 main cache opened")
            io.update(buf=page, count=16385, offset=0, resid=stat + 3000)
            assert op("read", vp, uio, 0, user_ctx) == 22 and io["count"] == 16385
            io.update(count=16384)
            assert op("read", vp, uio, 0, other_ctx) == 22 and io["count"] == 16384
            assert op("read", vp, uio, 0, user_ctx) == 0 and io["count"] == 0
            assert cpu.mem_read(page, 16384) == cache_pages.windows[0, 0]
            assert marks[-1] == (500, b"v62 main cache header 16K read")
            print("Linked PID 1 directory open and exact 16 KiB main cache header passed")
        post_close = ordinal >= 54
        if post_close:
            assert op("close", vp, 1, user_ctx) == 0
        for pos, block in pages.items():
            if not post_close:
                io.update(buf=page, count=len(block), offset=pos, resid=stat + 3000)
                assert op("read", vp, uio, 0, user_ctx) == 0 and io["count"] == 0
                assert cpu.mem_read(page, len(block)) == block, (path, pos)
            if len(block) == 2352:
                assert pos == 0x2a7f0 and zlib.crc32(block) == 0xf588d14b
                continue
            assert len(block) == (16384 if ordinal >= 97 else 4096)
            size = 16384 if mount in (b"v53", b"v54", b"v55", b"v56") else 4096
            base = pos & -size
            expected = cache_pages.windows[member, base] if size == 16384 else block
            upl.update(state="new", size=size, start=0)
            assert op("pagein", vp, pl, 0, base, size, 0, ctx) == 0
            assert upl["state"] == "committed" and cpu.mem_read(page, size) == expected
            assert cpu.mem_read(page + pos - base, len(block)) == block
            upl.clear()
            crc = zlib.crc32(block, crc)
            checks += 1
        if not post_close:
            io.update(buf=page, count=1, offset=cache_size)
            assert op("read", vp, uio, 0, user_ctx) == 0 and io["count"] == 1
            assert op("pagein", vp, pl, 0, cache_size, 4096, 2, ctx) == 5 and not upl
            assert op("close", vp, 1, user_ctx) == 0
        live.clear()
        if ordinal == 53:
            assert checks == 38 and crc == 0x93383ee4
            crc, checks = 0, 0
        if ordinal in (42, 96):
            assert len(nodes) == 43 and checks == 102 and crc == 0x0551508c
            crc, checks = 0, 0
    if mount in (b"v54", b"v55", b"v56"):
        assert checks == 119 and crc == 0xa8016026
        print("Post-close page-ins passed 102 range edges and 119 segment windows")
    reads = 140 if mount in (b"v53", b"v54", b"v55", b"v56") else 102
    print(f"{mount.decode()} linked cache VFS passed 43 inodes, {reads} reads and "
          f"{size // 1024} KiB page-ins, EOF and access controls")
