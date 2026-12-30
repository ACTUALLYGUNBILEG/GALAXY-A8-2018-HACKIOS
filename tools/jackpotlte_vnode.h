/* Boot-only, read-only HFSX diagnostic. Keep the secondary
 * mount for md0 PID 1 only if the kernel self-test succeeds.
 * No mountroot, executable mapping, block mapping or mutation. */
#include <sys/fcntl.h>
#include <sys/mount_internal.h>
#include <sys/ubc.h>
#include <sys/vnode_internal.h>
#include <vfs/vfs_support.h>
#include <vm/vm_protos.h>

static int (**a8_hx_ops)(void *);
static mount_t a8_hx_mp;
static bool a8_hx_active, a8_hx_user;
static vnode_t a8_hx_paging;
static unsigned int a8_hx_pageins;
static struct a8_hx_entry {
	uint32_t cnid;
	uint8_t fork[80];
} a8_hx_entries[56]; /* 0..9 base, 10..52 caches, 53..55 SpringBoard path */

/* Match the complete component, including the two data and linkedit pairs.
 * No arbitrary private-directory lookup is exposed to userspace. */
static unsigned
a8_hx_cache_index(const char *name, size_t len)
{
	static const char stem[] = "dyld_shared_cache_arm64";
	const size_t n = sizeof(stem) - 1;
	if (len < n || memcmp(name, stem, n)) {
		return 0;
	}
	if (len == n) {
		return 10;
	}
	if (len < n + 3 || name[n] != '.' || name[n + 1] < '0' || name[n + 1] > '4' ||
	    name[n + 2] < '0' || name[n + 2] > '9') {
		return 0;
	}
	unsigned member = (unsigned)(name[n + 1] - '0') * 10 + (unsigned)(name[n + 2] - '0');
	if (!member || member > 42) {
		return 0;
	}
	const char *tail = (member == 27 || member == 41) ? ".dylddata" :
	    (member == 28 || member == 42) ? ".dyldlinkedit" : "";
	size_t extra = len - n - 3;
	return extra == strlen(tail) && !memcmp(name + n + 3, tail, extra) ? 10 + member : 0;
}

/* All callers pass a pointer from this driver's immutable entry array. */
static bool
a8_hx_mappable(struct a8_hx_entry *entry)
{
	return entry == &a8_hx_entries[5] || (entry && entry >= &a8_hx_entries[10] &&
	    entry < &a8_hx_entries[53]);
}

static bool
a8_hx_isfile(struct a8_hx_entry *entry)
{
	return entry == &a8_hx_entries[2] || entry == &a8_hx_entries[55] || a8_hx_mappable(entry);
}

static bool
a8_hx_pid1(vfs_context_t ctx)
{
	if (!a8_hx_user || !a8_hx_mp || !ctx) {
		return false;
	}
	proc_t p = vfs_context_proc(ctx);
	return p && proc_pid(p) == 1;
}

static int
a8_hx_create(mount_t mp, struct a8_hx_entry *entry, vnode_t *out)
{
	bool file = a8_hx_isfile(entry);
	struct vnode_fsparam p = {
		.vnfs_mp = mp, .vnfs_vtype = file ? VREG : VDIR,
		.vnfs_str = "a8hx", .vnfs_fsnode = entry,
		.vnfs_markroot = mp == a8_hx_mp && entry == &a8_hx_entries[0],
		.vnfs_vops = a8_hx_ops, .vnfs_filesize = file ? a8_be32(entry->fork + 4) : 0,
		.vnfs_flags = VNFS_CANTCACHE | VNFS_NOCACHE
	};
	return vnode_create(VNCREATE_FLAVOR, VCREATESIZE, &p, out);
}

/* Expose launchd, dyld, SpringBoard and 43 runtime caches. Check each catalog
 * record under the controller lock and keep published records immutable. */
