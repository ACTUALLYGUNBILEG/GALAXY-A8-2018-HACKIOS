/* One boot-only, kernel-only HFSX path. Exercise private operations first,
 * then mount and traverse the same path through XNU before starting PID 1.
 * No executable mapping, block mapping, mutation or userspace I/O. */
#include <sys/fcntl.h>
#include <sys/mount_internal.h>
#include <sys/vnode_internal.h>
#include <vfs/vfs_support.h>

static int (**a8_hx_ops)(void *);
static mount_t a8_hx_mp;
static bool a8_hx_active;
static struct a8_hx_entry {
	uint32_t cnid;
	uint8_t fork[80];
} a8_hx_entries[3];

static int
a8_hx_create(mount_t mp, struct a8_hx_entry *entry, vnode_t *out)
{
	bool file = entry == &a8_hx_entries[2];
	struct vnode_fsparam p = {
		.vnfs_mp = mp, .vnfs_vtype = file ? VREG : VDIR,
		.vnfs_str = "a8hx", .vnfs_fsnode = entry,
		.vnfs_markroot = mp == a8_hx_mp && entry == &a8_hx_entries[0],
		.vnfs_vops = a8_hx_ops, .vnfs_filesize = file ? a8_be32(entry->fork + 4) : 0,
		.vnfs_flags = VNFS_CANTCACHE | VNFS_NOCACHE
	};
	return vnode_create(VNCREATE_FLAVOR, VCREATESIZE, &p, out);
}

/* The three static entries are reserved for this single boot probe.
 * Never hold the controller lock across vnode_create or uiomove. */
