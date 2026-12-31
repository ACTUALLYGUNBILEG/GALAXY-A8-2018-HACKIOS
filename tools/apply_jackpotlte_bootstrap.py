#!/usr/bin/env python3
"""Apply A530N framebuffer, DECON, persistent-alias, and boot-stage patches."""

import argparse
from pathlib import Path


def patch(tree: Path, rel: str, edits: list[tuple[str, str]]) -> None:
    path = tree / rel
    if not path.is_file():
        raise SystemExit(f"missing XNU source: {path}")
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    original = text
    for old, new in edits:
        count = text.count(old)
        if text.count(new) == 1:
            continue
        if count == 1:
            text = text.replace(old, new, 1)
        else:
            raise SystemExit(
                f"{path}: expected one patch anchor, found {count}: {old[:100]!r}"
            )
    if text != original:
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"updated {rel}")
    else:
        print(f"already patched {rel}")


def add_display(tree: Path) -> None:
    for name, directory in (("A8Display.cpp", "iokit/Kernel/arm"),
                            ("A8Display.h", "iokit/Kernel/arm"),
                            ("jackpotlte_surface.h", "iokit/Kernel/arm"),
                            ("jackpotlte_scanout.h", "osfmk/arm64")):
        source = Path(__file__).with_name(name).read_text(encoding="utf-8")
        dest = tree / directory / name
        if dest.exists() and dest.read_text(encoding="utf-8") != source:
            raise SystemExit(f"{dest}: refusing to replace different source")
        dest.write_text(source, encoding="utf-8", newline="\n")

    def insert(rel, anchor, block, *, before=False):
        patch(tree, rel, [(anchor, block + "\n" + anchor if before else anchor + "\n" + block)])

    insert("iokit/conf/files.arm64",
           "iokit/Kernel/arm/SweetCPU.cpp                                    optional iokitcpp",
           "iokit/Kernel/arm/A8Display.cpp                                   optional iokitcpp")
    insert("iokit/KernelConfigTables.cpp", '    "("', """#if defined(ARM64_BOARD_CONFIG_A5XELTE)
    "   {"
    "     'IOClass'         = A8Display;"
    "     'IOProviderClass' = IOPlatformDevice;"
    "     'IONameMatch'     = 'samsung,jackpotlte-display';"
    "   },"
#endif""")
    insert("iokit/Kernel/arm/SweetPlatformExpert.cpp",
           "\tcreateNubs(this, IODTFindMatchingEntries(root, kIODTExclusive, excludeList()));",
           """#if defined(A5XELTE)
	/* Only expose disp0. GIC and watchdog remain platform-owned. */
	IORegistryEntry *armio = root->childFromPath("arm-io", gIODTPlane);
	if (armio != NULL) {
		createNubs(this, IODTFindMatchingEntries(armio, 0, "('disp0')"));
		armio->release();
	}
#endif""")
    insert("osfmk/arm64/sweet_early.h",
           "void sweet_early_relocate(uint64_t framebuffer_base, uint64_t decon_base);",
           """#if defined(A5XELTE)
unsigned int a8_display_status(void);
int a8_display_match(void);
unsigned int a8_surface_check(void);
int a8_scanout_frame(uint32_t *, uint64_t, uint32_t, int);
int a8_scanout_present(const uint32_t *, uint64_t, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t);
int a8_scanout_last_row(uint32_t *, uint32_t, int);
#endif""")
    insert("osfmk/arm64/sweet_early.c", "static void\na5_clear_row(void)",
           """#include "jackpotlte_scanout.h"

/* Never use the bootstrap identity mappings from an IOKit client. */
static int
a8_scanout_ready(void)
{
	return a5_active && !a5_panicking && a5_fb && a5_decon &&
	       (uintptr_t)a5_fb != A5_FB_PHYS && (uintptr_t)a5_decon != 0x14860000u;
}

int
a8_scanout_present(const uint32_t *pixels, uint64_t length, uint32_t stride,
    uint32_t x, uint32_t y, uint32_t width, uint32_t height)
{
	if (!a8_scanout_ready() || !a8_copy_rect(a5_fb, pixels, length,
	    stride, x, y, width, height)) {
		return 0;
	}
	__asm__ volatile("dsb sy" ::: "memory");
	a5_decon_flush();
	return 1;
}

int
a8_scanout_frame(uint32_t *pixels, uint64_t length, uint32_t stride, int compare)
{
	return a8_scanout_ready() && a8_frame_readback(a5_fb, pixels, length, stride, compare);
}

int
a8_scanout_last_row(uint32_t *pixels, uint32_t length, int compare)
{
	if (!a8_scanout_ready() || !pixels || ((uintptr_t)pixels & 3u) ||
	    length != A5_FB_WIDTH * sizeof(uint32_t)) {
		return 0;
	}
	const volatile uint32_t *row = a5_fb + (A5_FB_HEIGHT - 1u) * A5_STRIDE;
	for (uint32_t i = 0; i < A5_FB_WIDTH; i++) {
		if (compare) {
			if (pixels[i] != row[i]) {
				return 0;
			}
		} else {
			pixels[i] = row[i];
		}
	}
	return 1;
}
""", before=True)


def add_pair(tree):
    """Optional private md0 with a two-file control or indexed startup tree."""
    base = "bsd/miscfs/mockfs/"
    for name in ("jackpotlte_startup.h", "jackpotlte_startup_mount.h", "jackpotlte_startup_vnops.h"):
        (tree / base / name).write_text(Path(__file__).with_name(name).read_text(encoding="utf-8"),
                                       encoding="utf-8", newline="\n")
    patch(tree, base + "mockfs.h", [
        ("typedef struct mockfs_mount * mockfs_mount_t;", """typedef struct mockfs_mount * mockfs_mount_t;

#define A8_LOCAL_COUNT 652u
#define A8_CACHE_DIR (A8_LOCAL_COUNT + 1)
#define A8_STARTUP_COUNT (A8_CACHE_DIR + 43)
struct a8_cache_record {
	char name[80];
	uint8_t fork[80];
	uint32_t first, size;
};
_Static_assert(sizeof(struct a8_cache_record) == 168, "cache record size");
#define A8_STARTUP 2u
struct a8_startup {
	struct mockfs_mount common;
	const uint8_t *disk;
	struct a8_file_table *index;
	struct a8_cache_record *records;
	mockfs_fsnode_t nodes[A8_STARTUP_COUNT + 1];
};"""),
    ])
    patch(tree, base + "mockfs_fsnode.h", [
        ("\tMOCKFS_FILE\n};", """\tMOCKFS_FILE,
	MOCKFS_SBIN, MOCKFS_USR, MOCKFS_LIB, MOCKFS_DYLD, MOCKFS_SYSTEM
};
#define A8_SYSTEM_LINK "/dev/a8hx/System"

/* Logical sizes are the original arm64 Mach-O lengths. Each extent
 * includes its own zero tail to the next user page. */
#define A8_INIT_SIZE 541600U
#define A8_DYLD_SIZE 922912U
#define A8_DYLD_OFF  557056U
#define A8_PAIR_SIZE 1490944U"""),
        ("\tmount_t                mnt;", "\tuint8_t                pair;\n\tuint16_t               startup_id;\n\tmount_t                mnt;"),
        ("\tstruct mockfs_fsnode * child_b; /* TEMPORARY */",
         "\tstruct mockfs_fsnode * child_b; /* TEMPORARY */\n\tstruct mockfs_fsnode * child_c;\n\tstruct mockfs_fsnode * child_d;"),
    ])
    patch(tree, base + "mockfs_fsnode.c", [
        ("case MOCKFS_DEV:\n\t\tbreak;", """case MOCKFS_DEV:
	case MOCKFS_SBIN:
	case MOCKFS_USR:
	case MOCKFS_LIB:
		break;
	case MOCKFS_SYSTEM:
		new_size = sizeof(A8_SYSTEM_LINK) - 1;
		break;
	case MOCKFS_DYLD:
		new_size = A8_DYLD_SIZE;
		break;"""),
        ("if (!fsnp || (((mockfs_mount_t)fsnp->mnt->mnt_data)->mockfs_root == fsnp))",
         "if (!fsnp || (fsnp->mnt->mnt_data && ((mockfs_mount_t)fsnp->mnt->mnt_data)->mockfs_root == fsnp))"),
        ("\tif (fsnp->parent) {", """\tif (fsnp->child_d && (rvalue = mockfs_fsnode_destroy(fsnp->child_d))) {
		return rvalue;
	}
	if (fsnp->child_c && (rvalue = mockfs_fsnode_destroy(fsnp->child_c))) {
		return rvalue;
	}
	if (fsnp->parent) {"""),
        ("\t\tparent->child_b = child;", """\t\tparent->child_b = child;
		child->parent = parent;
	} else if (!parent->child_c) {
		parent->child_c = child;
		child->parent = parent;
	} else if (!parent->child_d) {
		parent->child_d = child;"""),
        ("\t\tparent->child_b = NULL;", """\t\tparent->child_b = NULL;
		fsnp->parent = NULL;
	} else if (parent->child_c == fsnp) {
		parent->child_c = NULL;
		fsnp->parent = NULL;
	} else if (parent->child_d == fsnp) {
		parent->child_d = NULL;"""),
        ("\t\t*child = parent->child_b;", """\t\t*child = parent->child_b;
	} else if (parent->child_c && parent->child_c->type == type) {
		*child = parent->child_c;
	} else if (parent->child_d && parent->child_d->type == type) {
		*child = parent->child_d;"""),
        ("(fsnp->type == MOCKFS_FILE) ? VREG : VDIR;",
         "(fsnp->type == MOCKFS_FILE || fsnp->type == MOCKFS_DYLD) ? VREG : (fsnp->type == MOCKFS_SYSTEM ? VLNK : VDIR);"),
    ])
    patch(tree, base + "mockfs_vfsops.c", [
        ("#include <mach-o/fat.h>", """#include <mach-o/fat.h>
#include <arm64/sweet_early.h>
#include <pexpert/pexpert.h>"""),
        ("struct vfsops mockfs_vfsops = {", """/* Report only the storage this mount actually owns. The backing
 * device is allocated in 4 KiB pages, with 16 KiB-aligned extents.
 * No block or node in the fixed tree is available for allocation. */
static int
a8_pair_stats(mount_t mp, struct vfs_attr *va, __unused vfs_context_t ctx)
{
	mockfs_mount_t data = (mockfs_mount_t)mp->mnt_data;
	if (!data || !data->mockfs_root || !data->mockfs_root->pair) {
		return ENOTSUP;
	}
	VFSATTR_RETURN(va, f_bsize, 4096);
	VFSATTR_RETURN(va, f_iosize, 16384);
	VFSATTR_RETURN(va, f_blocks, data->mockfs_memdev_size);
	VFSATTR_RETURN(va, f_bused, data->mockfs_memdev_size);
	VFSATTR_RETURN(va, f_bfree, 0);
	VFSATTR_RETURN(va, f_bavail, 0);
	VFSATTR_RETURN(va, f_files, data->mockfs_root->pair == A8_STARTUP ? A8_STARTUP_COUNT + 1 : MOCKFS_SYSTEM + 1);
	if (data->mockfs_root->pair == A8_STARTUP && VFSATTR_IS_ACTIVE(va, f_capabilities)) {
		vol_capabilities_attr_t caps = { 0 };
		caps.valid[VOL_CAPABILITIES_FORMAT] = VOL_CAP_FMT_PATH_FROM_ID;
		caps.capabilities[VOL_CAPABILITIES_FORMAT] = VOL_CAP_FMT_PATH_FROM_ID;
		VFSATTR_RETURN(va, f_capabilities, caps);
	}
	VFSATTR_RETURN(va, f_ffree, 0);
	VFSATTR_RETURN(va, f_fssubtype, 0);
	return 0;
}

struct vfsops mockfs_vfsops = {
	.vfs_vget = a8_startup_vget,
	.vfs_getattr = a8_pair_stats,"""),
        ("int\nmockfs_mountroot(mount_t mp,", """static int
a8_pair_header(vnode_t vp, uint32_t offset, uint32_t kind)
{
	buf_t bp = NULL;
	struct mach_header_64 h;
	int error;
	if (vp->v_specsize != DEV_BSIZE && vp->v_specsize != 4096) {
		return EINVAL;
	}
	error = (int)buf_meta_bread(vp, offset / vp->v_specsize, DEV_BSIZE, NOCRED, &bp);
	if (!error) {
		memcpy(&h, (const void *)buf_dataptr(bp), sizeof(h));
		if (h.magic != MH_MAGIC_64 || h.cputype != CPU_TYPE_ARM64 ||
		    h.cpusubtype != 0 || h.filetype != kind) {
			error = EINVAL;
		}
	}
	if (bp) {
		buf_markinvalid(bp);
		buf_brelse(bp);
	}
	return error;
}

#include "jackpotlte_startup.h"
#include "jackpotlte_startup_mount.h"

/* Validate the virtual memory device and both Mach-O headers first. */
static int
a8_pair_mount(mount_t mp, vnode_t vp)
{
	dk_memdev_info_t info = { 0 };
	mockfs_fsnode_t nodes[MOCKFS_SYSTEM + 1] = { 0 };
	static const uint8_t parent[] = {
		[MOCKFS_DEV] = MOCKFS_ROOT, [MOCKFS_SBIN] = MOCKFS_ROOT,
		[MOCKFS_USR] = MOCKFS_ROOT, [MOCKFS_LIB] = MOCKFS_USR,
		[MOCKFS_FILE] = MOCKFS_SBIN, [MOCKFS_DYLD] = MOCKFS_LIB,
		[MOCKFS_SYSTEM] = MOCKFS_ROOT
	};
	int error = VNOP_IOCTL(vp, DKIOCGETMEMDEVINFO, (caddr_t)&info, 0, NULL);
	if (error || !info.mi_mdev || info.mi_phys || vp != mp->mnt_devvp ||
	    (info.mi_size != (A8_PAIR_SIZE >> 12) && info.mi_size != (A8_DISK_MAPPED >> 12)) ||
	    vp->v_specdevsize != ((uint64_t)info.mi_size << 12)) {
		return EINVAL;
	}
	error = a8_pair_header(vp, 0, MH_EXECUTE);
	if (!error) {
		error = a8_pair_header(vp, A8_DYLD_OFF, MH_DYLINKER);
	}
	if (error) {
		return error;
	}
	if (info.mi_size == (A8_DISK_MAPPED >> 12)) {
		return a8_startup_mount(mp, vp, &info);
	}
	mockfs_mount_t data = kalloc_type(struct mockfs_mount, Z_WAITOK | Z_ZERO | Z_NOFAIL);
	data->mockfs_memdev_base = info.mi_base;
	data->mockfs_memdev_size = info.mi_size;
	for (unsigned i = 0; i <= MOCKFS_SYSTEM; ++i) {
		error = mockfs_fsnode_create(mp, (uint8_t)i, &nodes[i]);
		if (error) {
			goto failed;
		}
		nodes[i]->pair = 1;
	}
	nodes[MOCKFS_FILE]->size = A8_INIT_SIZE;
	for (unsigned i = 1; i <= MOCKFS_SYSTEM; ++i) {
		error = mockfs_fsnode_adopt(nodes[parent[i]], nodes[i]);
		if (error) {
			goto failed;
		}
	}
	lck_mtx_init(&data->mockfs_mnt_mtx, &mockfs_mtx_grp, LCK_ATTR_NULL);
	data->mockfs_root = nodes[MOCKFS_ROOT];
	mp->mnt_data = (typeof(mp->mnt_data))data;
	sweet_early_mark(490, "v60 md0 launchd and dyld ready");
	return 0;
failed:
	/* No live vnodes until publication. Detach children before freeing. */
	for (unsigned i = 1; i <= MOCKFS_SYSTEM; ++i) {
		if (nodes[i] && nodes[i]->parent) {
			mockfs_fsnode_orphan(nodes[i]);
		}
	}
	for (unsigned i = 0; i <= MOCKFS_SYSTEM; ++i) {
		if (nodes[i]) {
			mockfs_fsnode_destroy(nodes[i]);
		}
	}
	kfree_type(struct mockfs_mount, data);
	return error;
}

int
mockfs_mountroot(mount_t mp,"""),
        ("\tif ((rvalue = mockfs_check_macho(rvp))) {", """\tint a8pair = 0;
	if (PE_parse_boot_argn("a8pair", &a8pair, sizeof(a8pair))) {
		rvalue = a8pair == 1 ? a8_pair_mount(mp, rvp) : EINVAL;
		if (rvalue) {
			sweet_early_mark(491, "v60 rejected md0 pair");
		}
		return rvalue;
	}
	if ((rvalue = mockfs_check_macho(rvp))) {"""),
        ("\trvalue = mockfs_fsnode_destroy(root_fsnode);", """\tif (root_fsnode->pair == A8_STARTUP) {
		lck_mtx_destroy(&mockfs_mnt->mockfs_mnt_mtx, &mockfs_mtx_grp);
		a8_startup_free((struct a8_startup *)mockfs_mnt);
		mp->mnt_data = NULL;
		return 0;
	}
	rvalue = mockfs_fsnode_destroy(root_fsnode);"""),
    ])
    patch(tree, base + "mockfs_vnops.c", [
        ("#include <sys/ubc.h>", "#include <sys/ubc.h>\n#include <sys/fcntl.h>\n#include <sys/uio.h>"),
        ("#include <kern/debug.h>", """#include <kern/debug.h>
#include "jackpotlte_startup.h"
#include "jackpotlte_startup_vnops.h\""""),
        ("(VOPFUNC) err_mmap },", """(VOPFUNC) nop_mmap },
	{ .opve_op = &vnop_mmap_check_desc, .opve_impl = (VOPFUNC) a8_startup_mmap_check },"""),
        ("(VOPFUNC) err_readdir }", "(VOPFUNC) a8_startup_readdir }"),
        ("\tbzero(vap, sizeof(*vap));", """\tif (fsnode->pair == A8_STARTUP) {
		return a8_startup_getattr(fsnode, vap);
	}
	bzero(vap, sizeof(*vap));"""),
        ("\t\trvalue = cluster_read(vp,", """\t\tif (fsnode->pair == A8_STARTUP &&
		    (fsnode->startup_id > A8_CACHE_DIR || !(a8_startup_entry(fsnode)->mode & 0111))) {
			return a8_startup_read(fsnode, ap->a_uio);
		}
		rvalue = cluster_read(vp,"""),
        ("\treturn cluster_pagein(ap->a_vp,", """\tif (fsnode->pair == A8_STARTUP &&
	    (fsnode->startup_id > A8_CACHE_DIR || fsnode->type != MOCKFS_FILE || !(a8_startup_entry(fsnode)->mode & 0111))) {
		return a8_startup_pagein(fsnode, ap);
	}
	return cluster_pagein(ap->a_vp,"""),
        ("\ttarget_fsnode = NULL;\n", """\ttarget_fsnode = NULL;

	if (fsnode->pair == A8_STARTUP) {
		return a8_startup_lookup(fsnode, cnp, vpp);
	}
	if (fsnode->pair) {
		static const char *const names[] = {
			[MOCKFS_DEV] = "dev", [MOCKFS_SBIN] = "sbin", [MOCKFS_USR] = "usr",
			[MOCKFS_LIB] = "lib", [MOCKFS_FILE] = "launchd", [MOCKFS_DYLD] = "dyld",
			[MOCKFS_SYSTEM] = "System"
		};
		*vpp = NULL;
		if (op != LOOKUP) {
			return EROFS;
		}
		for (unsigned i = 1; i <= MOCKFS_SYSTEM; ++i) {
			size_t len = strlen(names[i]);
			if ((size_t)cnp->cn_namelen == len && !memcmp(cnp->cn_nameptr, names[i], len) &&
			    !mockfs_fsnode_child_by_type(fsnode, (uint8_t)i, &target_fsnode)) {
				return mockfs_fsnode_vnode(target_fsnode, vpp);
			}
		}
		return ENOENT;
	}
"""),
        ("VATTR_RETURN(vap, va_mode, VREAD | VWRITE | VEXEC);",
         "VATTR_RETURN(vap, va_mode, fsnode->pair ? 0555 : (VREAD | VWRITE | VEXEC));"),
        ("\tblksize = vp->v_mount->mnt_devblocksize;", """\tblksize = vp->v_mount->mnt_devblocksize;
	if (fsnode->pair) {
		uint64_t start = fsnode->type == MOCKFS_DYLD ? A8_DYLD_OFF : 0;
		uint64_t capacity = start ? A8_PAIR_SIZE - A8_DYLD_OFF : A8_DYLD_OFF;
		if (ap->a_flags & VNODE_WRITE) {
			return EROFS;
		}
		if (vp->v_type != VREG || (fsnode->type != MOCKFS_FILE && fsnode->type != MOCKFS_DYLD) ||
		    (blksize != DEV_BSIZE && blksize != 4096) || foffset < 0 ||
		    (uint64_t)foffset >= fsnode->size || foffset % blksize || !bpn || !run) {
			return EINVAL;
		}
		if (fsnode->pair == A8_STARTUP) {
			const struct a8_file_entry *e = a8_startup_entry(fsnode);
			if (!e || fsnode->startup_id > A8_CACHE_DIR || !(e->mode & 0111)) {
				return ENOTSUP;
			}
			start = e->offset;
			capacity = a8_files_extent(a8_startup_data(fsnode)->index, e);
		}
		/* Short runs are legal. Never map into the neighbouring file. */
		*bpn = (start + (uint64_t)foffset) / blksize;
		*run = capacity - (uint64_t)foffset;
		return 0;
	}"""),
        ("int(**mockfs_vnodeop_p)(void *);", """/* Resolve through normal namei so the secondary mount retains its
 * own permissions, no-exec flag, vnode operations and lifetime. */
static int
a8_pair_readlink(struct vnop_readlink_args *ap)
{
	mockfs_fsnode_t node = (mockfs_fsnode_t)ap->a_vp->v_data;
	if (!node->pair || node->type != MOCKFS_SYSTEM || ap->a_vp->v_type != VLNK) {
		return err_readlink(ap);
	}
	if (node->pair == A8_STARTUP) {
		return a8_startup_read(node, ap->a_uio);
	}
	return uiomove(A8_SYSTEM_LINK, sizeof(A8_SYSTEM_LINK) - 1, ap->a_uio);
}

static int
a8_pair_open(struct vnop_open_args *ap)
{
	mockfs_fsnode_t node = (mockfs_fsnode_t)ap->a_vp->v_data;
	if (!node->pair) {
		return err_open(ap);
	}
	return (ap->a_mode & (FWRITE | O_TRUNC)) ? EROFS : 0;
}

static int
a8_pair_close(struct vnop_close_args *ap)
{
	mockfs_fsnode_t node = (mockfs_fsnode_t)ap->a_vp->v_data;
	return node->pair ? 0 : err_close(ap);
}

int(**mockfs_vnodeop_p)(void *);"""),
        ("(VOPFUNC) err_readlink }", "(VOPFUNC) a8_pair_readlink }"),
        ("(VOPFUNC) err_open }", "(VOPFUNC) a8_pair_open }"),
        ("(VOPFUNC) err_close }", "(VOPFUNC) a8_pair_close }"),
    ])