static int
a8_hx_vlookup(struct vnop_lookup_args *ap)
{
	struct a8_hx_entry *dir = vnode_fsnode(ap->a_dvp);
	struct componentname *cn = ap->a_cnp;
	const uint8_t *rec = NULL;
	*ap->a_vpp = NULLVP;
	if (!a8_hx_active || cn->cn_nameiop != LOOKUP ||
	    (!vfs_context_iskernel(ap->a_context) && !a8_hx_pid1(ap->a_context)) ||
	    cn->cn_namelen <= 0 || cn->cn_namelen > 255) {
		return EINVAL;
	}
	unsigned index;
#define A8_CHILD(parent, name) (dir == &a8_hx_entries[parent] && \
	cn->cn_namelen == (int)sizeof(name) - 1 && !memcmp(cn->cn_nameptr, name, sizeof(name) - 1))
	if (A8_CHILD(0, "sbin")) {
		index = 1;
	} else if (A8_CHILD(1, "launchd") || A8_CHILD(1, "Launchd")) {
		index = 2;
	} else if (a8_hx_user && A8_CHILD(0, "usr")) {
		index = 3;
	} else if (a8_hx_user && A8_CHILD(3, "lib")) {
		index = 4;
	} else if (a8_hx_user && A8_CHILD(4, "dyld")) {
		index = 5;
	} else if (a8_hx_user && A8_CHILD(0, "System")) {
		index = 6;
	} else if (a8_hx_user && A8_CHILD(6, "Library")) {
		index = 7;
	} else if (a8_hx_user && A8_CHILD(7, "CoreServices")) {
		index = 53;
	} else if (a8_hx_user && A8_CHILD(53, "SpringBoard.app")) {
		index = 54;
	} else if (a8_hx_user && A8_CHILD(54, "SpringBoard")) {
		index = 55;
	} else if (a8_hx_user && A8_CHILD(7, "Caches")) {
		index = 8;
	} else if (a8_hx_user && A8_CHILD(8, "com.apple.dyld")) {
		index = 9;
	} else if (a8_hx_user && dir == &a8_hx_entries[9]) {
		index = a8_hx_cache_index(cn->cn_nameptr, (size_t)cn->cn_namelen);
		if (!index) {
			return ENOENT;
		}
	} else {
		return ENOENT;
	}
#undef A8_CHILD
	struct a8_hx_entry *child = &a8_hx_entries[index];
	bool file = a8_hx_isfile(child);
	lck_mtx_lock(&jackpotlte_emmc_lock);
	int err = a8_hx_lookup(a8_hx.root, dir->cnid, cn->cn_nameptr,
	    (size_t)cn->cn_namelen, file ? 2 : 1, &rec);
	if (!err && index == 2 && cn->cn_nameptr[0] != 'l') {
		err = EINVAL;
	}
	bool cache = index >= 10 && index < 53;
	if (!err && cache) {
		err = a8_hx_resolve_link(a8_hx.root, &rec);
	}
	if (!err && file && (a8_be32(rec + 32) || a8_be16(rec + 42) != 0100755 ||
	    a8_be32(rec + 44) != (cache ? 2u : 1u) || a8_be32(rec + 88))) {
		err = EINVAL;
	}
	if (!err && file) {
		uint32_t bytes = a8_be32(rec + 92);
		/* Exact 4 KiB page counts from the 20H392 runtime set. */
		static const uint32_t pages[] = {
			96, 27988, 24, 28264, 44, 27964, 92, 28176, 68, 28260, 100,
			28276, 96, 26360, 100, 28100, 112, 23784, 92, 26272, 64, 28108,
			108, 28080, 124, 20412, 60, 45680, 4864, 28208, 124, 25312, 140,
			28268, 156, 28264, 120, 28056, 140, 21224, 136, 25036, 81568
		};
		uint32_t expected = cache ? pages[index - 10] * 4096u :
		    index == 2 ? 541600u : index == 55 ? 112960u : 922912u;
		if (bytes != expected) {
			err = EINVAL;
		}
	}
	if (!err && !a8_be32(rec + 8)) {
		err = EINVAL;
	}
	if (!err && child->cnid) {
		if (child->cnid != a8_be32(rec + 8) ||
		    (file && memcmp(child->fork, rec + 88, sizeof(child->fork)))) {
			err = EIO;
		}
	} else if (!err) {
		child->cnid = a8_be32(rec + 8);
		if (file) {
			memcpy(child->fork, rec + 88, sizeof(child->fork));
		}
	}
	lck_mtx_unlock(&jackpotlte_emmc_lock);
	if (err) {
		return err;
	}
	return a8_hx_create(vnode_mount(ap->a_dvp), child, ap->a_vpp);
}

