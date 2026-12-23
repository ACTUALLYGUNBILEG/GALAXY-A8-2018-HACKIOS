/* Private, boot-only vnodes for one HFSX path. Borrow the md0 mount
 * for vnode lifetime only. No directory entry in MockFS, mount, open,
 * executable mapping, block mapping or user-facing interface is added. */
#include <sys/mount_internal.h>
#include <sys/vnode_internal.h>
#include <vfs/vfs_support.h>

static int (**a8_hx_ops)(void *);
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
		.vnfs_vops = a8_hx_ops, .vnfs_filesize = file ? a8_be32(entry->fork + 4) : 0,
		.vnfs_flags = VNFS_CANTCACHE | VNFS_NOCACHE
	};
	return vnode_create(VNCREATE_FLAVOR, VCREATESIZE, &p, out);
}

/* No other callers can reach this directory. The shared buffers and PIO
 * controller are locked only during storage I/O, never across vnode_create. */
static int
a8_hx_vlookup(struct vnop_lookup_args *ap)
{
	struct a8_hx_entry *dir = vnode_fsnode(ap->a_dvp);
	struct componentname *cn = ap->a_cnp;
	const uint8_t *rec = NULL;
	bool file = dir == &a8_hx_entries[1];
	*ap->a_vpp = NULLVP;
	if (cn->cn_nameiop != LOOKUP || !vfs_context_iskernel(ap->a_context) ||
	    (!file && dir != &a8_hx_entries[0]) || cn->cn_namelen <= 0 || cn->cn_namelen > 255) {
		return EINVAL;
	}
	struct a8_hx_entry *child = file ? &a8_hx_entries[2] : &a8_hx_entries[1];
	lck_mtx_lock(&jackpotlte_emmc_lock);
	int err = a8_hx_lookup(a8_hx.root, dir->cnid, cn->cn_nameptr,
	    (size_t)cn->cn_namelen, file ? 2 : 1, &rec);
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
	uint8_t buf[128];
	if (file != &a8_hx_entries[2] || uio_rw(uio) != UIO_READ ||
	    uio_isuserspace(uio) || uio_resid(uio) < 0 || uio_resid(uio) > 128) {
		return EINVAL;
	}
	size_t done;
	lck_mtx_lock(&jackpotlte_emmc_lock);
	int err = a8_hx_read(file->fork, uio_offset(uio), buf, (size_t)uio_resid(uio), &done);
	lck_mtx_unlock(&jackpotlte_emmc_lock);
	if (err || !done) {
		return err;
	}
	return uiomove((const char *)buf, (int)done, uio);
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
	a8_nruns = 0;
	jackpotlte_emmc_report_probe();
}