def add_pid1_fault_trace(tree: Path) -> None:
    """Report one unresolved EL0 abort on the paired RAM disk, after VM retries."""
    prototype = "void sweet_early_mark(unsigned int stage, const char *label);"
    patch(tree, "osfmk/arm64/sweet_early.h", [
        (prototype, prototype + "\nvoid a8_pid1_entry(uint64_t entry, uint64_t main_header);\n"
         "void a8_pid1_value(unsigned int stage, const char *name, uint64_t value);")
    ])
    include = "#include <arm64/proc_reg.h>\n"
    abort = "\nstatic void\nhandle_user_abort(arm_saved_state_t *state, uint32_t esr, vm_offset_t fault_addr,\n"
    failure = "\tcodes[1] = fault_addr;\n#if __has_feature(ptrauth_calls)\n"
    patch(tree, "osfmk/arm64/sleh.c", [
        (include, include + "#include <arm64/sweet_early.h>\n#include <kern/task.h>\n"),
        (abort, r"""
/* Armed only by paired PID 1. Never read the faulting user address here. */
static unsigned int a8_pid1_armed;

void
a8_pid1_value(unsigned int stage, const char *name, uint64_t value)
{
	char buf[44];
	unsigned int n = 0;
	while (*name && n < sizeof(buf) - 18) {
		buf[n++] = *name++;
	}
	buf[n++] = ' ';
	for (int shift = 60; shift >= 0; shift -= 4) {
		buf[n++] = "0123456789abcdef"[(value >> shift) & 15];
	}
	buf[n] = 0;
	sweet_early_mark(stage, buf);
}

/* Only collect the first eight calls on this one-CPU bring-up path.
 * XNU still dispatches every trap normally. Limit stack reads to the
 * current frame chain and emit only return offsets inside dyld text. */
static unsigned int a8_calls;
static uint64_t a8_entry;

static __attribute__((noinline)) void
a8_pid1_call(arm_saved_state_t *state, int trap)
{
	if (!__atomic_load_n(&a8_pid1_armed, __ATOMIC_ACQUIRE) ||
	    __atomic_load_n(&a8_calls, __ATOMIC_RELAXED) >= 8 ||
	    task_pid(current_task()) != 1) {
		return;
	}
	unsigned int n = __atomic_fetch_add(&a8_calls, 1, __ATOMIC_RELAXED);
	if (n >= 8) {
		return;
	}
	a8_pid1_value(519 + n, "v65 x16", (uint32_t)trap);
	if (trap != -10) {
		return;
	}

	uint64_t tls;
	__asm__ volatile("mrs %0, TPIDRRO_EL0" : "=r"(tls));
	a8_pid1_value(527, "v65 task name", (uint32_t)get_saved_state_reg(state, 0));
	a8_pid1_value(528, "v65 alloc size", get_saved_state_reg(state, 2));
	a8_pid1_value(529, "v65 TLS base", tls);

	uint64_t sp = get_saved_state_sp(state), fp = get_saved_state_fp(state);
	uint64_t base = a8_entry - 0x151b0;
	if (get_saved_state_pc(state) != base + 0x11990 || sp >> 36) {
		return;
	}
	for (unsigned int i = 0; i < 9; ++i) {
		uint64_t frame[2];
		if ((fp & 15) || fp < sp || fp - sp > 0x4000 - sizeof(frame) ||
		    copyin(fp, (char *)frame, sizeof(frame)) ||
		    frame[1] < base || frame[1] - base >= 0x80000 || (frame[1] & 3)) {
			break;
		}
		a8_pid1_value(530 + i, "v65 caller offset", frame[1] - base);
		if (frame[0] <= fp) {
			break;
		}
		fp = frame[0];
	}
}

void
a8_pid1_entry(uint64_t entry, uint64_t main_header)
{
	a8_entry = entry;
	__atomic_store_n(&a8_calls, 0, __ATOMIC_RELAXED);
	a8_pid1_value(503, "v64 dyld entry", entry);
	a8_pid1_value(504, "v64 main header", main_header);
	__atomic_store_n(&a8_pid1_armed, 1, __ATOMIC_RELEASE);
}

static __attribute__((noinline)) void
a8_pid1_fault(uint64_t pc, uint64_t far, uint32_t esr, uint64_t code, uint64_t sp, uint64_t lr)
{
	if (!__atomic_exchange_n(&a8_pid1_armed, 0, __ATOMIC_ACQ_REL)) {
		return;
	}
	a8_pid1_value(505, "v64 EL0 PC", pc);
	a8_pid1_value(506, "v64 FAR", far);
	a8_pid1_value(507, "v64 ESR", esr);
	a8_pid1_value(508, "v64 EXC code", code);
	a8_pid1_value(509, "v64 SP", sp);
	a8_pid1_value(510, "v64 LR", lr);
}
""" + abort),
        ("\tint      trap_no = get_saved_state_svc_number(state);\n\tthread_t thread  = current_thread();\n\tstruct   proc *p;\n",
         "\tint      trap_no = get_saved_state_svc_number(state);\n\tthread_t thread  = current_thread();\n\tstruct   proc *p;\n"
         "\tif (__atomic_load_n(&a8_pid1_armed, __ATOMIC_RELAXED)) {\n"
         "\t\ta8_pid1_call(state, trap_no);\n\t}\n"),
        (failure, r"""	codes[1] = fault_addr;
	if (__atomic_load_n(&a8_pid1_armed, __ATOMIC_ACQUIRE) && task_pid(current_task()) == 1) {
		a8_pid1_fault(get_saved_state_pc(state), fault_addr, esr, codes[0],
		    get_saved_state_sp(state), get_saved_state_lr(state));
	}
#if __has_feature(ptrauth_calls)
""")
    ])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xnu_tree", type=Path)
    tree = parser.parse_args().xnu_tree.resolve()
    if not (tree / "osfmk/arm64/start.s").is_file():
        raise SystemExit(f"{tree}: not an XNU source tree")

    add_pair(tree)
    add_pid1_fault_trace(tree)
    patch(tree, "osfmk/arm64/sweet_early.c", [
        ("""/* The bootstrap TTBR0 maps DECON scanout VA=PA until arm_vm_init. */
#define A5_FB ((volatile uint32_t *)(uintptr_t)0x67000000)
#define A5_STRIDE 1080u
#define A5_SCALE 2u
#define A5_ROW_HEIGHT (16u * A5_SCALE)
#define A5_COL_WIDTH (8u * A5_SCALE)
#define A5_COLS (1080u / A5_COL_WIDTH)
extern unsigned char iso_font[256 * 16];
static unsigned int a5_row = 4, a5_col, a5_active = 1, a5_panicking;

static void
a5_clear_row""", """/* A530N bootstrap scanout and DECON_F, mapped by start.s until arm_vm_init. */
static volatile uint32_t *a5_fb = (volatile uint32_t *)(uintptr_t)A5_FB_PHYS;
static volatile uint32_t *a5_decon = (volatile uint32_t *)(uintptr_t)0x14860000u;
#define A5_FB a5_fb
#define A5_STRIDE (A5_FB_STRIDE / sizeof(uint32_t))
#define A5_SCALE 2u
#define A5_ROW_HEIGHT (16u * A5_SCALE)
#define A5_COL_WIDTH (8u * A5_SCALE)
#define A5_COLS (A5_FB_WIDTH / A5_COL_WIDTH)
#define A5_ROWS (A5_FB_HEIGHT / A5_ROW_HEIGHT)
#define A5_DECON_HW_SW_TRIG_CONTROL 0x70u
#define A5_DECON_SHADOW_REG_UPDATE_REQ 0x60u
extern unsigned char iso_font[256 * 16];
static unsigned int a5_row = 4, a5_col, a5_active = 1, a5_panicking;

static void
a5_decon_flush(void)
{
	volatile uint32_t *trigger = a5_decon + A5_DECON_HW_SW_TRIG_CONTROL / sizeof(uint32_t);
	uint32_t value = *trigger;
	value &= ~((1u << 0) | (1u << 4));
	value |= 1u << 0;
	*trigger = value;
	__asm__ volatile("dsb sy" ::: "memory");

	volatile uint32_t *update = a5_decon + A5_DECON_SHADOW_REG_UPDATE_REQ / sizeof(uint32_t);
	*update |= (1u << 31) | 0x0fu;
	__asm__ volatile("dsb sy" ::: "memory");
}

static void
a5_clear_row"""),
        ("for (unsigned int x = 0; x < A5_STRIDE; x++) {",
         "for (unsigned int x = 0; x < A5_FB_WIDTH; x++) {"),
        ("a5_row = (a5_row + 1) % (1920u / A5_ROW_HEIGHT);",
         "a5_row = (a5_row + 1) % A5_ROWS;"),
        ("""if (!a5_active || stage > 7) {
		return;
	}
	a5_string("A5 XNU STAGE ");
	sweet_early_putc((char)('0' + stage));
	a5_string(": ");
	a5_string(label);
	sweet_early_putc('\\n');
	__asm__ volatile("dsb sy" ::: "memory");
	/* arm_vm_init replaces TTBR0; low physical aliases then cease to exist. */
	if (stage == 7) {
		a5_active = 0;
	}""", """if (!a5_active || stage > 220) {
		return;
	}
	a5_string("A5 XNU STAGE ");
	if (stage >= 100) {
		sweet_early_putc((char)('0' + stage / 100));
	}
	if (stage >= 10) {
		sweet_early_putc((char)('0' + (stage / 10) % 10));
	}
	sweet_early_putc((char)('0' + stage % 10));
	a5_string(": ");
	a5_string(label);
	sweet_early_putc('\\n');
	a5_decon_flush();"""),
        ("if (!a5_active || stage > 220) {", "if (!a5_active || stage > 999) {"),
        ("""sweet_early_putc('\\n');
	__asm__ volatile("dsb sy" ::: "memory");
}

void sweet_early_relocate(uint64_t base) { (void)base; }""", """sweet_early_putc('\\n');
	a5_decon_flush();
}

void
sweet_early_relocate(uint64_t framebuffer_base, uint64_t decon_base)
{
	a5_fb = (volatile uint32_t *)(uintptr_t)framebuffer_base;
	a5_decon = (volatile uint32_t *)(uintptr_t)decon_base;
	a5_active = 1;
	sweet_early_mark(9, "kernel framebuffer aliases live");
}""")
    ])

    patch(tree, "osfmk/arm64/sweet_early.h", [
        ("void sweet_early_relocate(uint64_t base);",
         "void sweet_early_relocate(uint64_t framebuffer_base, uint64_t decon_base);")
    ])

    add_display(tree)

    patch(tree, "osfmk/arm64/start.s", [
        ("""
	subs	x13, x13, #1
	b.ne	La5_fb_attr
#endif""", """
	subs	x13, x13, #1
	b.ne	La5_fb_attr

	/* A530N DECON_F is in this 2 MiB device-memory block. */
	MOV64	x0, 0x14800000
	mov		x4, x0
	mov		x5, #1
	create_bootstrap_mapping x0, x4, x5, x1, x2, x6, x10, x11, x12, x13
	MOV64	x10, 0x14800000
	and		x11, x10, #(ARM_TT_L2_INDEX_MASK)
	lsr		x11, x11, #(ARM_TT_L2_SHIFT)
	add		x12, x2, x11, lsl #TTE_SHIFT
	ldr		x11, [x12]
	bic		x11, x11, #(ARM_TTE_BLOCK_ATTRINDXMASK)
	orr		x11, x11, #(ARM_TTE_BLOCK_ATTRINDX(CACHE_ATTRINDX_DISABLE))
	bic		x11, x11, #(ARM_TTE_BLOCK_SHMASK)
	str		x11, [x12]
	dsb		sy
#endif""")
    ])

    patch(tree, "osfmk/arm64/arm_vm_init.c", [
        ("""#if defined(SWEET) && !defined(A5XELTE)
/*
 * The reserved low-globals/kernel region is excluded from VM allocation.
 * Use the otherwise empty 32MB block above low globals and below gVirtBase
 * for a Normal-NC framebuffer alias that survives bootstrap TTBR0 teardown.
 */
#define SWEET_EARLY_FB_VA (VM_MIN_KERNEL_ADDRESS + ARM_TT_L2_SIZE)

static void
sweet_early_map_final(void)
{
	const vm_map_address_t va = SWEET_EARLY_FB_VA;
	assert(va + ARM_TT_L2_SIZE <= gVirtBase);
	tt_entry_t l1 = cpu_tte[(va & ARM_TT_L1_INDEX_MASK) >> ARM_TT_L1_SHIFT];
	assert((l1 & (ARM_TTE_VALID | ARM_TTE_TYPE_MASK)) == (ARM_TTE_VALID | ARM_TTE_TYPE_TABLE));
	tt_entry_t *l2 = (tt_entry_t *)phystokv(l1 & ARM_TTE_TABLE_MASK);
	tt_entry_t *slot = &l2[(va & ARM_TT_L2_INDEX_MASK) >> ARM_TT_L2_SHIFT];
	assert(*slot == ARM_TTE_EMPTY);
	*slot = 0x9c000000ULL | ARM_TTE_VALID | ARM_TTE_TYPE_BLOCK |
	    ARM_TTE_BLOCK_SH(SH_OUTER_MEMORY) |
	    ARM_TTE_BLOCK_ATTRINDX(CACHE_ATTRINDX_WRITECOMB) |
	    ARM_TTE_BLOCK_AF | ARM_TTE_BLOCK_PNX | ARM_TTE_BLOCK_NX;
	__asm__ volatile("dsb ishst" ::: "memory");
}
#endif""", """#if defined(SWEET)
/* Kernel VA aliases keep scanout and DECON reachable after TTBR0 teardown. */
#define SWEET_EARLY_FB_VA (VM_MIN_KERNEL_ADDRESS + ARM_TT_L2_SIZE)
#if defined(A5XELTE)
#define SWEET_EARLY_FB_PA A5_FB_PHYS
#define SWEET_EARLY_FB_BLOCKS A5_FB_2M_BLOCKS
#define SWEET_EARLY_DECON_VA (SWEET_EARLY_FB_VA + (A5_FB_2M_BLOCKS * ARM_TT_L2_SIZE))
#define SWEET_EARLY_DECON_PA 0x14800000ULL
#else
#define SWEET_EARLY_FB_PA 0x9c000000ULL
#define SWEET_EARLY_FB_BLOCKS 1
#endif

static void
sweet_early_map_final(void)
{
	const vm_map_address_t va = SWEET_EARLY_FB_VA;
	assert((va & (ARM_TT_L2_SIZE - 1)) == 0);
	assert(va + (SWEET_EARLY_FB_BLOCKS * ARM_TT_L2_SIZE) <= gVirtBase);
#if defined(A5XELTE)
	assert((SWEET_EARLY_DECON_VA & (ARM_TT_L2_SIZE - 1)) == 0);
	assert(SWEET_EARLY_DECON_VA + ARM_TT_L2_SIZE <= gVirtBase);
#endif
	vm_map_address_t l1_start = va & ~ARM_TT_L1_OFFMASK;
	init_ptpages(cpu_tte, l1_start, l1_start + ARM_TT_L1_SIZE, TRUE,
	    ARM_DYNAMIC_TABLE_XN | ARM_TTE_TABLE_AP(ARM_TTE_TABLE_AP_USER_NA));
	tt_entry_t l1 = cpu_tte[(va & ARM_TT_L1_INDEX_MASK) >> ARM_TT_L1_SHIFT];
	assert((l1 & (ARM_TTE_VALID | ARM_TTE_TYPE_MASK)) == (ARM_TTE_VALID | ARM_TTE_TYPE_TABLE));
	tt_entry_t *l2 = (tt_entry_t *)phystokv(l1 & ARM_TTE_TABLE_MASK);
	for (unsigned int i = 0; i < SWEET_EARLY_FB_BLOCKS; i++) {
		vm_map_address_t block_va = va + ((vm_map_address_t)i * ARM_TT_L2_SIZE);
		pmap_paddr_t block_pa = SWEET_EARLY_FB_PA + ((pmap_paddr_t)i * ARM_TT_L2_SIZE);
		tt_entry_t *slot = &l2[(block_va & ARM_TT_L2_INDEX_MASK) >> ARM_TT_L2_SHIFT];
		assert(*slot == ARM_TTE_EMPTY);
		*slot = (block_pa & ARM_TTE_BLOCK_L2_MASK) |
		    ARM_TTE_VALID | ARM_TTE_TYPE_BLOCK |
		    ARM_TTE_BLOCK_SH(SH_OUTER_MEMORY) |
		    ARM_TTE_BLOCK_ATTRINDX(CACHE_ATTRINDX_WRITECOMB) |
		    ARM_TTE_BLOCK_AF | ARM_TTE_BLOCK_PNX | ARM_TTE_BLOCK_NX;
	}
#if defined(A5XELTE)
	tt_entry_t *decon_slot = &l2[(SWEET_EARLY_DECON_VA & ARM_TT_L2_INDEX_MASK) >> ARM_TT_L2_SHIFT];
	assert(*decon_slot == ARM_TTE_EMPTY);
	*decon_slot = (SWEET_EARLY_DECON_PA & ARM_TTE_BLOCK_L2_MASK) |
	    ARM_TTE_VALID | ARM_TTE_TYPE_BLOCK | ARM_TTE_BLOCK_SH(SH_NONE) |
	    ARM_TTE_BLOCK_ATTRINDX(CACHE_ATTRINDX_DISABLE) |
	    ARM_TTE_BLOCK_AF | ARM_TTE_BLOCK_PNX | ARM_TTE_BLOCK_NX;
#endif
	__asm__ volatile("dsb ishst" ::: "memory");
}
#endif"""),
        ("""#if defined(SWEET) && !defined(A5XELTE)
	/* phystokv() must still refer to the bootstrap aperture here. */
	sweet_early_map_final();
#endif""", """#if defined(SWEET)
	/* phystokv() must still refer to the bootstrap aperture here. */
	sweet_early_map_final();
	sweet_early_mark(8, "final framebuffer mappings installed");
#endif"""),
        ("""#if defined(SWEET) && !defined(A5XELTE)
	/* The final TTBR1 is live; leave the outgoing VA=PA framebuffer alias. */
	sweet_early_relocate(SWEET_EARLY_FB_VA);
#endif""", """#if defined(SWEET)
	/* Rebind early output to the aliases that survive the TTBR1 switch. */
#if defined(A5XELTE)
	sweet_early_relocate(SWEET_EARLY_FB_VA, SWEET_EARLY_DECON_VA + 0x60000);
#else
	sweet_early_relocate(SWEET_EARLY_FB_VA, 0);
#endif
#endif""")
    ])

    patch(tree, "osfmk/arm/pmap/pmap.c", [
        ("\t\tint text_leaf_index = random() % num_ptes;",
         """		/* On the A8, each 16 KiB VM page spans four 4 KiB leaves.
		 * Select a complete group before checking for data/RO collisions.
		 * PAGE_RATIO is one for the 4 KiB control boot. */
		int text_leaf_index = ((unsigned int)random() % num_ptes) & ~(PAGE_RATIO - 1);"""),
    ])

    patch(tree, "osfmk/arm/arm_init.c", [
        ("\t\tif (args->memSize > 1ULL * 1024 * 1024 * 1024) {",
         """		/* The paired iOS 16 root needs 16 KiB VM pages, even on the
		 * 512 MiB A8 test bank. XNU groups four native 4 KiB translation
		 * granules using PAGE_RATIO. Do not change the RAM size or TCR.
		 */
		int a8pair = 0;
		bool a8_large_pages = PE_parse_boot_argn("a8pair", &a8pair, sizeof(a8pair)) && a8pair == 1;
		if (a8_large_pages || args->memSize > 1ULL * 1024 * 1024 * 1024) {"""),
        ("\t\t/* 32-bit apps always see 16KB page size */",
         """		if (a8_large_pages) {
			sweet_early_mark(539, PAGE_SHIFT == 14 && ARM_PGSHIFT == 12 ?
			    "v67 VM 16K hardware 4K" : "v67 unexpected VM geometry");
		}
		/* 32-bit apps always see 16KB page size */"""),
        ("""	kprintf("kprintf initialized\\n");
	sweet_early_mark(20, "kprintf startup complete");
	if (serial_exists) {
		sweet_early_disable();
	}
""", """	kprintf("kprintf initialized\\n");
	sweet_early_mark(20, "kprintf startup complete");
	/* Keep the bootstrap console for progress and panic diagnostics. */
"""),
        ("	__stack_chk_guard &= ~(0xFFULL << 8);\n\tmachine_startup(args);",
         "	__stack_chk_guard &= ~(0xFFULL << 8);\n\tsweet_early_mark(30, \"entering machine_startup\");\n\tmachine_startup(args);")
    ])

    patch(tree, "osfmk/arm64/machine_routines.c", [
        ("#include <arm/machine_routines.h>\n", "#include <arm/machine_routines.h>\n#include <arm64/sweet_early.h>\n"),
        ("\tmachine_conf();\n", "\tmachine_conf();\n\tsweet_early_mark(31, \"machine_conf returned\");\n"),
        ("\tkernel_bootstrap();\n", "\tsweet_early_mark(32, \"calling kernel_bootstrap\");\n\tkernel_bootstrap();\n")
    ])

    patch(tree, "osfmk/kern/startup.c", [
        ("#include <kern/startup.h>\n", "#include <kern/startup.h>\n#include <arm64/sweet_early.h>\n"),
        ("\tprintf(\"%s\\n\", version); /* log kernel version */\n",
         "\tsweet_early_mark(33, \"kernel_bootstrap entered\");\n\tprintf(\"%s\\n\", version); /* log kernel version */\n\tsweet_early_mark(34, \"kernel version printed\");\n"),
        ("\tscale_setup();\n", "\tscale_setup();\n\tsweet_early_mark(35, \"scale_setup returned\");\n"),
        ("\tkernel_bootstrap_log(\"vm_mem_bootstrap\");\n\tvm_mem_bootstrap();\n",
         "\tkernel_bootstrap_log(\"vm_mem_bootstrap\");\n\tsweet_early_mark(36, \"calling vm_mem_bootstrap\");\n\tvm_mem_bootstrap();\n\tsweet_early_mark(65, \"vm_mem_bootstrap returned\");\n"),
        ("\tconsole_init();\n", "\tconsole_init();\n\tsweet_early_mark(66, \"console_init returned\");\n"),
        ("\tsched_init();\n", "\tsched_init();\n\tsweet_early_mark(67, \"sched_init returned\");\n"),
        ("\tPMAP_ACTIVATE_KERNEL(master_cpu);\n", "\tPMAP_ACTIVATE_KERNEL(master_cpu);\n\tsweet_early_mark(68, \"kernel pmap activated\");\n"),
        ("\tmachine_init();\n", "\tmachine_init();\n\tsweet_early_mark(69, \"machine_init returned\");\n"),
        ("\tthread_init();\n", "\tthread_init();\n\tsweet_early_mark(70, \"thread_init returned\");\n"),
        ("\tresult = kernel_thread_create((thread_continue_t)kernel_bootstrap_thread, NULL, MAXPRI_KERNEL, &thread);\n",
         "\tresult = kernel_thread_create((thread_continue_t)kernel_bootstrap_thread, NULL, MAXPRI_KERNEL, &thread);\n\tsweet_early_mark(71, \"kernel bootstrap thread created\");\n"),
        ("\tprocessor_t processor = current_processor();\n", "\tprocessor_t processor = current_processor();\n\tsweet_early_mark(72, \"kernel_bootstrap_thread entered\");\n"),
        ("\tsched_startup();\n", "\tsched_startup();\n\tsweet_early_mark(73, \"sched_startup returned\");\n"),
        ("\tthread_daemon_init();\n", "\tthread_daemon_init();\n\tsweet_early_mark(74, \"thread_daemon_init returned\");\n"),
        ("\tthread_bind(processor);\n", "\tthread_bind(processor);\n\tsweet_early_mark(75, \"thread_bind returned\");\n"),
        ("\tmapping_adjust();\n", "\tmapping_adjust();\n\tsweet_early_mark(76, \"mapping_adjust returned\");\n"),
        ("\tclock_service_create();\n", "\tclock_service_create();\n\tsweet_early_mark(77, \"clock_service_create returned\");\n"),
        ("\tdevice_service_create();\n", "\tdevice_service_create();\n\tsweet_early_mark(78, \"device_service_create returned\");\n"),
        ("\tphys_carveout_init();\n", "\tphys_carveout_init();\n\tsweet_early_mark(79, \"phys_carveout_init returned\");\n"),
        ("\tPE_init_iokit();\n", "\tPE_init_iokit();\n\tsweet_early_mark(80, \"PE_init_iokit returned\");\n"),
        ("\t(void) spllo();         /* Allow interruptions */\n",
         "\t(void) spllo();         /* Allow interruptions */\n\tsweet_early_mark(81, \"interrupts enabled\");\n"),
        ("\tinitialize_screen(NULL, kPEAcquireScreen);\n",
         "\tinitialize_screen(NULL, kPEAcquireScreen);\n\tsweet_early_mark(82, \"initialize_screen returned\");\n"),
        ("\tvm_commpage_init();\n",
         "\tsweet_early_mark(83, \"enter vm_commpage_init\");\n\tvm_commpage_init();\n\tsweet_early_mark(84, \"vm_commpage_init returned\");\n"),
        ("\tvm_commpage_text_init();\n",
         "\tvm_commpage_text_init();\n\tsweet_early_mark(85, \"commpage text returned\");\n"),
        ("#if CONFIG_MACF\n\tkernel_bootstrap_log(\"mac_policy_initmach\");",
         "\tsweet_early_mark(86, \"early policy setup entered\");\n#if CONFIG_MACF\n\tkernel_bootstrap_log(\"mac_policy_initmach\");"),
        ("#endif\n\n#ifndef BCM2837\n\tkernel_bootstrap_log(\"trust_cache_init\");",
         "#endif\n\tsweet_early_mark(87, \"early policy setup returned\");\n\n#ifndef BCM2837\n\tkernel_bootstrap_log(\"trust_cache_init\");"),
        ("\ttrust_cache_runtime_init();\n",
         "\tsweet_early_mark(88, \"trust runtime entered\");\n\ttrust_cache_runtime_init();\n\tsweet_early_mark(89, \"trust runtime returned\");\n"),
        ("\tload_static_trust_cache();\n",
         "\tsweet_early_mark(90, \"static trust cache entered\");\n\tload_static_trust_cache();\n\tsweet_early_mark(91, \"static trust cache returned\");\n"),
        ("\tkernel_startup_initialize_upto(STARTUP_SUB_LOCKDOWN);\n",
         "\tkernel_startup_initialize_upto(STARTUP_SUB_LOCKDOWN);\n\tsweet_early_mark(92, \"STARTUP_SUB_LOCKDOWN returned\");\n"),
        ("\tOSKextRemoveKextBootstrap();\n",
         "\tsweet_early_mark(93, \"kext removal entered\");\n\tOSKextRemoveKextBootstrap();\n\tsweet_early_mark(94, \"kext removal returned\");\n"),
        ("\tmachine_lockdown();\n",
         "\tsweet_early_mark(95, \"machine lockdown entered\");\n\tmachine_lockdown();\n\tsweet_early_mark(96, \"machine lockdown returned\");\n"),
        ("#ifdef  IOKIT\n\tkernel_bootstrap_log(\"PE_lockdown_iokit\");",
         "\tsweet_early_mark(97, \"IOKit lockdown entered\");\n#ifdef  IOKIT\n\tkernel_bootstrap_log(\"PE_lockdown_iokit\");"),
        ("\tPE_lockdown_iokit();\n#endif\n\t/*\n\t * max_cpus",
         "\tPE_lockdown_iokit();\n#endif\n\tsweet_early_mark(98, \"IOKit lockdown returned\");\n\t/*\n\t * max_cpus"),
        ("\tvm_set_restrictions(machine_info.max_cpus);\n",
         "\tvm_set_restrictions(machine_info.max_cpus);\n\tsweet_early_mark(99, \"vm restrictions returned\");\n"),
        ("#ifdef  MACH_BSD\n\tbsd_init();\n#endif",
         "\tsweet_early_mark(100, \"BSD init entered\");\n#ifdef  MACH_BSD\n\tbsd_init();\n#endif\n\tsweet_early_mark(101, \"BSD init returned\");"),
        ("\tkdebug_free_early_buf();\n",
         "\tkdebug_free_early_buf();\n\tsweet_early_mark(102, \"early kdebug buffer freed\");\n"),
        ("\tserial_keyboard_init();         /* Start serial keyboard if wanted */\n",
         "\tserial_keyboard_init();         /* Start serial keyboard if wanted */\n\tsweet_early_mark(103, \"serial keyboard init returned\");\n"),
        ("\tvm_page_init_local_q(machine_info.max_cpus);\n",
         "\tvm_page_init_local_q(machine_info.max_cpus);\n\tsweet_early_mark(104, \"local page queue returned\");\n"),
        ("\tthread_bind(PROCESSOR_NULL);\n",
         "\tthread_bind(PROCESSOR_NULL);\n\tsweet_early_mark(105, \"boot thread unbound\");\n"),
        ("\tvm_free_delayed_pages();\n",
         "\tvm_free_delayed_pages();\n\tsweet_early_mark(106, \"delayed pages freed\");\n"),
        ("\tvm_pageout();\n",
         "\tsweet_early_mark(107, \"entering vm_pageout\");\n\tvm_pageout();\n")
    ])

    patch(tree, "bsd/kern/bsd_init.c", [
        ("#include <sys/filedesc.h>\n",
         "#include <sys/filedesc.h>\n#include <sys/errno.h>\n"),
        ("#include <kern/startup.h>\n", "#include <kern/startup.h>\n#include <arm64/sweet_early.h>\n"),
        ("\tthrottle_init();\n", "\tsweet_early_mark(108, \"throttle_init entered\");\n\tthrottle_init();\n\tsweet_early_mark(109, \"throttle_init returned\");\n"),
        ("\tprintf(copyright);\n", "\tsweet_early_mark(110, \"copyright print entered\");\n\tprintf(copyright);\n\tsweet_early_mark(111, \"copyright print returned\");\n"),
        ("#if CONFIG_DEV_KMEM\n\tbsd_init_kprintf(\"calling dev_kmem_init\\n\");", "\tsweet_early_mark(112, \"dev_kmem setup entered\");\n#if CONFIG_DEV_KMEM\n\tbsd_init_kprintf(\"calling dev_kmem_init\\n\");"),
        ("\tdev_kmem_init();\n#endif\n\n\t/* Initialize kauth", "\tdev_kmem_init();\n#endif\n\tsweet_early_mark(113, \"dev_kmem setup returned\");\n\n\t/* Initialize kauth"),
        ("\tkauth_init();\n", "\tsweet_early_mark(114, \"kauth_init entered\");\n\tkauth_init();\n\tsweet_early_mark(115, \"kauth_init returned\");\n"),
        ("\tset_bsdtask_info(kernel_task, (void *)kernproc);\n", "\tsweet_early_mark(116, \"kernel task process link entered\");\n\tset_bsdtask_info(kernel_task, (void *)kernproc);\n\tsweet_early_mark(117, \"kernel task process link returned\");\n"),
        ("\tprocess_name(\"kernel_task\", kernproc);\n", "\tsweet_early_mark(118, \"kernel process naming entered\");\n\tprocess_name(\"kernel_task\", kernproc);\n\tsweet_early_mark(119, \"kernel process naming returned\");\n"),
        ("\tfdt_init(kernproc);\n", "\tsweet_early_mark(120, \"fdt_init entered\");\n\tfdt_init(kernproc);\n\tsweet_early_mark(121, \"fdt_init returned\");\n"),
        ("\tut = current_uthread();\n", "\tsweet_early_mark(122, \"current_uthread entered\");\n\tut = current_uthread();\n\tsweet_early_mark(123, \"current_uthread returned\");\n"),
        ("\tstruct session *session0 = session_alloc(kernproc);\n", "\tsweet_early_mark(124, \"process zero session setup entered\");\n\tstruct session *session0 = session_alloc(kernproc);\n"),
        ("\tproc_list_unlock();\n\n\tproc_set_task(kernproc, kernel_task);", "\tproc_list_unlock();\n\tsweet_early_mark(125, \"process zero linked\");\n\n\tsweet_early_mark(126, \"proc_set_task entered\");\n\tproc_set_task(kernproc, kernel_task);\n\tsweet_early_mark(127, \"proc_set_task returned\");"),
        ("\tproc_update_creds_onproc(kernproc);\n", "\tsweet_early_mark(128, \"proc credential update entered\");\n\tproc_update_creds_onproc(kernproc);\n\tsweet_early_mark(129, \"proc credential update returned\");\n"),
        ("\t(void)chgproccnt(0, 1);\n", "\tsweet_early_mark(130, \"chgproccnt entered\");\n\t(void)chgproccnt(0, 1);\n\tsweet_early_mark(131, \"chgproccnt returned\");\n"),
        ("\tbsd_init_kprintf(\"calling kmem_suballoc\\n\");\n\tbsd_pageable_map = kmem_suballoc(kernel_map,", "\tsweet_early_mark(132, \"BSD kmem_suballoc entered\");\n\tbsd_init_kprintf(\"calling kmem_suballoc\\n\");\n\tbsd_pageable_map = kmem_suballoc(kernel_map,"),
        ("\t    VM_KERN_MEMORY_BSD).kmr_submap;\n", "\t    VM_KERN_MEMORY_BSD).kmr_submap;\n\tsweet_early_mark(133, \"BSD kmem_suballoc returned\");\n"),
        ("\tbsd_bufferinit();\n", "\tsweet_early_mark(134, \"bsd_bufferinit entered\");\n\tbsd_bufferinit();\n\tsweet_early_mark(135, \"bsd_bufferinit returned\");\n"),
        ("\tIOKitInitializeTime();\n", "\tsweet_early_mark(136, \"IOKitInitializeTime entered\");\n\tIOKitInitializeTime();\n\tsweet_early_mark(137, \"IOKitInitializeTime returned\");\n"),
        ("\tvfsinit();\n", "\tsweet_early_mark(138, \"vfsinit entered\");\n\tvfsinit();\n\tsweet_early_mark(139, \"vfsinit returned\");\n"),
        ("#if CONFIG_PROC_UUID_POLICY\n\t/* Initial proc_uuid_policy subsystem */", "\tsweet_early_mark(142, \"proc UUID policy setup entered\");\n#if CONFIG_PROC_UUID_POLICY\n\t/* Initial proc_uuid_policy subsystem */"),
        ("\tproc_uuid_policy_init();\n#endif\n\n#if SOCKETS", "\tproc_uuid_policy_init();\n#endif\n\tsweet_early_mark(143, \"proc UUID policy setup returned\");\n\n#if SOCKETS"),
        ("\tmbinit();\n", "\tsweet_early_mark(144, \"mbinit entered\");\n\tmbinit();\n\tsweet_early_mark(145, \"mbinit returned\");\n"),
        ("#if CONFIG_AUDIT\n\tbsd_init_kprintf(\"calling audit_init\\n\");", "\tsweet_early_mark(146, \"audit initialization entered\");\n#if CONFIG_AUDIT\n\tbsd_init_kprintf(\"calling audit_init\\n\");"),
        ("\taudit_init();\n#endif\n\n\t/* Initialize kqueues */", "\taudit_init();\n#endif\n\tsweet_early_mark(147, \"audit initialization returned\");\n\n\t/* Initialize kqueues */"),
        ("\tknote_init();\n", "\tsweet_early_mark(148, \"knote_init entered\");\n\tknote_init();\n\tsweet_early_mark(149, \"knote_init returned\");\n"),
        ("\teventhandler_init();\n", "\tsweet_early_mark(150, \"eventhandler_init entered\");\n\teventhandler_init();\n\tsweet_early_mark(151, \"eventhandler_init returned\");\n"),
        ("\taio_init();\n", "\tsweet_early_mark(152, \"aio_init entered\");\n\taio_init();\n\tsweet_early_mark(153, \"aio_init returned\");\n"),
        ("\tpthread_init();\n", "\tsweet_early_mark(154, \"pthread_init entered\");\n\tpthread_init();\n\tsweet_early_mark(155, \"pthread_init returned\");\n"),
        ("\tpshm_cache_init();\n", "\tsweet_early_mark(156, \"pshm_cache_init entered\");\n\tpshm_cache_init();\n\tsweet_early_mark(157, \"pshm_cache_init returned\");\n"),
        ("\tpsem_cache_init();\n", "\tsweet_early_mark(158, \"psem_cache_init entered\");\n\tpsem_cache_init();\n\tsweet_early_mark(159, \"psem_cache_init returned\");\n"),
        ("\tnwk_wq_init();\n", "\tsweet_early_mark(160, \"nwk_wq_init entered\");\n\tnwk_wq_init();\n\tsweet_early_mark(161, \"nwk_wq_init returned\");\n"),
        ("\tdlil_init();\n", "\tsweet_early_mark(162, \"dlil_init entered\");\n\tdlil_init();\n\tsweet_early_mark(163, \"dlil_init returned\");\n"),
        ("\tsocketinit();\n", "\tsweet_early_mark(164, \"socketinit entered\");\n\tsocketinit();\n\tsweet_early_mark(165, \"socketinit returned\");\n"),
        ("\tdomaininit();\n", "\tsweet_early_mark(166, \"domaininit entered\");\n\tdomaininit();\n\tsweet_early_mark(167, \"domaininit returned\");\n"),
        ("\t(void) skywalk_init();\n", "\tsweet_early_mark(168, \"skywalk_init entered\");\n\t(void) skywalk_init();\n\tsweet_early_mark(169, \"skywalk_init returned\");\n"),
        ("\tmemorystatus_freeze_init();\n", "\tsweet_early_mark(170, \"memorystatus_freeze_init entered\");\n\tmemorystatus_freeze_init();\n\tsweet_early_mark(171, \"memorystatus_freeze_init returned\");\n"),
        ("\tmemorystatus_init();\n", "\tsweet_early_mark(172, \"memorystatus_init entered\");\n\tmemorystatus_init();\n\tsweet_early_mark(173, \"memorystatus_init returned\");\n"),
        ("\tsysctl_mib_init();\n", "\tsweet_early_mark(174, \"sysctl_mib_init entered\");\n\tsysctl_mib_init();\n\tsweet_early_mark(175, \"sysctl_mib_init returned\");\n"),
        ("\tbsd_autoconf();\n", "\tsweet_early_mark(176, \"bsd_autoconf entered\");\n\tbsd_autoconf();\n\tsweet_early_mark(177, \"bsd_autoconf returned\");\n"),
        ("\tloopattach();                   /* XXX */\n", "\tsweet_early_mark(178, \"loopattach entered\");\n\tloopattach();                   /* XXX */\n\tsweet_early_mark(179, \"loopattach returned\");\n"),
        ("\tether_family_init();\n", "\tsweet_early_mark(180, \"ether_family_init entered\");\n\tether_family_init();\n\tsweet_early_mark(181, \"ether_family_init returned\");\n"),
        ("\tnet_init_run();\n", "\tsweet_early_mark(182, \"net_init_run entered\");\n\tnet_init_run();\n\tsweet_early_mark(183, \"net_init_run returned\");\n"),
        ("\tinittodr(0);\n", "\tsweet_early_mark(184, \"inittodr entered\");\n\tinittodr(0);\n\tsweet_early_mark(185, \"inittodr returned\");\n"),
        ("\t\tsetconf();\n", "\t\tsweet_early_mark(186, \"setconf entered\");\n\t\tsetconf();\n\t\tsweet_early_mark(187, \"setconf returned\");\n"),
        ("\t\tif (0 == (err = vfs_mountroot())) {\n", "\t\tsweet_early_mark(188, \"vfs_mountroot entered\");\n\t\tif (0 == (err = vfs_mountroot())) {\n\t\t\tsweet_early_mark(189, \"vfs_mountroot returned\");\n"),
        ("\t\tprintf(\"cannot mount root, errno = %d\\n\", err);\n",
         "\t\tsweet_early_mark(276, err == EINVAL ? \"mountroot failed EINVAL\" :\n"
         "\t\t    err == EIO ? \"mountroot failed EIO\" : err == EROFS ? \"mountroot failed EROFS\" :\n"
         "\t\t    err == ENXIO ? \"mountroot failed ENXIO\" : \"mountroot failed other\");\n"
         "\t\tprintf(\"cannot mount root, errno = %d\\n\", err);\n"),
        ("\tIOSecureBSDRoot(rootdevice);\n", "\tsweet_early_mark(190, \"IOSecureBSDRoot entered\");\n\tIOSecureBSDRoot(rootdevice);\n\tsweet_early_mark(191, \"IOSecureBSDRoot returned\");\n"),
        ("\tif (VFS_ROOT(mountlist.tqh_first, &init_rootvnode, vfs_context_kernel())) {\n", "\tsweet_early_mark(192, \"VFS_ROOT entered\");\n\tif (VFS_ROOT(mountlist.tqh_first, &init_rootvnode, vfs_context_kernel())) {\n"),
        ("\tinit_rootvnode = NULLVP;  /* use rootvnode after this point */\n", "\tinit_rootvnode = NULLVP;  /* use rootvnode after this point */\n\tsweet_early_mark(193, \"root vnode setup returned\");\n"),
        ("#if DEVFS\n\t{\n\t\tchar mounthere[] = \"/dev\";", "\tsweet_early_mark(194, \"devfs mount entered\");\n#if DEVFS\n\t{\n\t\tint devfs_error;\n\t\tchar mounthere[] = \"/dev\";"),
        ("\t\tdevfs_kernel_mount(mounthere);\n",
         "\t\tdevfs_error = devfs_kernel_mount(mounthere);\n"
         "\t\tif (devfs_error == 0) {\n"
         "\t\t\tsweet_early_mark(254, \"devfs mount succeeded\");\n"
         "\t\t\textern void jackpotlte_vnode_probe(vnode_t);\n"
         "\t\t\tjackpotlte_vnode_probe(rootvnode);\n"
         "\t\t} else if (devfs_error == ENOENT) {\n"
         "\t\t\tsweet_early_mark(255, \"devfs mount failed ENOENT\");\n"
         "\t\t} else if (devfs_error == ENOTDIR) {\n"
         "\t\t\tsweet_early_mark(256, \"devfs mount failed ENOTDIR\");\n"
         "\t\t} else {\n"
         "\t\t\tsweet_early_mark(257, \"devfs mount failed other error\");\n"
         "\t\t}\n"),
        ("\t}\n#endif /* DEVFS */\n\n#if CONFIG_BASESYSTEMROOT", "\t}\n#endif /* DEVFS */\n\tsweet_early_mark(195, \"devfs mount returned\");\n\n#if CONFIG_BASESYSTEMROOT"),
        ("\tsiginit(kernproc);\n", "\tsweet_early_mark(196, \"siginit entered\");\n\tsiginit(kernproc);\n\tsweet_early_mark(197, \"siginit returned\");\n"),
        ("\tbsd_utaskbootstrap();\n", "\tsweet_early_mark(198, \"bsd_utaskbootstrap entered\");\n\tbsd_utaskbootstrap();\n\tsweet_early_mark(199, \"bsd_utaskbootstrap returned\");\n"),
        ("\tpal_kernel_announce();\n", "\tsweet_early_mark(200, \"pal_kernel_announce entered\");\n\tpal_kernel_announce();\n\tsweet_early_mark(201, \"pal_kernel_announce returned\");\n"),
        ("\tbsd_init_kprintf(\"calling mountroot_post_hook\\n\");\n", "\tsweet_early_mark(202, \"mountroot_post_hook entered\");\n\tbsd_init_kprintf(\"calling mountroot_post_hook\\n\");\n"),
        ("#endif\n\n#if 0 /* not yet */\n\tconsider_zone_gc(FALSE);", "#endif\n\tsweet_early_mark(203, \"mountroot_post_hook returned\");\n\n#if 0 /* not yet */\n\tconsider_zone_gc(FALSE);"),
        ("\tbsd_init_kprintf(\"done\\n\");\n}\n", "\tbsd_init_kprintf(\"done\\n\");\n\tsweet_early_mark(204, \"bsd_init complete\");\n}\n")
    ])

    patch(tree, "bsd/kern/bsd_init.c", [
        ("\terr = IOFindBSDRoot(rootdevice, sizeof(rootdevice), &rootdev, &flags);\n",
         "\tsweet_early_mark(205, \"IOFindBSDRoot entered\");\n"
         "\terr = IOFindBSDRoot(rootdevice, sizeof(rootdevice), &rootdev, &flags);\n"
         "\tsweet_early_mark(206, \"IOFindBSDRoot returned\");\n"),
        ("\t}\n\n#if CONFIG_NETBOOT\n\tif (flags & 1) {\n",
         "\t}\n\tsweet_early_mark(207, \"root device selection complete\");\n\n#if CONFIG_NETBOOT\n\tif (flags & 1) {\n")
    ])

    # Stage 107 is emitted by the bootstrap thread immediately before its
    # non-returning vm_pageout loop. The first userspace task starts on a
    # separate thread, so trace that handoff and PID 1 exec independently.
    patch(tree, "bsd/kern/bsd_init.c", [
        ("bsdinit_task(void)\n{\n\tproc_t p = current_proc();\n\n\tprocess_name(\"init\", p);\n",
         "bsdinit_task(void)\n{\n\tproc_t p = current_proc();\n\n"
         "\tsweet_early_mark(232, \"bsdinit_task entered\");\n"
         "\tprocess_name(\"init\", p);\n"
         "\tsweet_early_mark(233, \"init process named\");\n"),
        ("\tux_handler_setup();\n", "\tux_handler_setup();\n"
         "\tsweet_early_mark(234, \"ux_handler_setup returned\");\n"),
        ("\tvm_init_before_launchd();\n", "\tvm_init_before_launchd();\n"
         "\tsweet_early_mark(235, \"vm_init_before_launchd returned\");\n"),
        ("\tload_init_program(p);\n", "\tsweet_early_mark(236, \"calling load_init_program\");\n"
         "\tload_init_program(p);\n")
    ])

    # v41 uses a single child on the small eMMC test root. Observe
    # exec, the kernel dyld load and a later syscall from the new image
    # separately. An exec return alone cannot prove user code ran.
    patch(tree, "bsd/kern/mach_loader.c", [
        ("#include <sys/param.h>\n",
         "#include <sys/param.h>\n#include <arm64/sweet_early.h>\n#include <pexpert/pexpert.h>\n"),
        ("\t\t\tret = load_dylinker(dlp, header->cputype, map, thread, depth,\n"
         "\t\t\t    dyld_aslr_offset, result, imgp);\n",
         r"""			char a8_rd[16] = { 0 };
			int a8_child = p && proc_pid(p) > 1 && proc_ppid(p) == 1 &&
			    PE_parse_boot_argn("rd", a8_rd, sizeof(a8_rd)) && !strcmp(a8_rd, "a8hfsx");
			int a8_init = p && proc_pid(p) == 1 &&
			    PE_parse_boot_argn("rd", a8_rd, sizeof(a8_rd)) &&
			    (!strcmp(a8_rd, "a8file") || !strcmp(a8_rd, "md0"));
			if (a8_init) sweet_early_mark(297, "iOS PID 1 load_dylinker entered");
			if (a8_child) sweet_early_mark(283, "child load_dylinker entered");
			ret = load_dylinker(dlp, header->cputype, map, thread, depth,
			    dyld_aslr_offset, result, imgp);
			if (a8_init) sweet_early_mark(298, ret == LOAD_SUCCESS ?
			    "iOS PID 1 dyld mapped" :
			    ret == LOAD_BADMACHO ? "dyld bad Mach-O" :
			    ret == LOAD_BADARCH ? "dyld bad architecture" :
			    ret == LOAD_ENOENT ? "dyld not found" :
			    ret == LOAD_PROTECT ? "dyld protection error" :
			    ret == LOAD_IOERROR ? "dyld I/O error" : "iOS PID 1 dyld failed");
			if (a8_init && ret == LOAD_SUCCESS && !strcmp(a8_rd, "md0")) {
				int a8_pair_mode = 0;
				if (PE_parse_boot_argn("a8pair", &a8_pair_mode, sizeof(a8_pair_mode)) &&
				    a8_pair_mode == 1) {
					a8_pid1_entry(result->entry_point, result->mach_header);
				}
			}
			if (a8_child) sweet_early_mark(284, ret == LOAD_SUCCESS ? "child dyld mapped" :
			    ret == LOAD_BADMACHO ? "child dyld bad Mach-O" :
			    ret == LOAD_BADARCH ? "child dyld bad architecture" :
			    ret == LOAD_IOERROR ? "child dyld I/O error" : "child dyld load failed");
""")
    ])

    # Preserve the native HFS mount policy. Observe root upgrades separately
    # from writes accepted by the in-memory block layer.
    patch(tree, "bsd/vfs/vfs_syscalls.c", [
        ("#include <sys/mount_internal.h>\n",
         "#include <sys/mount_internal.h>\n#include <arm64/sweet_early.h>\n"),
        ("\t\terror = VFS_MOUNT(mp, device_vnode, fsmountargs, ctx);\n", r"""		int a8_update = (flags & MNT_UPDATE) && (mp->mnt_flag & MNT_ROOTFS) &&
		    (mp->mnt_kern_flag & MNTK_WANTRDWR);
		if (a8_update) {
			char rd[16] = { 0 };
			a8_update = PE_parse_boot_argn("rd", rd, sizeof(rd)) && !strcmp(rd, "a8file");
		}
		if (a8_update) sweet_early_mark(308, "root read-write remount entered");
		error = VFS_MOUNT(mp, device_vnode, fsmountargs, ctx);
		if (a8_update) sweet_early_mark(309, error == 0 ? "root remount returned OK" :
		    error == EROFS ? "root remount EROFS" : error == ENOSPC ? "root remount ENOSPC" :
		    error == EBUSY ? "root remount EBUSY" : error == EINVAL ? "root remount EINVAL" :
		    "root remount other error");
"""),
    ])

    patch(tree, "bsd/dev/arm/systemcalls.c", [
        ("#include <sys/syscall.h>\n",
         "#include <sys/syscall.h>\n#include <arm64/sweet_early.h>\n#include <libkern/libkern.h>\n"),
        ("\tpid = proc_pid(proc);\n\n#ifdef CONFIG_IOCOUNT_TRACE\n", r"""	pid = proc_pid(proc);
	if (pid == 1 && !strcmp(proc->p_comm, "launchd")) {
		static int root_mode, first, checked, mapped, aborted;
		if (!root_mode) {
			char rd[16] = { 0 };
			int pair = 0;
			root_mode = PE_parse_boot_argn("rd", rd, sizeof(rd)) &&
			    (!strcmp(rd, "a8file") || (!strcmp(rd, "md0") &&
			    PE_parse_boot_argn("a8pair", &pair, sizeof(pair)) && pair == 1)) ? 1 : -1;
		}
		if (root_mode == 1) {
			if (!first) {
				first = 1;
				sweet_early_mark(300, code == SYS_mprotect ?
				    "iOS PID 1 first syscall mprotect" : "iOS PID 1 first BSD syscall");
			}
			if (!checked && code == SYS_shared_region_check_np) {
				checked = 1;
				sweet_early_mark(301, "iOS PID 1 shared region check");
			}
			if (!mapped && code == SYS_shared_region_map_and_slide_2_np) {
				mapped = 1;
				sweet_early_mark(302, "iOS PID 1 cache map requested");
			}
			if (!aborted && code == SYS_abort_with_payload) {
				aborted = 1;
				sweet_early_mark(304, "iOS PID 1 abort_with_payload");
			}
		}
	}
	if (pid > 1 && !strcmp(proc->p_comm, "a8launchd")) {
		static int first, cache, mapped, aborted;
		char a8_rd[16] = { 0 };
		if (PE_parse_boot_argn("rd", a8_rd, sizeof(a8_rd)) && !strcmp(a8_rd, "a8hfsx")) {
			if (!first) {
				first = 1;
				sweet_early_mark(286, "a8launchd first BSD syscall");
			}
			if (!cache && code == SYS_shared_region_check_np) {
				cache = 1;
				sweet_early_mark(287, "child shared region check entered");
			}
			if (!mapped && code == SYS_shared_region_map_and_slide_2_np) {
				mapped = 1;
				sweet_early_mark(288, "child shared cache map requested");
			}
			if (!aborted && code == SYS_abort_with_payload) {
				aborted = 1;
				sweet_early_mark(289, "child abort_with_payload entered");
			}
		}
	}

#ifdef CONFIG_IOCOUNT_TRACE
"""),
        ("\terror = (*(callp->sy_call))(proc, &uthread->uu_arg[0], &(uthread->uu_rval[0]));\n"
         "\tAUDIT_SYSCALL_EXIT(code, proc, uthread, error);\n",
         r"""	error = (*(callp->sy_call))(proc, &uthread->uu_arg[0], &(uthread->uu_rval[0]));
	/* Observe the first policy calls and root query without changing
	 * arguments, return values or policy handling. */
	if (pid == 1 && (code == SYS___mac_syscall || code == SYS_fsctl ||
	    code == SYS_statfs64 || code == SYS_open || code == SYS_fcntl || code == SYS_mmap ||
	    code == SYS_openat || code == SYS_pread || code == SYS_bsdthread_register ||
	    code == SYS_posix_spawn || code == SYS_kqueue || code == SYS_fstat64 ||
	    code == SYS_fsgetpath || code == SYS_fsgetpath_ext || code == SYS_shared_region_check_np)) {
		static unsigned int mac_count, root_seen, stats_seen, opened, cache_seen, sig_seen;
		int pair = 0;
		if (PE_parse_boot_argn("a8pair", &pair, sizeof(pair)) && pair == 1) {
			if (code == SYS___mac_syscall && mac_count < 2) {
				++mac_count;
				sweet_early_mark(mac_count == 1 ? 492 : 493, error == ENOPOLICY ?
				    "v60 MAC syscall ENOPOLICY" : error == 0 ?
				    "v60 MAC syscall OK" : "v60 MAC syscall error");
			}
			if (!root_seen && code == SYS_fsctl && uthread->uu_arg[1] == 0x40084a6aU) {
				root_seen = 1;
				sweet_early_mark(494, error == ENOTTY ? "v61 root status ENOTTY" :
				    error == ENOTSUP ? "v60 root status ENOTSUP" :
				    error == 0 ? "v60 root status returned OK" : "v60 root status error");
			}
			if (root_seen && !stats_seen && code == SYS_statfs64) {
				stats_seen = 1;
				sweet_early_mark(495, !error ? "v61 PID 1 statfs64 OK" :
				    error == ENOTSUP ? "v61 statfs64 ENOTSUP" : "v61 statfs64 error");
			}
			if (stats_seen && !cache_seen && code == SYS_open) {
				static const char directory[] = "/System/Library/Caches/com.apple.dyld/";
				char path[sizeof(directory)];
				size_t copied = 0;
				if (copyinstr(uthread->uu_arg[0], path, sizeof(path), &copied) == 0 &&
				    copied == sizeof(path) && !memcmp(path, directory, sizeof(path))) {
					cache_seen = 1;
					sweet_early_mark(497, error == ENOENT ? "v61 dyld cache directory ENOENT" :
					    !error ? "v61 dyld cache directory OK" : "v61 dyld cache directory error");
				}
			}
			if (cache_seen && !sig_seen && code == SYS_fstat64 && !error) {
				/* Only observe the public device and file numbers returned by
				 * fstat64. dyld copies these into the shared region. */
				struct { uint32_t dev, mode_links; uint64_t ino; } ids;
				if (!copyin(uthread->uu_arg[1], (char *)&ids, sizeof(ids))) {
					a8_pid1_value(555, "v69 cache st_dev", ids.dev);
					a8_pid1_value(556, "v69 cache st_ino", ids.ino);
				}
			}
			if (sig_seen) {
				static unsigned int path_seen, region_seen;
				if (!region_seen && code == SYS_shared_region_check_np) {
					region_seen = 1;
					a8_pid1_value(557, "v69 region check errno", (uint32_t)error);
				}
				if (!path_seen && (code == SYS_fsgetpath || code == SYS_fsgetpath_ext)) {
					path_seen = 1;
					a8_pid1_value(558, "v69 fsgetpath errno", (uint32_t)error);
				}
			}
			/* Observe the first F_ADDFILESIGS_RETURN after the directory lookup. */
			if (cache_seen && code == SYS_fcntl && uthread->uu_arg[1] == 97) {
				static unsigned int requests, failed;
				++requests;
				if (error && !failed) {
					failed = 1;
					a8_pid1_value(540, "v67 cache call", requests);
					a8_pid1_value(541, "v67 fcntl errno", (uint32_t)error);
				}
				if (requests == 43 && !failed) {
					sweet_early_mark(542, "v67 43 cache calls returned OK");
				}
			}
			if (cache_seen && !sig_seen && code == SYS_fcntl && uthread->uu_arg[1] == 97) {
				sig_seen = 1;
				sweet_early_mark(501, !error ? "v62 cache signature call returned OK" :
				    error == EACCES ? "v62 cache signature EACCES" :
				    error == EPERM ? "v62 cache signature EPERM" :
				    error == EINVAL ? "v62 cache signature EINVAL" :
				    error == ENOTSUP ? "v62 cache signature ENOTSUP" :
				    error == EIO ? "v62 cache signature EIO" : "v62 cache signature error");
			}
			if (sig_seen && code == SYS_mmap) {
				static unsigned int calls, failed;
				++calls;
				if (calls == 1 || (error && !failed)) {
					a8_pid1_value(546, "v68 cache mmap call", calls);
					a8_pid1_value(547, "v68 cache mmap errno", (uint32_t)error);
				}
				if (error) failed = 1;
			}
			/* First new error and milestones only. Do not log paths, user
			 * buffers or every successful read during cache startup. */
			if (sig_seen) {
				static unsigned int io_failed, registered, spawned, queued;
				if (error && !io_failed && (code == SYS_openat || code == SYS_pread)) {
					io_failed = 1;
					a8_pid1_value(550, "v68 cache I/O syscall", (uint32_t)code);
					a8_pid1_value(551, "v68 cache I/O errno", (uint32_t)error);
				}
				if (!registered && code == SYS_bsdthread_register) {
					registered = 1;
					a8_pid1_value(552, "v68 bsdthread_register errno", (uint32_t)error);
				}
				if (!queued && code == SYS_kqueue) {
					queued = 1;
					a8_pid1_value(553, "v68 kqueue errno", (uint32_t)error);
				}
				if (!spawned && code == SYS_posix_spawn) {
					spawned = 1;
					a8_pid1_value(554, "v68 first posix_spawn errno", (uint32_t)error);
				}
			}
			if (stats_seen && !opened && code == SYS_open) {
				opened = 1;
				sweet_early_mark(496, !error ? "v61 open after statfs64 OK" :
				    "v61 open after statfs64 error");
			}
		}
	}
	if (pid == 1 && code == SYS_shared_region_map_and_slide_2_np) {
		char rd[16] = { 0 };
		int pair = 0;
		if (PE_parse_boot_argn("rd", rd, sizeof(rd)) &&
		    (!strcmp(rd, "a8file") || (!strcmp(rd, "md0") &&
		    PE_parse_boot_argn("a8pair", &pair, sizeof(pair)) && pair == 1))) {
			if (error) {
				a8_pid1_value(543, "v67 map errno", (uint32_t)error);
			}
			sweet_early_mark(303, !error ? "iOS PID 1 cache map returned OK" :
			    error == EINVAL ? "cache map EINVAL" : error == ENOMEM ?
			    "cache map ENOMEM" : "cache map other error");
		}
	}
	AUDIT_SYSCALL_EXIT(code, proc, uthread, error);
""")
    ])

    prefault = "static void exec_prefault_data(proc_t, struct image_params *, load_result_t *);\n"
    patch(tree, "bsd/kern/kern_exec.c", [
        (prefault, prefault + "static void a8_prefault_dyld(uint64_t base);\n"),
        ("static int\nsysctl_libmalloc_experiments SYSCTL_HANDLER_ARGS", r"""/* Only the fixed 20H392 pair. Materialize the native private pages
 * used by dyld's initial fixups before its first store. Use the same
 * protections as the load commands, without modifying any user bytes.
 * The 16K checksums are diagnostic only, never a trust decision. */
static __attribute__((noinline)) void
a8_prefault_dyld(uint64_t base)
{
	static const uint32_t expected[] = {
		0x82aae298U, 0x6252129eU, 0x833edf03U, 0xfd86cde3U, 0x1eaad156U
	};
	uint8_t buf[256];
	uint32_t mismatch = 0, failed = 0;
	for (unsigned int i = 0; i < 5; ++i) {
		uint64_t page = base + 0x80000 + i * 0x4000;
		vm_prot_t prot = i == 4 ? VM_PROT_READ : (VM_PROT_READ | VM_PROT_WRITE);
		uint32_t crc = ~0U;
		for (unsigned int off = 0; off < 0x4000; off += sizeof(buf)) {
			if (((off & PAGE_MASK) == 0 && vm_fault(current_map(), page + off, prot,
			    FALSE, VM_KERN_MEMORY_NONE, THREAD_UNINT, NULL, 0) != KERN_SUCCESS) ||
			    copyin(page + off, buf, sizeof(buf))) {
				failed |= 1u << i;
				break;
			}
			for (unsigned int j = 0; j < sizeof(buf); ++j) {
				crc ^= buf[j];
				for (unsigned int bit = 0; bit < 8; ++bit) {
					crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320U : 0);
				}
			}
		}
		if (!(failed & (1u << i)) && ~crc != expected[i]) {
			mismatch |= 1u << i;
			a8_pid1_value(512 + i, "v65 page CRC", ~crc);
		}
	}
	if (!failed && !mismatch) {
		sweet_early_mark(517, "v65 dyld fixup pages OK");
	} else {
		a8_pid1_value(518, "v65 failed<<8 | mismatch", (failed << 8) | mismatch);
	}
}

""" + "static int\nsysctl_libmalloc_experiments SYSCTL_HANDLER_ARGS"),
        ("\t/* Avoid immediate VM faults back into kernel */\n\texec_prefault_data(p, imgp, &load_result);\n",
         r"""	/* Avoid immediate VM faults back into kernel */
	exec_prefault_data(p, imgp, &load_result);
	if (proc_pid(p) == 1 && load_result.dynlinker && load_result.entry_point >= 0x151b0 &&
	    load_result.all_image_info_addr == load_result.entry_point - 0x151b0 + 0x8c000) {
		int pair = 0;
		char rd[16] = { 0 };
		if (PE_parse_boot_argn("rd", rd, sizeof(rd)) && !strcmp(rd, "md0") &&
		    PE_parse_boot_argn("a8pair", &pair, sizeof(pair)) && pair == 1) {
			uint64_t base = load_result.entry_point - 0x151b0;
			if (!(base & 0x3fff) && base <= (1ULL << 36) - 0xe4000) {
				a8_pid1_value(544, "v67 VM page bytes", PAGE_SIZE);
				sweet_early_mark(511, "v65 prefault dyld data");
				a8_prefault_dyld(base);
			}
		}
	}
"""),
        ("#include <pexpert/pexpert.h>\n",
         "#include <pexpert/pexpert.h>\n#include <arm64/sweet_early.h>\n"),
        ("\terr = __mac_execve(p, &muap, retval);\n", r"""	char a8_rd[16] = { 0 };
	int a8_child = proc_pid(p) > 1 && proc_ppid(p) == 1 &&
	    PE_parse_boot_argn("rd", a8_rd, sizeof(a8_rd)) && !strcmp(a8_rd, "a8hfsx");
	int a8_init = proc_pid(p) == 1 && PE_parse_boot_argn("rd", a8_rd, sizeof(a8_rd)) &&
	    (!strcmp(a8_rd, "a8file") || !strcmp(a8_rd, "md0"));
	if (a8_child) sweet_early_mark(282, "v41 child execve entered");
	err = __mac_execve(p, &muap, retval);
	if (a8_init) sweet_early_mark(299, err == 0 ? "iOS PID 1 exec returned success" :
	    err == ENOENT ? "iOS PID 1 exec ENOENT" : err == ENOEXEC ? "iOS PID 1 exec ENOEXEC" :
	    err == EACCES ? "iOS PID 1 exec EACCES" : err == EPERM ? "iOS PID 1 exec EPERM" :
	    err == EBADEXEC ? "iOS PID 1 exec EBADEXEC" : err == EBADARCH ? "iOS PID 1 exec EBADARCH" :
	    err == ENOMEM ? "iOS PID 1 exec ENOMEM" : "iOS PID 1 exec other error");
	if (a8_child) sweet_early_mark(285, err == 0 ? "child execve returned success" :
	    err == ENOENT ? "child execve ENOENT" : err == ENOEXEC ? "child execve ENOEXEC" :
	    err == EACCES ? "child execve EACCES" : err == EPERM ? "child execve EPERM" :
	    err == ENOMEM ? "child execve ENOMEM" : err == EBADEXEC ? "child execve EBADEXEC" :
	    err == EBADARCH ? "child execve EBADARCH" : "child execve other error");
"""),
        # v41 mapped dyld but returned EACCES. Observe the three distinct
        # return sites before the final errno without changing any decisions.
        ("\terror = exec_activate_image(imgp);\n\t/* thread and task ref returned for vfexec case */",
         r"""	char a8_root[16] = { 0 };
	int a8_trace = PE_parse_boot_argn("rd", a8_root, sizeof(a8_root)) &&
	    ((proc_pid(p) == 1 && (!strcmp(a8_root, "a8file") || !strcmp(a8_root, "md0"))) ||
	    (proc_pid(p) > 1 && proc_ppid(p) == 1 && !strcmp(a8_root, "a8hfsx")));
#if XNU_TARGET_OS_IOS && XNU_PLATFORM_iPhoneOS
	if (a8_trace) sweet_early_mark(313, !strcmp(a8_root, "md0") ?
	    "v45 iPhoneOS md0 control" : "v45 iPhoneOS exec target");
#endif
	error = exec_activate_image(imgp);
	if (a8_trace) sweet_early_mark(310, error == 0 ? "v44 activation returned zero" :
	    error == EACCES ? "v44 activation EACCES" : error == ENOENT ?
	    "v44 activation ENOENT" : "v44 activation other error");
	/* thread and task ref returned for vfexec case */"""),
        ("\t\texec_resettextvp(p, imgp);\n\t\terror = process_signature(p, imgp);\n",
         r"""		exec_resettextvp(p, imgp);
		error = process_signature(p, imgp);
		if (a8_trace) sweet_early_mark(311, error == 0 ? "process_signature returned zero" :
		    error == EACCES ? "process_signature EACCES" : "process_signature other error");
"""),
        ("\t\terror = proc_transstart(p, 0, 0);\n\t}\n\n\tif (!error) {\n\t\ttask_bank_init(new_task);",
         r"""		error = proc_transstart(p, 0, 0);
		if (a8_trace) sweet_early_mark(312, error == 0 ? "proc_transstart returned zero" :
		    error == EACCES ? "proc_transstart EACCES" : "proc_transstart other error");
	}

	if (!error) {
		task_bank_init(new_task);"""),
        ("\treturn execve(p, &init_exec_args, retval);\n",
         "\tsweet_early_mark(239, \"calling init execve\");\n"
         "\terror = execve(p, &init_exec_args, retval);\n"
         "\tsweet_early_mark(240, \"init execve returned\");\n"
         "\treturn error;\n"),
        ("\t(void) mach_vm_allocate_kernel(map, &scratch_addr, map_page_size, VM_FLAGS_ANYWHERE, VM_KERN_MEMORY_NONE);\n",
         "\tkern_return_t alloc_result;\n"
         "\tsweet_early_mark(237, \"load_init_program entered\");\n"
         "\talloc_result = mach_vm_allocate_kernel(map, &scratch_addr, map_page_size, VM_FLAGS_ANYWHERE, VM_KERN_MEMORY_NONE);\n"
         "\tif (alloc_result != KERN_SUCCESS) {\n"
         "\t\tsweet_early_mark(238, \"init scratch allocation failed\");\n"
         "\t\tpanic(\"load_init_program: scratch allocation failed (%d)\", alloc_result);\n"
         "\t}\n"
         "\tsweet_early_mark(238, \"init scratch page allocated\");\n")
    ])

    # bsdinit_task() is entered from the first BSD AST, not directly from the
    # bootstrap thread. Trace this one-shot gate so a missing PID 1 trace can
    # be separated from a failure inside load_init_program()/execve().
    patch(tree, "bsd/kern/kern_sig.c", [
        ("#include <sys/signalvar.h>\n",
         "#include <arm64/sweet_early.h>\n#include <sys/signalvar.h>\n"),
        ("\tif (!bsd_init_done) {\n"
         "\t\tbsd_init_done = 1;\n"
         "\t\tbsdinit_task();\n"
         "\t}\n",
         "\tif (!bsd_init_done) {\n"
         "\t\tsweet_early_mark(241, \"BSD init AST gate entered\");\n"
         "\t\tbsd_init_done = 1;\n"
         "\t\tsweet_early_mark(242, \"calling bsdinit_task from AST\");\n"
         "\t\tbsdinit_task();\n"
         "\t\tsweet_early_mark(243, \"bsdinit_task returned to AST\");\n"
         "\t}\n")
    ])

    # ARM64 copyinstr writes *lencopied even on failure. A NULL fourth
    # argument panicked v37 before the first console open reached VFS.
    patch(tree, "bsd/vfs/vfs_syscalls.c", [
        ("#include <sys/stdio.h>\n",
         "#include <arm64/sweet_early.h>\n#include <sys/stdio.h>\n"),
        ("open_nocancel(__unused proc_t p, struct open_nocancel_args *uap,\n"
         "    int32_t *retval)\n{\n"
         "\treturn openat_internal(vfs_context_current(), uap->path, uap->flags,\n"
         "\t           uap->mode, AT_FDCWD, UIO_USERSPACE, retval);\n}\n",
         "open_nocancel(proc_t p, struct open_nocancel_args *uap,\n"
         "    int32_t *retval)\n{\n"
         "\tstatic int console_seen;\n"
         "\tchar path[sizeof(\"/dev/console\")], rd[16] = { 0 };\n"
         "\tsize_t copied = 0;\n"
         "\tint trace_pid1 = !console_seen && p != NULL && proc_pid(p) == 1 &&\n"
         "\t    PE_parse_boot_argn(\"rd\", rd, sizeof(rd)) &&\n"
         "\t    (!strcmp(rd, \"md0\") || !strcmp(rd, \"a8hfsx\")) &&\n"
         "\t    copyinstr(uap->path, path, sizeof(path), &copied) == 0 &&\n"
         "\t    copied == sizeof(path) && memcmp(path, \"/dev/console\", sizeof(path)) == 0;\n"
         "\tint error;\n\n"
         "\tif (trace_pid1) console_seen = 1;\n"
         "\tif (trace_pid1) sweet_early_mark(244, !strcmp(rd, \"a8hfsx\") ?\n"
         "\t    \"v41 eMMC PID 1 console open entered\" : \"v39 PID 1 console open entered\");\n"
         "\terror = openat_internal(vfs_context_current(), uap->path, uap->flags,\n"
         "\t           uap->mode, AT_FDCWD, UIO_USERSPACE, retval);\n"
         "\tif (trace_pid1) sweet_early_mark(245, error == 0 ?\n"
         "\t    \"PID 1 console open succeeded\" : \"PID 1 console open failed\");\n"
         "\treturn error;\n}\n")
    ])

    # Match the heartbeat and storage result by exact messages, never order.
    patch(tree, "bsd/kern/sys_generic.c", [
        ("#include <security/mac_framework.h>\n",
         "#include <security/mac_framework.h>\n#include <security/mac_internal.h>\n"),
        ("#include <sys/systm.h>\n",
         "#include <sys/systm.h>\n#include <arm64/sweet_early.h>\n#include <pexpert/pexpert.h>\n"),
        ("write_nocancel(struct proc *p, struct write_nocancel_args *uap, user_ssize_t *retval)\n{\n"
         "\treturn write_internal(p, uap->fd, uap->cbuf, uap->nbyte, (off_t)-1, 0,\n"
         "\t           NULL, retval);\n}\n",
         "write_nocancel(struct proc *p, struct write_nocancel_args *uap, user_ssize_t *retval)\n{\n"
         r"""	static unsigned int seen;
	static int heartbeat, result, resumed, finished, waiting;
	char message[32], rd[16] = { 0 };
	int first = 0, tick = 0, child_fork = 0;
	const char *status = NULL;
	const char *lookup = NULL, *child = NULL, *hx = NULL;
	unsigned int hx_stage = 0;
	unsigned int amfi_stage = 0;
	if (!finished && seen < 96 && p && proc_pid(p) == 1 &&
	    PE_parse_boot_argn("rd", rd, sizeof(rd)) &&
	    (!strcmp(rd, "md0") || !strcmp(rd, "a8hfsx"))) {
		first = ++seen == 1;
		if (uap->nbyte <= sizeof(message) &&
		    copyin(uap->cbuf, message, uap->nbyte) == 0) {
#define A8_MATCH(s) (uap->nbyte == sizeof(s) - 1 && memcmp(message, s, sizeof(s) - 1) == 0)
			tick = A8_MATCH("A530N PID 1: heartbeat\n");
			int fixture = !strcmp(rd, "a8hfsx");
			if (A8_MATCH("A8 HFSX CASE PASS\n")) lookup = fixture ? "v41 HFSX CASE PASS" : "v39 HFSX CASE PASS";
			if (!fixture && A8_MATCH("A8 MD0 CASE PASS\n")) lookup = "v45 MockFS lookup PASS";
			if (!fixture && A8_MATCH("A8 MD0 CASE FAIL\n")) lookup = "v45 MockFS lookup failed";
			if (A8_MATCH("A8 HFSX CASE FOLDED\n")) lookup = fixture ? "v41 HFSX CASE FOLDED" : "v39 HFSX CASE FOLDED";
			if (A8_MATCH("A8 HFSX EXACT FAIL\n")) lookup = fixture ? "v41 HFSX EXACT FAIL" : "v39 HFSX EXACT FAIL";
			if (A8_MATCH("A8 HFSX LOOKUP ERROR\n")) lookup = fixture ? "v41 HFSX LOOKUP ERROR" : "v39 HFSX LOOKUP ERROR";
			if (fixture) {
				if (A8_MATCH("A8 CHILD FORK OK\n")) {
					child = "PID 1 fork succeeded";
					child_fork = 1;
				}
				if (A8_MATCH("A8 CHILD FORK FAIL\n")) child = "PID 1 fork failed";
				if (A8_MATCH("A8 CHILD EXITED\n")) child = "child exited and reaped";
				if (A8_MATCH("A8 CHILD SIGNAL\n")) child = "child signaled and reaped";
				if (A8_MATCH("A8 CHILD WAIT FAIL\n")) child = "PID 1 wait4 failed";
				if (A8_MATCH("A8 VFS TEXT 4K PASS\n")) status = "PID 1 root file 4K PASS";
				if (A8_MATCH("A8 VFS OPEN FAIL\n")) status = "PID 1 root file open failed";
				if (A8_MATCH("A8 VFS READ FAIL\n")) status = "PID 1 root file read failed";
				if (A8_MATCH("A8 VFS DATA MISMATCH\n")) status = "PID 1 root file mismatch";
			} else {
				if (A8_MATCH("A8HX 01\n")) { hx_stage = 349; hx = "v56 PID 1 launchd read PASS"; }
				if (A8_MATCH("A8HX 02\n")) { hx_stage = 350; hx = "v56 PID 1 dyld open OK"; }
				if (A8_MATCH("A8HX 03\n")) { hx_stage = 351; hx = "v56 PID 1 dyld mapped read-only"; }
				if (A8_MATCH("A8HX 04\n")) { hx_stage = 352; hx = "v56 dyld read and mmap PASS"; }
				if (A8_MATCH("A8HX 05\n")) { hx_stage = 354; hx = "v56 cache survey started"; }
				if (A8_MATCH("A8HX 06\n")) { hx_stage = 355; hx = "v56 cache table 42 entries OK"; }
				if (A8_MATCH("A8HX 07\n")) { hx_stage = 356; hx = "v56 cache through 28 OK"; }
				if (A8_MATCH("A8HX 08\n")) { hx_stage = 357; hx = "v56 43 files 51 ranges PASS"; }
				if (A8_MATCH("A8HX 09\n")) { hx_stage = 358; hx = "v56 main cache unmapped and closed"; }
				if (A8_MATCH("A8HX 10\n")) { hx_stage = 359; hx = "v56 36 library headers 38 pages PASS"; }
				if (A8_MATCH("A8HX 11\n")) { hx_stage = 360; hx = "v56 cache munmap EINVAL"; }
				if (A8_MATCH("A8V 361\n")) { hx_stage = 361; hx = "v56 region query ENOMEM"; }
				if (A8_MATCH("A8V 362\n")) { hx_stage = 362; hx = "v56 region query EINVAL"; }
				if (A8_MATCH("A8V 363\n")) { hx_stage = 363; hx = "v56 region query returned address"; }
				if (A8_MATCH("A8V 364\n")) { hx_stage = 364; hx = "v56 region query unexpected result"; }
				if (A8_MATCH("A8V 365\n")) { hx_stage = 365; hx = "v56 private cache space reserved"; }
				if (A8_MATCH("A8V 366\n")) { hx_stage = 366; hx = "v56 51 ranges live after close"; }
				if (A8_MATCH("A8V 367\n")) { hx_stage = 367; hx = "v56 102 range edges PASS"; }
				if (A8_MATCH("A8V 368\n")) { hx_stage = 368; hx = "v56 173 segments 119 windows PASS"; }
				if (A8_MATCH("A8V 369\n")) { hx_stage = 369; hx = "v56 private cache released"; }
				if (A8_MATCH("A8V 370\n")) { hx_stage = 370; hx = "v56 region state stable PASS"; }
				if (A8_MATCH("A8V 371\n")) { hx_stage = 371; hx = "v56 cache reservation failed"; }
				if (A8_MATCH("A8V 372\n")) { hx_stage = 372; hx = "v56 invalid private layout"; }
				if (A8_MATCH("A8V 373\n")) { hx_stage = 373; hx = "v56 range CRC failed"; }
				if (A8_MATCH("A8V 374\n")) { hx_stage = 374; hx = "v56 segment CRC failed"; }
				if (A8_MATCH("A8V 375\n")) { hx_stage = 375; hx = "v56 private release failed"; }
				if (A8_MATCH("A8V 376\n")) { hx_stage = 376; hx = "v56 region state changed"; }
				if (A8_MATCH("A8V 377\n")) { hx_stage = 377; hx = "v56 private layout starting"; }
				if (A8_MATCH("A8D 378\n")) {
#if CONFIG_MACF
					hx_stage = 379;
					amfi_stage = 487;
					hx = "v56 Sandbox policy absent";
					MAC_POLICY_ITERATE({
						if (strcmp(mpc->mpc_name, "AMFI") == 0 && amfi_stage != 489) {
							amfi_stage = mpc->mpc_ops->mpo_policy_syscall ? 489 : 488;
						}
						if (strcmp(mpc->mpc_name, "Sandbox") == 0) {
							if (mpc->mpc_ops->mpo_policy_syscall != NULL) {
								hx_stage = 378;
								hx = "v56 Sandbox syscall registered";
							} else if (hx_stage != 378) {
								hx_stage = 380;
								hx = "v56 Sandbox lacks syscall";
							}
						}
					});
#else
					hx_stage = 381;
					hx = "v56 MAC framework unavailable";
#endif
				}
				if (A8_MATCH("A8D 382\n")) { hx_stage = 382; hx = "v56 startup checks entered"; }
				if (A8_MATCH("A8D 383\n")) { hx_stage = 383; hx = "v56 commpage 4K kernel 16K user"; }
				if (A8_MATCH("A8D 384\n")) { hx_stage = 384; hx = "v56 commpage 16K kernel 16K user"; }
				if (A8_MATCH("A8D 385\n")) { hx_stage = 385; hx = "v56 commpage unexpected shifts"; }
				if (A8_MATCH("A8D 386\n")) { hx_stage = 386; hx = "v56 mprotect and release PASS"; }
				if (A8_MATCH("A8D 387\n")) { hx_stage = 387; hx = "v56 scratch mmap failed"; }
				if (A8_MATCH("A8D 388\n")) { hx_stage = 388; hx = "v56 scratch mprotect or data failed"; }
				if (A8_MATCH("A8D 389\n")) { hx_stage = 389; hx = "v56 scratch release failed"; }
				if (A8_MATCH("A8D 390\n")) { hx_stage = 390; hx = "v56 task and reply ports OK"; }
				if (A8_MATCH("A8D 391\n")) { hx_stage = 391; hx = "v56 Mach port acquisition failed"; }
				if (A8_MATCH("A8D 392\n")) { hx_stage = 392; hx = "v56 thread ID and TLS restore PASS"; }
				if (A8_MATCH("A8D 393\n")) { hx_stage = 393; hx = "v56 thread ID failed"; }
				if (A8_MATCH("A8D 394\n")) { hx_stage = 394; hx = "v56 thread TLS round trip failed"; }
				if (A8_MATCH("A8D 395\n")) { hx_stage = 395; hx = "v56 Mach VM allocation OK"; }
				if (A8_MATCH("A8D 396\n")) { hx_stage = 396; hx = "v56 Mach VM allocation failed"; }
				if (A8_MATCH("A8D 397\n")) { hx_stage = 397; hx = "v56 guard and data PASS"; }
				if (A8_MATCH("A8D 398\n")) { hx_stage = 398; hx = "v56 guard or data failed"; }
				if (A8_MATCH("A8D 399\n")) { hx_stage = 399; hx = "v56 Mach VM release failed"; }
				if (A8_MATCH("A8D 445\n")) { hx_stage = 445; hx = "v56 VM and temporary rights released"; }
				if (A8_MATCH("A8D 446\n")) { hx_stage = 446; hx = "v56 reply receive release failed"; }
				if (A8_MATCH("A8D 447\n")) { hx_stage = 447; hx = "v56 launchd F_GETPATH PASS"; }
				if (A8_MATCH("A8D 448\n")) { hx_stage = 448; hx = "v56 launchd reopen failed"; }
				if (A8_MATCH("A8D 449\n")) { hx_stage = 449; hx = "v56 launchd F_GETPATH ENOENT"; }
				if (A8_MATCH("A8D 450\n")) { hx_stage = 450; hx = "v56 launchd F_GETPATH error"; }
				if (A8_MATCH("A8D 451\n")) { hx_stage = 451; hx = "v56 launchd path mismatch"; }
				if (A8_MATCH("A8D 452\n")) { hx_stage = 452; hx = "v56 launchd close failed"; }
				if (A8_MATCH("A8D 453\n")) { hx_stage = 453; hx = "v56 startup checks PASS"; }
				if (A8_MATCH("A8D 454\n")) { hx_stage = 454; hx = "v56 PID 1 check failed"; }
				if (A8_MATCH("A8D 455\n")) { hx_stage = 455; hx = "v56 SpringBoard read CRC and EOF PASS"; }
				if (A8_MATCH("A8D 456\n")) { hx_stage = 456; hx = "v56 SpringBoard open failed"; }
				if (A8_MATCH("A8D 457\n")) { hx_stage = 457; hx = "v56 SpringBoard read or CRC failed"; }
				if (A8_MATCH("A8D 458\n")) { hx_stage = 458; hx = "v56 SpringBoard close failed"; }
				if (A8_MATCH("A8D 459\n")) { hx_stage = 459; hx = "v56 task send reference balanced"; }
				if (A8_MATCH("A8D 460\n")) { hx_stage = 460; hx = "v56 task reference mismatch"; }
				if (A8_MATCH("A8D 461\n")) { hx_stage = 461; hx = "v56 task send release failed"; }
				if (A8_MATCH("A8D 462\n")) { hx_stage = 462; hx = "v56 Mach task_info PID 1 PASS"; }
				if (A8_MATCH("A8D 463\n")) { hx_stage = 463; hx = "v56 Mach task_info transport failed"; }
				if (A8_MATCH("A8D 464\n")) { hx_stage = 464; hx = "v56 Mach task_info reply invalid"; }
				if (A8_MATCH("A8D 465\n")) { hx_stage = 465; hx = "v56 Mach task_info PID mismatch"; }
				if (A8_MATCH("A8D 466\n")) { hx_stage = 466; hx = "v56 Mach VM released"; }
				if (A8_MATCH("A8D 467\n")) { hx_stage = 467; hx = "v56 reply receive released"; }
				if (A8_MATCH("A8D 468\n")) { hx_stage = 468; hx = "v56 Mach task_info request"; }
				if (A8_MATCH("A8D 469\n")) { hx_stage = 469; hx = "v56 task send release invalid capability"; }
				if (A8_MATCH("A8D 470\n")) { hx_stage = 470; hx = "v56 reply release invalid right"; }
				/* A8C nnr: 400 + member, 443/444 for sample aggregates. */
				if (uap->nbyte == 8 && !memcmp(message, "A8C ", 4) &&
				    message[4] >= '0' && message[4] <= '4' &&
				    message[5] >= '0' && message[5] <= '9' && message[7] == '\n') {
					unsigned int member = (unsigned int)(message[4] - '0') * 10u +
					    (unsigned int)(message[5] - '0');
					if (member <= 42) {
						hx_stage = 400 + member;
						switch (message[6]) {
						case '1': hx = "v56 cache open failed"; break;
						case '2': hx = "v56 cache header or table failed"; break;
						case '3': hx = "v56 cache pread failed"; break;
						case '4': hx = "v56 cache mmap failed"; break;
						case '5': hx = "v56 cache page mismatch"; break;
						case '6': hx = "v56 cache munmap failed"; break;
						case '7': hx = "v56 cache close failed"; break;
						}
					} else if (member == 43 && message[6] == '8') {
						hx_stage = 443;
						hx = "v56 cache count or CRC failed";
					} else if (member == 44 && message[6] == '8') {
						hx_stage = 444;
						hx = "v56 library count or CRC failed";
					}
				}
				if (A8_MATCH("A8HX E1\n")) { hx_stage = 353; hx = "v56 launchd open failed"; }
				if (A8_MATCH("A8HX E2\n")) { hx_stage = 353; hx = "v56 launchd read or EOF failed"; }
				if (A8_MATCH("A8HX E3\n")) { hx_stage = 353; hx = "v56 dyld open failed"; }
				if (A8_MATCH("A8HX E4\n")) { hx_stage = 353; hx = "v56 dyld mmap failed"; }
				if (A8_MATCH("A8HX E5\n")) { hx_stage = 353; hx = "v56 dyld read or EOF failed"; }
				if (A8_MATCH("A8HX E6\n")) { hx_stage = 353; hx = "v56 CRC, mapping or tail mismatch"; }
				if (A8_MATCH("A8HX E7\n")) { hx_stage = 353; hx = "v56 dyld munmap failed"; }
				if (A8_MATCH("A8HX E8\n")) { hx_stage = 353; hx = "v56 file close failed"; }

				if (A8_MATCH("A8 eMMC BOOT 4K PASS\n")) status = "PID 1 BOOT 4K PASS";
				if (A8_MATCH("A8 eMMC OPEN FAIL\n")) status = "PID 1 eMMC OPEN FAIL";
				if (A8_MATCH("A8 eMMC READ FAIL\n")) status = "PID 1 eMMC READ FAIL";
				if (A8_MATCH("A8 eMMC DATA MISMATCH\n")) status = "PID 1 BOOT DATA MISMATCH";
			}
#undef A8_MATCH
		}
	}
	if (first) {
#if defined(ARM64_BOARD_CONFIG_A5XELTE)
		extern void jackpotlte_emmc_report_probe(void);
		jackpotlte_emmc_report_probe();
#endif
		sweet_early_mark(246, "PID 1 first console write entered");
	}
	if (tick && !heartbeat) sweet_early_mark(250, "PID 1 heartbeat write entered");
	int error = write_internal(p, uap->fd, uap->cbuf, uap->nbyte, (off_t)-1, 0,
	    NULL, retval);
	int ok = error == 0 && (user_size_t)*retval == uap->nbyte;
	if (first) sweet_early_mark(247, ok ?
	    "PID 1 first console write succeeded" : "PID 1 first console write failed");
	if (tick && !heartbeat) {
		sweet_early_mark(251, ok ? "PID 1 heartbeat write succeeded" : "PID 1 heartbeat write failed");
		heartbeat = 1;
	}
	if (lookup) sweet_early_mark(271, ok ? lookup :
	    !strcmp(rd, "a8hfsx") ? "v41 lookup report write failed" : "v39 lookup report write failed");
	if (hx) sweet_early_mark(ok ? hx_stage : 353, ok ? hx : "v56 PID 1 report write failed");

	if (ok && amfi_stage) {
		switch (amfi_stage) {
		case 487: sweet_early_mark(487, "v59 AMFI policy absent"); break;
		case 488: sweet_early_mark(488, "v59 AMFI lacks syscall"); break;
		case 489: sweet_early_mark(489, "v59 AMFI syscall registered"); break;
		}
	}
	if (status && !result) {
		sweet_early_mark(!strcmp(rd, "a8hfsx") ? 280 : 269, ok ? status : "PID 1 result write failed");
		result = 1;
	} else if (child) {
		int fork_report = !resumed && !waiting;
		sweet_early_mark(fork_report ? 281 : 290, ok ? child : "PID 1 child report write failed");
		waiting = fork_report && child_fork;
		if (!fork_report) finished = 1;
	} else if (tick && result && !resumed) {
#if defined(A5XELTE)
		switch (a8_display_status()) {
		case 471:
			sweet_early_mark(471, "v57 A8Display row readback OK");
			if (!a8_display_match()) {
				sweet_early_mark(478, "v58 framebuffer match failed");
				break;
			}
			sweet_early_mark(477, "v58 IOMobileFramebuffer matched A8");
			sweet_early_mark(479, "v59 full frame starting");
			switch (a8_surface_check()) {
			case 480: sweet_early_mark(480, "v59 full frame readback OK"); break;
			case 481: sweet_early_mark(481, "v59 surface allocation failed"); break;
			case 482: sweet_early_mark(482, "v59 frame capture failed"); break;
			case 483: sweet_early_mark(483, "v59 full frame transfer failed"); break;
			case 484: sweet_early_mark(484, "v59 frame compare failed"); break;
			case 486: sweet_early_mark(486, "v59 frame changed before transfer"); break;
			default: sweet_early_mark(485, "v59 surface unavailable"); break;
			}
			break;
		case 472: sweet_early_mark(472, "v57 display geometry mismatch"); break;
		case 473: sweet_early_mark(473, "v57 display setup failed"); break;
		case 474: sweet_early_mark(474, "v57 display row check failed"); break;
		case 476: sweet_early_mark(476, "v57 display stopped"); break;
		default: sweet_early_mark(475, "v57 display not ready"); break;
		}
#endif
		sweet_early_mark(270, ok ? "PID 1 heartbeat resumed" : "PID 1 next heartbeat failed");
		resumed = 1;
		if (!waiting) finished = 1;
	}
	return error;
}
"""),
        ("select_nocancel(struct proc *p, struct select_nocancel_args *uap, int32_t *retval)\n{\n"
         "\tuint64_t timeout = 0;\n",
         "select_nocancel(struct proc *p, struct select_nocancel_args *uap, int32_t *retval)\n{\n"
         "\tstatic int pid1_select_seen;\n"
         "\tint trace_pid1_select = 0;\n"
         "\tint err;\n"
         "\tuint64_t timeout = 0;\n\n"
         "\tif (p != NULL && proc_pid(p) == 1 && !pid1_select_seen) {\n"
         "\t\tpid1_select_seen = 1;\n"
         "\t\ttrace_pid1_select = 1;\n"
         "\t\tsweet_early_mark(248, \"PID 1 first sleep entered\");\n"
         "\t}\n"),
        ("\t\tint err;\n\t\tstruct timeval atv;\n",
         "\t\tstruct timeval atv;\n"),
        ("\t\tif (err) {\n\t\t\treturn err;\n\t\t}\n\n"
         "\t\tif (itimerfix(&atv)) {\n\t\t\terr = EINVAL;\n\t\t\treturn err;\n\t\t}\n",
         "\t\tif (err) {\n"
         "\t\t\tif (trace_pid1_select) sweet_early_mark(249, \"PID 1 sleep returned early\");\n"
         "\t\t\treturn err;\n\t\t}\n\n"
         "\t\tif (itimerfix(&atv)) {\n\t\t\terr = EINVAL;\n"
         "\t\t\tif (trace_pid1_select) sweet_early_mark(249, \"PID 1 sleep returned early\");\n"
         "\t\t\treturn err;\n\t\t}\n"),
        ("\treturn select_internal(p, uap, timeout, retval);\n}\n\nint\npselect(",
         "\terr = select_internal(p, uap, timeout, retval);\n"
         "\tif (trace_pid1_select) sweet_early_mark(249, \"PID 1 first sleep returned\");\n"
         "\treturn err;\n}\n\nint\npselect(")
    ])

    patch(tree, "iokit/bsddev/IOKitBSDInit.cpp", [
        ("extern \"C\" {\n#include <libkern/amfi/amfi.h>\n",
         "extern \"C\" {\n#include <arm64/sweet_early.h>\n#include <libkern/amfi/amfi.h>\n"),
        ("IOSetRecoveryBoot(bsd_bootfail_mode_t mode, uuid_t volume_uuid, boolean_t reboot)\n{\n",
         "IOSetRecoveryBoot(bsd_bootfail_mode_t mode, uuid_t volume_uuid, boolean_t reboot)\n{\n"
         "\tsweet_early_mark(223, \"recovery function entered\");\n"),
        ("\t\t// Wait for NVRAM to be readable...\n\t\tnvram = OSDynamicCast(IODTNVRAM, IOService::waitForService(\n\t\t\t    IOService::serviceMatching(\"IODTNVRAM\")));\n",
         "\t\t// Wait for NVRAM to be readable...\n"
         "\t\tsweet_early_mark(224, \"IODTNVRAM wait entered\");\n"
         "\t\tnvram = OSDynamicCast(IODTNVRAM, IOService::waitForService(\n\t\t\t    IOService::serviceMatching(\"IODTNVRAM\")));\n"
         "\t\tsweet_early_mark(225, \"IODTNVRAM wait returned\");\n"),
        ("\t\tif (!IOServiceWaitForMatchingResource(\"IONVRAM\", UINT64_MAX)) {\n",
         "\t\tsweet_early_mark(226, \"IONVRAM resource wait entered\");\n"
         "\t\tif (!IOServiceWaitForMatchingResource(\"IONVRAM\", UINT64_MAX)) {\n"),
        ("\t\t// Write the new boot-command to NVRAM, and sync if successful.\n",
         "\t\tsweet_early_mark(227, \"IONVRAM resource wait returned\");\n"
         "\t\t// Write the new boot-command to NVRAM, and sync if successful.\n"),
        ("\tif (reboot) {\n\t\tIOLog(\"\\nAbout to reboot into Recovery!\\n\");\n\t\t(void)PEHaltRestart(kPERestartCPU);\n\t}\n",
         "\tif (reboot) {\n"
         "\t\tIOLog(\"\\nAbout to reboot into Recovery!\\n\");\n"
         "\t\tsweet_early_mark(228, \"recovery restart entered\");\n"
         "\t\t(void)PEHaltRestart(kPERestartCPU);\n"
         "\t\tsweet_early_mark(229, \"recovery restart returned\");\n"
         "\t}\n"),
        ("\t\t\t(void)IOSetRecoveryBoot(BSD_BOOTFAIL_MEDIA_MISSING, NULL, true);\n",
         "\t\t\tsweet_early_mark(222, \"recovery call entered\");\n"
         "\t\t\t(void)IOSetRecoveryBoot(BSD_BOOTFAIL_MEDIA_MISSING, NULL, true);\n"
         "\t\t\tsweet_early_mark(230, \"recovery call returned\");\n"),
        ("\tmatching->setObject(gIOResourceMatchedKey, gIOBSDKey);\n",
         "\tmatching->setObject(gIOResourceMatchedKey, gIOBSDKey);\n"
         "\tsweet_early_mark(208, \"IOBSD resource wait entered\");\n"),
        ("\t} else {\n\t\tIOLog(\"!BSD\\n\");\n\t}\n\tmatching->release();\n\tmatching = NULL;\n",
         "\t} else {\n\t\tIOLog(\"!BSD\\n\");\n\t}\n"
         "\tsweet_early_mark(209, \"IOBSD resource wait returned\");\n"
         "\tmatching->release();\n\tmatching = NULL;\n"),
        ("\t\tOSSafeReleaseNULL(regEntry);\n\t}\n\n//\n//\tSee if we have a RAMDisk property in /chosen/memory-map.",
         "\t\tOSSafeReleaseNULL(regEntry);\n\t}\n"
         "\tsweet_early_mark(210, \"chosen root properties checked\");\n\n//\n//\tSee if we have a RAMDisk property in /chosen/memory-map."),
        ("\n//\n//\tNow check if we are trying to root on a memory device\n//\n",
         "\nsweet_early_mark(211, \"RAMDisk device check complete\");\n"
         "//\n//\tNow check if we are trying to root on a memory device\n//\n"),
        ("\t}\n\n\tif (gIOKitDebug & kIOWaitQuietBeforeRoot) {\n",
         "\t}\n\tsweet_early_mark(212, \"root matching prepared\");\n\n\tif (gIOKitDebug & kIOWaitQuietBeforeRoot) {\n"),
        ("\t\tservice = IOService::waitForService( matching, &t );\n",
         "\t\tsweet_early_mark(213, \"root service wait entered\");\n"
         "\t\tservice = IOService::waitForService( matching, &t );\n"
         "\t\tsweet_early_mark(214, \"root service wait returned\");\n"),
        ("\t\tif ((!service) || (mountAttempts == 10)) {\n",
         "\t\tif ((!service) || (mountAttempts == 10)) {\n"
         "\t\t\tsweet_early_mark(216, \"root service missing path entered\");\n"),
        ("\t\t\tPE_display_icon( 0, \"noroot\");\n",
         "\t\t\tsweet_early_mark(217, \"no-root icon entered\");\n"
         "\t\t\tPE_display_icon( 0, \"noroot\");\n"
         "\t\t\tsweet_early_mark(218, \"no-root icon returned\");\n"),
        ("\t\t\tIOLog( \"Still waiting for root device\\n\" );\n",
         "\t\t\tIOLog( \"Still waiting for root device\\n\" );\n"
         "\t\t\tsweet_early_mark(219, \"root wait log returned\");\n"),
        ("#if XNU_TARGET_OS_OSX && defined(__arm64__)\n\t\t\t// The disk isn't found - have the user pick from System Recovery.\n",
         "\t\t\tsweet_early_mark(220, \"no-root diagnostics complete\");\n"
         "#if XNU_TARGET_OS_OSX && defined(__arm64__)\n"
         "#if defined(ARM64_BOARD_CONFIG_A5XELTE)\n"
         "\t\t\tsweet_early_mark(231, \"A5XELTE: skip NVRAM Recovery reboot\");\n"
         "#else\n"
         "\t\t\t// The disk isn't found - have the user pick from System Recovery.\n"),
        ("\t\t\tsweet_early_mark(230, \"recovery call returned\");\n#elif XNU_TARGET_OS_IOS\n",
         "\t\t\tsweet_early_mark(230, \"recovery call returned\");\n#endif\n#elif XNU_TARGET_OS_IOS\n"),
        ("\t\t\tpanic(\"Failed to mount root device\");\n",
         "\t\t\tsweet_early_mark(221, \"root device panic entered\");\n"
         "\t\t\tpanic(\"Failed to mount root device\");\n"),
        ("\t} while (!service);\n\n\tOSSafeReleaseNULL(matching);\n\n\tif (service && mediaProperty) {\n",
         "\t} while (!service);\n\tsweet_early_mark(215, \"root service selected\");\n"
         "\tOSSafeReleaseNULL(matching);\n\n\tif (service && mediaProperty) {\n")
    ])

    # A530N boots its first root from BSD's physical-memory md0 device. The
    # A5XELTE diagnostic kernel has no IOStorageFamily/IOMedia classes, so
    # retain the donor's SWEET guards for this board as well.
    patch(tree, "iokit/Kernel/IOService.cpp", [
        ("#if !defined(ARM64_BOARD_CONFIG_SWEET)\n\tassert(iomediaClass);\n",
         "#if !defined(ARM64_BOARD_CONFIG_SWEET) && !defined(ARM64_BOARD_CONFIG_A5XELTE)\n"
         "\tassert(iomediaClass);\n"),
        ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n"
         "\t/* SWEET has no IOStorageFamily: without the IOMedia class no media exists to unhide. */\n",
         "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n"
         "\t/* SWEET/A5XELTE RAM-disk boots have no IOStorageFamily or IOMedia class. */\n"),
        ("#if defined(ARM64_BOARD_CONFIG_SWEET)\n"
         "\t/*\n\t * SWEET has no IOStorageFamily, so no service can be a block storage\n",
         "#if defined(ARM64_BOARD_CONFIG_SWEET) || defined(ARM64_BOARD_CONFIG_A5XELTE)\n"
         "\t/*\n\t * SWEET/A5XELTE RAM-disk boots have no IOStorageFamily block driver.\n")
    ])

    patch(tree, "osfmk/vm/vm_init.c", [
        ("#include <vm/vm_init.h>\n", "#include <vm/vm_init.h>\n#include <arm64/sweet_early.h>\n"),
        ("\tvm_page_bootstrap(&start, &end);\n",
         "\tsweet_early_mark(37, \"entering vm_page_bootstrap\");\n\tvm_page_bootstrap(&start, &end);\n\tsweet_early_mark(56, \"vm_page_bootstrap returned\");\n"),
        ("\tzone_bootstrap();\n", "\tzone_bootstrap();\n\tsweet_early_mark(57, \"zone_bootstrap returned\");\n"),
        ("\tvm_object_bootstrap();\n", "\tvm_object_bootstrap();\n\tsweet_early_mark(58, \"vm_object_bootstrap returned\");\n"),
        ("\tvm_retire_boot_pages();\n", "\tvm_retire_boot_pages();\n\tsweet_early_mark(59, \"vm_retire_boot_pages returned\");\n"),
        ("\tvm_map_init();\n", "\tvm_map_init();\n\tsweet_early_mark(60, \"vm_map_init returned\");\n"),
        ("\tkmem_init(start, end);\n", "\tkmem_init(start, end);\n\tsweet_early_mark(61, \"kmem_init returned\");\n"),
        ("\tkernel_startup_initialize_upto(STARTUP_SUB_KMEM);\n",
         "\tkernel_startup_initialize_upto(STARTUP_SUB_KMEM);\n\tsweet_early_mark(62, \"STARTUP_SUB_KMEM completed\");\n"),
        ("\tvm_fault_init();\n", "\tvm_fault_init();\n\tsweet_early_mark(63, \"vm_fault_init returned\");\n"),
        ("\tkernel_startup_initialize_upto(STARTUP_SUB_ZALLOC);\n",
         "\tkernel_startup_initialize_upto(STARTUP_SUB_ZALLOC);\n\tsweet_early_mark(64, \"STARTUP_SUB_ZALLOC completed\");\n")
    ])

    patch(tree, "osfmk/vm/vm_resident.c", [
        ("#include <san/kasan.h>\n", "#include <san/kasan.h>\n#include <arm64/sweet_early.h>\n"),
        ("\tkernel_startup_initialize_upto(STARTUP_SUB_PMAP_STEAL);\n",
         "\tkernel_startup_initialize_upto(STARTUP_SUB_PMAP_STEAL);\n\tsweet_early_mark(38, \"STARTUP_SUB_PMAP_STEAL completed\");\n"),
        ("\tvm_page_buckets = (vm_page_bucket_t *)\n\t    pmap_steal_memory(vm_page_bucket_count *\n\t    sizeof(vm_page_bucket_t), 0);\n",
         "\tvm_page_buckets = (vm_page_bucket_t *)\n\t    pmap_steal_memory(vm_page_bucket_count *\n\t    sizeof(vm_page_bucket_t), 0);\n\tsweet_early_mark(39, \"vm page buckets allocated\");\n"),
        ("\t    sizeof(lck_spin_t), 0);\n",
         "\t    sizeof(lck_spin_t), 0);\n\tsweet_early_mark(40, \"vm page bucket locks allocated\");\n"),
        ("\t}\n\n\tfor (i = 0; i < vm_page_bucket_lock_count; i++) {\n",
         "\t}\n\tsweet_early_mark(41, \"vm page buckets initialized\");\n\n\tfor (i = 0; i < vm_page_bucket_lock_count; i++) {\n"),
        ("\t}\n\n\tvm_tag_init();\n",
         "\t}\n\tsweet_early_mark(42, \"vm page bucket locks initialized\");\n\n\tvm_tag_init();\n"),
        ("\tpmap_startup(&virtual_space_start, &virtual_space_end);\n",
         "\tpmap_startup(&virtual_space_start, &virtual_space_end);\n\tsweet_early_mark(55, \"pmap_startup returned\");\n"),
        ("\tuint_t          low_page_count = 0;\n",
         "\tuint_t          low_page_count = 0;\n\tsweet_early_mark(43, \"pmap_startup entered\");\n"),
        ("\tnpages = (uint_t)(mem_sz / (PAGE_SIZE + sizeof(*vm_pages)));    /* scaled to include the vm_page_ts */\n",
         "\tnpages = (uint_t)(mem_sz / (PAGE_SIZE + sizeof(*vm_pages)));    /* scaled to include the vm_page_ts */\n\tsweet_early_mark(44, \"pmap page count computed\");\n"),
        ("\tvm_pages = (vm_page_t) pmap_steal_freeable_memory(npages * sizeof *vm_pages);\n",
         "\tvm_pages = (vm_page_t) pmap_steal_freeable_memory(npages * sizeof *vm_pages);\n\tsweet_early_mark(45, \"vm_pages array allocated\");\n"),
    ])


if __name__ == "__main__":
    main()