/* The code-signing path uses vn_rdwr(UIO_SYSSPACE) for one file
 * tail at a time. The 43 pinned 20H392 caches end in 16 KiB-aligned
 * ranges up to 640 KiB. Retain the normal ceiling everywhere else.
 * This only supplies bytes. XNU handles all validation and errors. */
static bool
a8_hx_read_size(struct a8_hx_entry *file, uio_t uio, bool user)
{
	ssize_t count = uio_resid(uio);
	if (count < 0) {
		return false;
	}
	if (file < &a8_hx_entries[10] || file >= &a8_hx_entries[53]) {
		return count <= 4096;
	}
	if (count <= 16384) {
		return true;
	}
	uint32_t bytes = a8_be32(file->fork + 4);
	return !user && count <= 655360 && !((count | bytes) & 16383) && (uint64_t)count < bytes &&
	       uio_offset(uio) == (off_t)(bytes - (uint32_t)count);
}

static int
a8_hx_vread(struct vnop_read_args *ap)
{
	struct a8_hx_entry *file = vnode_fsnode(ap->a_vp);
	uio_t uio = ap->a_uio;
	uint8_t buf[512];
	bool user = uio_isuserspace(uio);
	if (!a8_hx_active || !a8_hx_isfile(file) || uio_rw(uio) != UIO_READ ||
	    (user && !a8_hx_pid1(ap->a_context)) || !a8_hx_read_size(file, uio, user)) {
		return EINVAL;
	}
	bool header = file == &a8_hx_entries[10] && uio_offset(uio) == 0 &&
	    uio_resid(uio) == 16384;
	bool large = uio_resid(uio) > 16384;
	while (uio_resid(uio)) {
		size_t done, n = MIN(sizeof(buf), (size_t)uio_resid(uio));
		lck_mtx_lock(&jackpotlte_emmc_lock);
		int err = a8_hx_read(file->fork, uio_offset(uio), buf, n, &done);
		lck_mtx_unlock(&jackpotlte_emmc_lock);
		if (err || !done) {
			return err;
		}
		err = uiomove((const char *)buf, (int)done, uio);
		if (err || done < n) {
			return err;
		}
	}
	if (header) {
		sweet_early_mark(500, "v62 main cache header 16K read");
	} else if (large) {
		static bool seen;
		if (!__atomic_exchange_n(&seen, true, __ATOMIC_RELAXED)) {
			sweet_early_mark(502, "v63 large kernel cache tail read");
		}
	}
	return 0;
}

/* The kernel samples one launchd page. The read-only mappings can
 * fault clustered runs, including subranges of a larger page list. */
static int
a8_hx_pagein(struct vnop_pagein_args *ap)
{
	upl_t pl = ap->a_pl;
	vm_offset_t addr;
	int err = EIO;
	if (!pl) {
		return EINVAL;
	}
	struct a8_hx_entry *file = vnode_fsnode(ap->a_vp);
	bool sample = a8_hx_paging && ap->a_vp == a8_hx_paging &&
	    file == &a8_hx_entries[2] && ap->a_size == (size_t)PAGE_SIZE && !ap->a_pl_offset;
	bool mapped = a8_hx_user && a8_hx_mappable(file);
	if ((sample || mapped) && a8_hx_active && a8_hx_mp && vnode_mount(ap->a_vp) == a8_hx_mp &&
	    ap->a_f_offset >= 0 && ap->a_f_offset < a8_be32(file->fork + 4) &&
	    !(ap->a_f_offset & 4095) && !(ap->a_pl_offset & 4095) &&
	    ap->a_size && ap->a_size <= 1048576 && !(ap->a_size & 4095) &&
	    ubc_upl_map_range(pl, ap->a_pl_offset, ap->a_size, VM_PROT_DEFAULT, &addr) == KERN_SUCCESS) {
		size_t done = 0;
		size_t n = MIN((size_t)(a8_be32(file->fork + 4) - ap->a_f_offset), ap->a_size);
		uint8_t *page = (uint8_t *)addr;
		lck_mtx_lock(&jackpotlte_emmc_lock);
		err = a8_hx_read(file->fork, ap->a_f_offset, page, n, &done);
		lck_mtx_unlock(&jackpotlte_emmc_lock);
		if (err || done != n) {
			memset(page, 0, ap->a_size);
			err = EIO;
		} else {
			memset(page + n, 0, ap->a_size - n);
		}
		if (ubc_upl_unmap_range(pl, ap->a_pl_offset, ap->a_size) != KERN_SUCCESS) {
			err = EIO;
		}
	}
	if (!(ap->a_flags & UPL_NOCOMMIT)) {
		if (err) {
			ubc_upl_abort_range(pl, ap->a_pl_offset, (upl_size_t)ap->a_size,
			    UPL_ABORT_FREE_ON_EMPTY | UPL_ABORT_ERROR);
		} else if (ubc_upl_commit_range(pl, ap->a_pl_offset, (upl_size_t)ap->a_size,
		    UPL_COMMIT_FREE_ON_EMPTY | UPL_COMMIT_CLEAR_DIRTY) != KERN_SUCCESS) {
			err = EIO;
		}
	}
	if (!err && sample) {
		a8_hx_pageins++;
	}
	return err;
}

