"""Exercise the linked v47 lookup and read operations with simulated XNU services.

Use the same ARM64 machine and sampled p25 device as the catalog test.
No host mount or phone write occurs. The simulator substitutes the kernel's
vnode allocation, dispatch, VFS context, uio and reference management.
"""
import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                                 UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5,
                                 UC_ARM64_REG_X6, UC_ARM64_REG_X7, UC_ARM64_REG_SP,
                                 UC_ARM64_REG_PC, UC_ARM64_REG_LR)
from check_jackpotlte_console import ARGS, SLIDE


def check_vnodes(cpu, symbols, call, marks, outcome):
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
    for i in range(7):
        key, fn = struct.unpack("<QQ", cpu.mem_read(table + i * 16, 16))
        if not key:
            break
        entries[key - SLIDE] = fn - SLIDE
    assert entries == {symbols["_vnop_" + key + "_desc"]: symbols["_" + name]
                       for key, name in (("default", "vn_default_error"), ("lookup", "a8_hx_vlookup"),
                                         ("read", "a8_hx_vread"), ("inactive", "nop_inactive"),
                                         ("fsync", "nop_fsync"), ("reclaim", "a8_hx_reclaim"))}
    cpu.mem_write(vector, struct.pack("<Q", ops))

    def dispatch(op, args):
        key = symbols["_vnop_" + op + "_desc"]
        cpu.mem_write(scratch, struct.pack("<5Q", key, *args))
        cpu.reg_write(UC_ARM64_REG_X0, scratch)
        cpu.reg_write(UC_ARM64_REG_PC, entries[key])

    def hook(mu, addr, size, name):
        a, b, c, d, e, f, g, h = (mu.reg_read(reg) for reg in registers)
        result = 0
        if name == "_vnode_mount":
            assert a == ARGS or a in live
            result = mp
        elif name == "_vnode_create":
            assert (a, b, word(c), word(c + 40), integer(c + 80)) == (0, 88, mp, ops, 3)
            assert not any(word(c + k) for k in (24, 48, 72))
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
            mu.mem_write(io["buf"], bytes(mu.mem_read(a, b)))
            mu.mem_write(io["resid"], struct.pack("<I", io["count"] - b))
        elif name == "_vnode_recycle":
            assert a in live
            recycled.append(a)
        elif name == "_vnode_put":
            assert recycled[-1] == a
            released.append(live.pop(a))
        else:
            raise AssertionError(name)
        mu.reg_write(UC_ARM64_REG_X0, result)
        mu.reg_write(UC_ARM64_REG_PC, mu.reg_read(UC_ARM64_REG_LR))

    for name in ("_vnode_mount", "_vnode_create", "_vnode_fsnode", "_vfs_context_kernel",
                 "_vfs_context_iskernel", "_vfs_context_ucred", "_vfs_context_proc", "_VNOP_LOOKUP",
                 "_vn_rdwr", "_uio_rw", "_uio_isuserspace", "_uio_resid", "_uio_offset",
                 "_uiomove", "_vnode_recycle", "_vnode_put"):
        cpu.hook_add(UC_HOOK_CODE, hook, name, begin=symbols[name], end=symbols[name])
    first = len(marks)
    call("_jackpotlte_vnode_probe")
    assert not live and integer(symbols["_a8_nruns"]) == 0
    if outcome == "skip":
        assert not lookups and len(marks) == first and not samples
        return
    assert lookups == [b"sbin", b"Launchd", b"launchd"] and len(set(released)) == 3
    if outcome == "bad-range":
        assert samples == [(0, 64), (509, 17)]
        assert [n for n, _ in marks[first:]] == [322, 323, 324, 320, 329, 265], marks
        assert marks[-2] == (329, b"v47 vnode probe FAILED")
    else:
        assert samples == [(0, 64), (509, 17), (4091, 67), (541581, 64), (541600, 64), (541601, 64)]
        assert [n for n, _ in marks[first:]] == [322, 323, 324, 325, 326, 327, 320, 328, 265], marks
        assert marks[-2] == (328, b"v47 vnode reads PASS")
    assert marks[-3] == (320, b"v46 HFSX four files PASS")
    assert not integer(symbols["_a8_file_active"]) & 255
    end = len(marks)
    call("_jackpotlte_vnode_probe")
    assert len(marks) == end
    print(f"v47 {outcome} reached {marks[-2][0]}, released 3 vnodes and dropped extent map")
