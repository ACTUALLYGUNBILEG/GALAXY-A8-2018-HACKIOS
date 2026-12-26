"""Exercise the linked v47 through v49 filesystem callbacks with simulated XNU services.

Use the same ARM64 machine and sampled p25 device as the catalog test.
No host mount or phone write occurs. The simulator substitutes the kernel's
vnode allocation, namei, mount management, dispatch, context and uio.
"""
import hashlib
import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                                 UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5,
                                 UC_ARM64_REG_X6, UC_ARM64_REG_X7, UC_ARM64_REG_SP,
                                 UC_ARM64_REG_PC, UC_ARM64_REG_LR)
from check_jackpotlte_console import ARGS, SLIDE


def check_vnodes(cpu, symbols, call, marks, outcome, *, mount=False):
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
    for i in range(10):
        key, fn = struct.unpack("<QQ", cpu.mem_read(table + i * 16, 16))
        if not key:
            break
        entries[key - SLIDE] = fn - SLIDE
    expected = dict(default="vn_default_error", lookup="a8_hx_vlookup", read="a8_hx_vread",
                    inactive="nop_inactive", fsync="nop_fsync", reclaim="a8_hx_reclaim")
    if mount:
        expected.update(open="a8_hx_vopen", close="nop_close", getattr="a8_hx_vgetattr")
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

    def service(name, a, b, c, d, e, f, g, h):
        nonlocal flags
        if name == "_kernel_mount":
            assert not live and len(released) == 3 and not mounted
            if mount == b"v49":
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
        if outcome == "open-failed":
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
        if name == "_namei":
            assert not live and len(released) == 3 and not directory and marks[-1][0] == 340
            assert string(word(a)) == b"/dev/a8hx" and integer(a + 8) == 2
            comp = a + 336
            assert (integer(comp), integer(comp + 4), word(comp + 8), word(comp + 16)) == (
                1, 0x80008, ctx, a)  # CREATE, WILLBEDIR | LOCKPARENT
            if outcome == "namei-failed":
                result = 2
            else:
                existing = child_vp if outcome == "path-exists" else 0
                mu.mem_write(a + 40, struct.pack("<QQ", existing, parent_vp))
                mu.mem_write(comp + 40, struct.pack("<QII", word(a) + 5, 4, 123))
                refs.extend([child_vp, parent_vp] if existing else [parent_vp])
                directory.update(nd=a, done=False, ready=False)
        elif name == "_vfs_name":
            assert a == mp and refs == [parent_vp]
            mu.mem_write(b, b"mockfs\0" if outcome == "wrong-parent" else b"devfs\0")
        elif name == "_vn_authorize_mkdir":
            assert refs == [parent_vp] and not directory["done"]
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
            assert refs == [child_vp, parent_vp] and not directory["done"]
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
            file = len(live) == 2
            assert integer(c + 8) == (1 if file else 2)
            assert word(c + 64) == (541600 if file else 0)
            vp = scratch + 1024 + 256 * len(live)
            live[vp] = word(c + 32)
            mu.mem_write(d, struct.pack("<Q", vp))
        elif name == "_vnode_fsnode":
            result = live[a]
        elif name == "_vfs_context_kernel":
            result = ctx
        elif name == "_vfs_context_iskernel":
            result = int(a == ctx)
        elif name in ("_vfs_context_ucred", "_vfs_context_proc"):
            assert a == ctx
            result = cred if name.endswith("ucred") else proc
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
            result = {"_uio_resid": io["count"], "_uio_offset": io["offset"]}.get(name, 0)
        elif name == "_uiomove":
            assert c == uio and 0 < b <= io["count"]
            chunk = bytes(mu.mem_read(a, b))
            if mounted:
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
            assert directory["done"] and refs.pop(0) == a
        elif name == "_vnode_put":
            assert recycled[-1] == a
            released.append(live.pop(a))
        else:
            raise AssertionError(name)
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    if mount == b"v49":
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
    assert not live and not refs and integer(symbols["_a8_nruns"]) == 0
    assert not directory or directory["done"]
    if mount:
        assert not cpu.mem_read(symbols["_a8_hx_active"], 1)[0]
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
            if mount == b"v49":
                stages += [340] if outcome in mkdir_errors else [340, 341]
                failures.update({case: ([], reason) for case, reason in mkdir_errors.items()})
            extra, detail = failures.get(outcome, (list(range(330, 338)), b"mounted file read PASS"))
            stage = 338 if outcome == "valid" else 339
            assert marks[-2] == (stage, mount + b" " + detail), marks
            assert not pending and bool(mounted) == (outcome == "unmount-busy")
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
    print(f"{outcome} reached {marks[-2][0]}, released 3 private vnodes and dropped extent map")