static int
a8_hx_vopen(struct vnop_open_args *ap)
{
	struct a8_hx_entry *entry = vnode_fsnode(ap->a_vp);
	bool directory = entry == &a8_hx_entries[9];
	if (!a8_hx_active || vnode_mount(ap->a_vp) != a8_hx_mp ||
	    (!a8_hx_isfile(entry) && !directory) ||
	    (!vfs_context_iskernel(ap->a_context) && !a8_hx_pid1(ap->a_context))) {
		return EACCES;
	}
	if ((ap->a_mode & (FREAD | FWRITE | O_TRUNC)) != FREAD) {
		return EROFS;
	}
	if (directory) {
		sweet_early_mark(498, "v62 dyld cache directory opened");
	} else if (entry == &a8_hx_entries[10]) {
		sweet_early_mark(499, "v62 main cache opened");
	}
	return 0;
}

static int
a8_hx_mmap_check(struct vnop_mmap_check_args *ap)
{
	return a8_hx_pid1(ap->a_context) && ap->a_flags == VM_PROT_READ &&
	    vnode_mount(ap->a_vp) == a8_hx_mp && a8_hx_mappable(vnode_fsnode(ap->a_vp)) ?
	    0 : EACCES;
}

static int
a8_hx_vgetattr(struct vnop_getattr_args *ap)
{
	struct vnode_attr *va = ap->a_vap;
	struct a8_hx_entry *entry = vnode_fsnode(ap->a_vp);
	bool file = a8_hx_isfile(entry);
	if (!a8_hx_active || !entry) {
		return ENXIO;
	}
	VATTR_RETURN(va, va_mode, file ? 0400 : 0500);
	VATTR_RETURN(va, va_uid, 0);
	VATTR_RETURN(va, va_gid, 0);
	VATTR_RETURN(va, va_flags, 0);
	VATTR_RETURN(va, va_nlink, 1);
	VATTR_RETURN(va, va_fileid, entry->cnid);
	VATTR_RETURN(va, va_data_size, file ? a8_be32(entry->fork + 4) : 0);
	return 0;
}

static int
a8_hx_reclaim(struct vnop_reclaim_args *ap)
{
	vnode_clearfsnode(ap->a_vp);
	return 0;
}

#define A8_OP(name, fn) { .opve_op = &vnop_ ## name ## _desc, .opve_impl = (int (*)(void *))fn }
static const struct vnodeopv_entry_desc a8_hx_operations[] = {
	A8_OP(default, vn_default_error),
	A8_OP(lookup, a8_hx_vlookup),
	A8_OP(getattr, a8_hx_vgetattr),
	A8_OP(open, a8_hx_vopen),
	A8_OP(close, nop_close),
	A8_OP(read, a8_hx_vread),
	A8_OP(pagein, a8_hx_pagein),
	A8_OP(mmap_check, a8_hx_mmap_check),
	A8_OP(mmap, nop_mmap),
	A8_OP(fsync, nop_fsync),
	A8_OP(inactive, nop_inactive),
	A8_OP(reclaim, a8_hx_reclaim),
	{ .opve_op = NULL, .opve_impl = NULL }
};
#undef A8_OP
const struct vnodeopv_desc a8_hx_opv_desc = {
	.opv_desc_vector_p = &a8_hx_ops,
	.opv_desc_ops = a8_hx_operations
};