static int
a8_hx_vlookup(struct vnop_lookup_args *ap)
{
	struct a8_hx_entry *dir = vnode_fsnode(ap->a_dvp);
	struct componentname *cn = ap->a_cnp;
	const uint8_t *rec = NULL;
	bool file = dir == &a8_hx_entries[1];
	*ap->a_vpp = NULLVP;
	if (!a8_hx_active || cn->cn_nameiop != LOOKUP || !vfs_context_iskernel(ap->a_context) ||
	    (!file && dir != &a8_hx_entries[0]) || cn->cn_namelen <= 0 || cn->cn_namelen > 255) {
		return EINVAL;
	}
	if (file ? (cn->cn_namelen != 7 ||
	    (memcmp(cn->cn_nameptr, "launchd", 7) && memcmp(cn->cn_nameptr, "Launchd", 7))) :
	    (cn->cn_namelen != 4 || memcmp(cn->cn_nameptr, "sbin", 4))) {
		return ENOENT;
	}
	struct a8_hx_entry *child = file ? &a8_hx_entries[2] : &a8_hx_entries[1];
	lck_mtx_lock(&jackpotlte_emmc_lock);
	int err = a8_hx_lookup(a8_hx.root, dir->cnid, cn->cn_nameptr,
	    (size_t)cn->cn_namelen, file ? 2 : 1, &rec);
	if (!err && file && cn->cn_nameptr[0] != 'l') {
		err = EINVAL;
	}
	if (!err && file && (a8_be32(rec + 32) || a8_be16(rec + 42) != 0100755 ||
	    a8_be32(rec + 44) != 1 || a8_be32(rec + 88) || a8_be32(rec + 92) != 541600)) {
		err = EINVAL;
	}
	if (!err) {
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

static int
a8_hx_vread(struct vnop_read_args *ap)
{
	struct a8_hx_entry *file = vnode_fsnode(ap->a_vp);
	uio_t uio = ap->a_uio;
	uint8_t buf[512];
	if (!a8_hx_active || file != &a8_hx_entries[2] || uio_rw(uio) != UIO_READ ||
	    uio_isuserspace(uio) || uio_resid(uio) < 0 || uio_resid(uio) > 4096) {
		return EINVAL;
	}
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
	return 0;
}

static int
a8_hx_vopen(struct vnop_open_args *ap)
{
	if (!a8_hx_active || !vfs_context_iskernel(ap->a_context) ||
	    vnode_mount(ap->a_vp) != a8_hx_mp || vnode_fsnode(ap->a_vp) != &a8_hx_entries[2]) {
		return EACCES;
	}
	return ap->a_mode == FREAD ? 0 : EROFS;
}

static int
a8_hx_vgetattr(struct vnop_getattr_args *ap)
{
	struct vnode_attr *va = ap->a_vap;
	struct a8_hx_entry *entry = vnode_fsnode(ap->a_vp);
	bool file = entry == &a8_hx_entries[2];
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
	if (!a8_hx_active || mp != a8_hx_mp || !vfs_context_iskernel(ctx)) {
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
	VFSATTR_RETURN(va, f_files, 3);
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

/* Only after devfs_kernel_mount succeeds. Creating a link in the devfs
 * template before its first mount can overflow the zero-sized event log.
 * Follow mkdir1at's non-compound path for one empty, in-memory directory. */
static int
a8_hx_mountpoint(vfs_context_t ctx)
{
	struct nameidata nd;
	struct vnode_attr va;
	char fsname[MFSNAMELEN];
	NDINIT(&nd, CREATE, OP_MKDIR, LOCKPARENT | WILLBEDIR, UIO_SYSSPACE,
	    CAST_USER_ADDR_T(A8_HX_PATH), ctx);
	emmc_mount_detail = "v49 devfs lookup failed";
	int err = namei(&nd);
	if (err) {
		return err;
	}
	vnode_t parent = nd.ni_dvp, child = nd.ni_vp;
	if (child || !parent) {
		emmc_mount_detail = "v49 mountpoint unavailable";
		err = EEXIST;
		goto out;
	}
	vfs_name(vnode_mount(parent), fsname);
	if (strncmp(fsname, "devfs", sizeof(fsname)) != 0) {
		emmc_mount_detail = "v49 parent is not devfs";
		err = ENODEV;
		goto out;
	}
	VATTR_INIT(&va);
	VATTR_SET(&va, va_type, VDIR);
	VATTR_SET(&va, va_mode, 0500);
	emmc_mount_detail = "v49 mkdir authorization failed";
	err = vn_authorize_mkdir(parent, &nd.ni_cnd, &va, ctx, NULL);
	if (err) {
		goto out;
	}
	emmc_mount_detail = "v49 devfs mkdir failed";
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
	return err;
}

static void
a8_hx_mount_probe(void)
{
	vfs_context_t ctx = vfs_context_kernel();
	vnode_t vp = NULLVP;
	bool ok = false;
	emmc_mount_stage = 339;
	sweet_early_mark(340, "v49 creating devfs mountpoint");
	int err = a8_hx_mountpoint(ctx);
	if (err) {
		printf("A8: %s (error %d)\n", emmc_mount_detail, err);
		return;
	}
	sweet_early_mark(341, "v49 empty mountpoint ready");
	sweet_early_mark(330, "v49 mounting a8hx read-only");
	emmc_mount_detail = "v49 kernel_mount failed";
	err = kernel_mount("a8hx", NULLVP, NULLVP, A8_HX_PATH, NULL, 0, A8_HX_FLAGS, 0, ctx);
	if (err || !a8_hx_mp) {
		printf("A8: kernel_mount error %d\n", err);
		return;
	}
	sweet_early_mark(331, "v49 a8hx mounted");
	emmc_mount_detail = "v49 path case check failed";
	err = vnode_lookup(A8_HX_PATH "/sbin/Launchd", VNODE_LOOKUP_NOFOLLOW, &vp, ctx);
	if (!err) {
		vnode_put(vp);
		goto out;
	}
	if (err != ENOENT) {
		goto out;
	}
	sweet_early_mark(332, "v49 wrong case ENOENT");
	emmc_mount_detail = "v49 open failed";
	err = vnode_open(A8_HX_PATH "/sbin/launchd", FREAD, 0, VNODE_LOOKUP_NOFOLLOW, &vp, ctx);
	if (err) {
		goto out;
	}
	sweet_early_mark(333, "v49 mounted file open OK");
	emmc_mount_detail = "v49 mounted vnode mismatch";
	if (vnode_mount(vp) == a8_hx_mp && vnode_fsnode(vp) == &a8_hx_entries[2]) {
		sweet_early_mark(334, "v49 mounted vnode verified");
		emmc_mount_detail = "v49 full read or EOF failed";
		err = a8_hx_stream(vp, ctx);
		if (!err) {
			sweet_early_mark(335, "v49 all 541600 bytes and EOF OK");
			ok = true;
		}
	}
	if (vnode_close(vp, FREAD, ctx)) {
		emmc_mount_detail = "v49 close failed";
		ok = false;
	} else {
		sweet_early_mark(336, "v49 file closed");
	}
out:
	if (vfs_unmountbyfsid(&a8_hx_fsid, 0, ctx) || a8_hx_mp) {
		emmc_mount_detail = "v49 unmount failed";
		return;
	}
	sweet_early_mark(337, "v49 a8hx unmounted");
	if (ok) {
		emmc_mount_stage = 338;
		emmc_mount_detail = "v49 mounted file read PASS";
	} else {
		printf("A8: %s (error %d)\n", emmc_mount_detail, err);
	}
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
	a8_hx_active = false;
	a8_nruns = 0;
	jackpotlte_emmc_report_probe();
}