static int
a8_hx_component(vnode_t parent, char *name, vnode_t *out)
{
	vfs_context_t ctx = vfs_context_kernel();
	struct componentname cn = {
		.cn_nameiop = LOOKUP, .cn_context = ctx,
		.cn_nameptr = name, .cn_namelen = (int)strlen(name)
	};
	return VNOP_LOOKUP(parent, out, &cn, ctx);
}

static int
a8_hx_sample(vnode_t vp, off_t pos, int count, int expected, uint32_t crc)
{
	uint8_t buf[128];
	int resid = -1;
	vfs_context_t ctx = vfs_context_kernel();
	memset(buf, 0xa5, sizeof(buf));
	int err = vn_rdwr(UIO_READ, vp, (caddr_t)buf, count, pos, UIO_SYSSPACE, 0,
	    vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
	if (err || resid != count - expected ||
	    (emmc_crc32(~0u, buf, (size_t)expected) ^ ~0u) != crc) {
		return EIO;
	}
	for (size_t i = (size_t)expected; i < sizeof(buf); i++) {
		if (buf[i] != 0xa5) {
			return EIO;
		}
	}
	return 0;
}

static void
a8_hx_drop(vnode_t vp)
{
	if (vp != NULLVP) {
		(void)vnode_recycle(vp);
		(void)vnode_put(vp);
	}
}

/* Only enabled inside the one-shot boot test. No mountroot callback. */
#define A8_HX_FLAGS (MNT_RDONLY | MNT_NOEXEC | MNT_NODEV | MNT_NOSUID | MNT_DONTBROWSE)
#define A8_HX_PATH "/dev/a8hx"
static fsid_t a8_hx_fsid;

static int
a8_hx_mount(mount_t mp, vnode_t dev, user_addr_t data, vfs_context_t ctx)
{
	if (!a8_hx_active || !emmc_diag || emmc_vnode_stage != 328 || !a8_nruns ||
	    a8_hx_mp || dev || data || !vfs_context_iskernel(ctx) || !vfs_iskernelmount(mp) ||
	    (vfs_flags(mp) & (A8_HX_FLAGS | MNT_UPDATE)) != A8_HX_FLAGS) {
		return EPERM;
	}
	vfs_getnewfsid(mp);
	struct vfsstatfs *stat = vfs_statfs(mp);
	a8_hx_fsid = stat->f_fsid;
	strlcpy(stat->f_mntfromname, "a8ios16.img", sizeof(stat->f_mntfromname));
	a8_hx_mp = mp;
	return 0;
}

static int
a8_hx_root(mount_t mp, vnode_t *out, vfs_context_t ctx)
{
	*out = NULLVP;
	if (!a8_hx_active || mp != a8_hx_mp || (!vfs_context_iskernel(ctx) && !a8_hx_pid1(ctx))) {
		return ENXIO;
	}
	return a8_hx_create(mp, &a8_hx_entries[0], out);
}

static int
a8_hx_unmount(mount_t mp, __unused int flags, __unused vfs_context_t ctx)
{
	if (mp != a8_hx_mp) {
		return EINVAL;
	}
	int err = vflush(mp, NULLVP, 0);
	if (!err) {
		a8_hx_user = false;
		a8_hx_mp = NULL;
	}
	return err;
}

static int
a8_hx_stats(mount_t mp, struct vfs_attr *va, __unused vfs_context_t ctx)
{
	if (mp != a8_hx_mp) {
		return EINVAL;
	}
	VFSATTR_RETURN(va, f_bsize, 4096);
	VFSATTR_RETURN(va, f_iosize, 4096);
	VFSATTR_RETURN(va, f_blocks, A8_FILE_BLOCKS);
	VFSATTR_RETURN(va, f_bfree, 0);
	VFSATTR_RETURN(va, f_bavail, 0);
	VFSATTR_RETURN(va, f_files, sizeof(a8_hx_entries) / sizeof(a8_hx_entries[0]));
	VFSATTR_RETURN(va, f_ffree, 0);
	VFSATTR_RETURN(va, f_fsid, a8_hx_fsid);
	return 0;
}

static int
a8_hx_init(__unused struct vfsconf *conf)
{
	return 0;
}

static int
a8_hx_noop(__unused mount_t mp, __unused int flags, __unused vfs_context_t ctx)
{
	return 0;
}

const struct vfsops a8_hx_vfsops = {
	.vfs_init = a8_hx_init, .vfs_mount = a8_hx_mount, .vfs_start = a8_hx_noop,
	.vfs_root = a8_hx_root, .vfs_getattr = a8_hx_stats,
	.vfs_sync = a8_hx_noop, .vfs_unmount = a8_hx_unmount
};

static int
a8_hx_stream(vnode_t vp, vfs_context_t ctx)
{
	/* Boot-only scratch, separate from the controller buffers. Ask for
	 * whole pages through the last short page and an explicit EOF. */
	static uint8_t page[4096];
	uint32_t crc = ~0u;
	for (uint32_t off = 0; off < 541600u; off += sizeof(page)) {
		uint32_t n = MIN(541600u - off, (uint32_t)sizeof(page));
		int resid = -1;
		int err = vn_rdwr(UIO_READ, vp, (caddr_t)page, sizeof(page), off,
		    UIO_SYSSPACE, 0, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
		if (err || resid != (int)(sizeof(page) - n)) {
			return EIO;
		}
		crc = emmc_crc32(crc, page, n);
	}
	if ((crc ^ ~0u) != 0x0dfa29eeu) {
		return EIO;
	}
	return a8_hx_sample(vp, 541600, 64, 0, 0);
}

/* Ask the vnode pager to fill an absent page and read it back from UBC.
 * Never fall back to the streaming read if a page is missing. */
static int
a8_hx_check_page(vnode_t vp, off_t offset, uint32_t expected)
{
	static uint8_t page[16384];
	const int bytes = PAGE_SIZE;
	int status = -1, remaining = bytes;
	unsigned int before = a8_hx_pageins;
	a8_hx_paging = vp;
	int err = vnode_pagein(vp, NULL, 0, offset, bytes, UPL_IOSYNC, &status);
	a8_hx_paging = NULLVP;
	if (err || status || a8_hx_pageins != before + 1) {
		return EIO;
	}
	uio_t uio = uio_create(1, offset, UIO_SYSSPACE, UIO_READ);
	if (!uio) {
		return ENOMEM;
	}
	memset(page, 0xa5, bytes);
	err = uio_addiov(uio, CAST_USER_ADDR_T(page), bytes);
	if (!err) {
		err = cluster_copy_ubc_data(vp, uio, &remaining, 0);
	}
	if (!err && (remaining || uio_resid(uio) ||
	    (emmc_crc32(~0u, page, bytes) ^ ~0u) != expected)) {
		err = EIO;
	}
	uio_free(uio);
	if (offset == 540672) {
		for (int i = 928; i < bytes; i++) {
			if (page[i]) {
				return EIO;
			}
		}
	}
	return err;
}

static int
a8_hx_pages(vnode_t vp)
{
	if ((PAGE_SIZE != 4096 && PAGE_SIZE != 16384) || ubc_getsize(vp) != 541600) {
		return EINVAL;
	}
	const bool big = PAGE_SIZE == 16384;
	sweet_early_mark(344, "v56 UBC first page");
	int err = a8_hx_check_page(vp, 0, big ? 0xd74d2b8fu : 0xad73af8eu);
	if (!err) {
		sweet_early_mark(345, "v56 UBC middle page");
		err = a8_hx_check_page(vp, big ? 262144 : 270336, big ? 0x01396a92u : 0xb1b6ca06u);
	}
	if (!err) {
		sweet_early_mark(346, "v56 UBC last page");
		err = a8_hx_check_page(vp, 540672, big ? 0xab54d286u : 0xc71c0011u);
	}
	return err;
}

/* Only after devfs_kernel_mount succeeds. Creating a link in the devfs
 * template before its first mount can overflow the zero-sized event log.
 * Follow mkdir1at's non-compound path for one empty, in-memory directory. */
static int
a8_hx_mountpoint(vfs_context_t ctx)
{
	struct nameidata nd;
	struct vnode_attr va;
	char fsname[MFSNAMELEN];
	vnode_t dev = NULLVP;
	/* MockFS only resolves LOOKUP. A CREATE starting at / cannot
	 * traverse its dev component. Anchor just the leaf in live devfs. */
	emmc_mount_detail = "v56 /dev lookup failed";
	int err = vnode_lookup("/dev", VNODE_LOOKUP_NOFOLLOW, &dev, ctx);
	if (err) {
		return err;
	}
	vfs_name(vnode_mount(dev), fsname);
	if (strncmp(fsname, "devfs", sizeof(fsname)) != 0) {
		emmc_mount_detail = "v56 parent is not devfs";
		vnode_put(dev);
		return ENODEV;
	}
	sweet_early_mark(342, "v56 devfs root verified");
	NDINIT(&nd, CREATE, OP_MKDIR, USEDVP | LOCKPARENT | WILLBEDIR,
	    UIO_SYSSPACE, CAST_USER_ADDR_T("a8hx"), ctx);
	nd.ni_dvp = dev;
	emmc_mount_detail = "v56 devfs leaf lookup failed";
	err = namei(&nd);
	if (err) {
		vnode_put(dev);
		return err;
	}
	vnode_t parent = nd.ni_dvp, child = nd.ni_vp;
	if (child || parent != dev) {
		emmc_mount_detail = "v56 mountpoint unavailable";
		err = EEXIST;
		goto out;
	}
	sweet_early_mark(343, "v56 new devfs leaf verified");
	VATTR_INIT(&va);
	VATTR_SET(&va, va_type, VDIR);
	VATTR_SET(&va, va_mode, 0500);
	emmc_mount_detail = "v56 mkdir authorization failed";
	err = vn_authorize_mkdir(parent, &nd.ni_cnd, &va, ctx, NULL);
	if (err) {
		goto out;
	}
	emmc_mount_detail = "v56 devfs mkdir failed";
	err = vn_create(parent, &child, &nd, &va, 0, 0, NULL, ctx);
	if (!err && !child) {
		err = EIO;
	}
	if (!err) {
		int flags = (child->v_name ? 0 : VNODE_UPDATE_NAME) |
		    (child->v_parent ? 0 : VNODE_UPDATE_PARENT);
		if (flags) {
			vnode_update_identity(child, parent, nd.ni_cnd.cn_nameptr,
			    nd.ni_cnd.cn_namelen, nd.ni_cnd.cn_hash, flags);
		}
	}
out:
	nameidone(&nd);
	if (child) {
		vnode_put(child);
	}
	if (parent) {
		vnode_put(parent);
	}
	vnode_put(dev);
	return err;
}

static void
a8_hx_error(int err)
{
	static char label[48];
	snprintf(label, sizeof(label), "%s (%d)", emmc_mount_detail, err);
	emmc_mount_detail = label;
}

static void
a8_hx_mount_probe(void)
{
	vfs_context_t ctx = vfs_context_kernel();
	vnode_t vp = NULLVP;
	bool ok = false;
	int unmount_err;
	emmc_mount_stage = 339;
	sweet_early_mark(340, "v56 creating devfs mountpoint");
	int err = a8_hx_mountpoint(ctx);
	if (err) {
		a8_hx_error(err);
		return;
	}
	sweet_early_mark(341, "v56 empty mountpoint ready");
	sweet_early_mark(330, "v56 mounting a8hx read-only");
	emmc_mount_detail = "v56 kernel_mount failed";
	err = kernel_mount("a8hx", NULLVP, NULLVP, A8_HX_PATH, NULL, 0, A8_HX_FLAGS, 0, ctx);
	if (err || !a8_hx_mp) {
		a8_hx_error(err ? err : EIO);
		return;
	}
	sweet_early_mark(331, "v56 a8hx mounted");
	emmc_mount_detail = "v56 path case check failed";
	err = vnode_lookup(A8_HX_PATH "/sbin/Launchd", VNODE_LOOKUP_NOFOLLOW, &vp, ctx);
	if (!err) {
		vnode_put(vp);
		err = EEXIST;
		goto out;
	}
	if (err != ENOENT) {
		goto out;
	}
	sweet_early_mark(332, "v56 wrong case ENOENT");
	emmc_mount_detail = "v56 open failed";
	err = vnode_open(A8_HX_PATH "/sbin/launchd", FREAD, 0, VNODE_LOOKUP_NOFOLLOW, &vp, ctx);
	if (err) {
		goto out;
	}
	sweet_early_mark(333, "v56 mounted file open OK");
	emmc_mount_detail = "v56 mounted vnode mismatch";
	err = EIO;
	if (vnode_mount(vp) == a8_hx_mp && vnode_fsnode(vp) == &a8_hx_entries[2]) {
		sweet_early_mark(334, "v56 mounted vnode verified");
		emmc_mount_detail = "v56 full read or EOF failed";
		err = a8_hx_stream(vp, ctx);
		if (!err) {
			sweet_early_mark(335, "v56 all 541600 bytes and EOF OK");
			emmc_mount_detail = "v56 UBC page check failed";
			err = a8_hx_pages(vp);
			if (!err) {
				sweet_early_mark(347, "v56 UBC pages and EOF PASS");
				ok = true;
			}
		}
	}
	int close_err = vnode_close(vp, FREAD, ctx);
	if (close_err) {
		err = close_err;
		emmc_mount_detail = "v56 close failed";
		ok = false;
	} else {
		sweet_early_mark(336, "v56 file closed");
	}
out:
	if (ok) {
		a8_hx_user = true;
		emmc_mount_stage = 348;
		emmc_mount_detail = "v56 a8hx ready for PID 1";
		return;
	}
	unmount_err = vfs_unmountbyfsid(&a8_hx_fsid, 0, ctx);
	if (unmount_err || a8_hx_mp) {
		emmc_mount_detail = "v56 unmount failed";
		a8_hx_error(unmount_err ? unmount_err : EIO);
		return;
	}
	sweet_early_mark(337, "v56 a8hx unmounted");
	a8_hx_error(err);
}

void jackpotlte_vnode_probe(vnode_t);
void
jackpotlte_vnode_probe(vnode_t root)
{
	vnode_t top = NULLVP, dir = NULLVP, file = NULLVP, other = NULLVP;
	char sbin[] = "sbin", name[] = "launchd", wrong[] = "Launchd";
	if (!emmc_diag || emmc_catalog_stage != 320 || emmc_vnode_stage) {
		return;
	}
	emmc_vnode_stage = 329;
	a8_hx_active = true;
	sweet_early_mark(322, "v47 private vnode test");
	a8_hx_entries[0].cnid = 2;
	if (!root || !emmc_ready || !a8_nruns || !a8_hx_ops ||
	    a8_hx_create(vnode_mount(root), &a8_hx_entries[0], &top) ||
	    a8_hx_component(top, sbin, &dir)) {
		goto out;
	}
	sweet_early_mark(323, "v47 sbin lookup OK");
	if (a8_hx_component(dir, wrong, &other) != ENOENT || other ||
	    a8_hx_component(dir, name, &file)) {
		goto out;
	}
	sweet_early_mark(324, "v47 launchd case lookup OK");
	if (a8_hx_sample(file, 0, 64, 64, 0x46ff9933u) ||
	    a8_hx_sample(file, 509, 17, 17, 0x8b956e8au)) {
		goto out;
	}
	sweet_early_mark(325, "v47 sector crossing OK");
	if (a8_hx_sample(file, 4091, 67, 67, 0x027e87bcu)) {
		goto out;
	}
	sweet_early_mark(326, "v47 page crossing OK");
	if (a8_hx_sample(file, 541581, 64, 19, 0xda08c96fu) ||
	    a8_hx_sample(file, 541600, 64, 0, 0) ||
	    a8_hx_sample(file, 541601, 64, 0, 0)) {
		goto out;
	}
	sweet_early_mark(327, "v47 short read and EOF OK");
	emmc_vnode_stage = 328;
out:
	a8_hx_drop(other);
	a8_hx_drop(file);
	a8_hx_drop(dir);
	a8_hx_drop(top);
	if (emmc_vnode_stage == 328) {
		a8_hx_mount_probe();
	}
	if (!a8_hx_user) {
		a8_hx_active = false;
		a8_nruns = 0;
	}
	jackpotlte_emmc_report_probe();
}
