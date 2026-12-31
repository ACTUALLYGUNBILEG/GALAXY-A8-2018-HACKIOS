/* Indexed md0 VNOP helpers. XNU still owns permissions, executable
 * paging, signature enforcement and symlink traversal. */
#include <vm/vm_protos.h>
#include <kern/kalloc.h>
#include <libkern/crypto/sha2.h>
#include <arm64/sweet_early.h>

extern int jackpotlte_cache_read(const uint8_t *, uint32_t, uint8_t *);

static inline struct a8_startup *
a8_startup_data(mockfs_fsnode_t node)
{
	return (struct a8_startup *)node->mnt->mnt_data;
}

static inline const struct a8_file_entry *
a8_startup_entry(mockfs_fsnode_t node)
{
	return node->startup_id ? &a8_startup_data(node)->index->entries[node->startup_id - 1] : NULL;
}

static int
a8_startup_lookup(mockfs_fsnode_t node, struct componentname *cn, vnode_t *out)
{
	struct a8_startup *data = a8_startup_data(node);
	uint32_t id = node->startup_id;
	size_t len = cn->cn_namelen;
	*out = NULL;
	if (cn->cn_nameiop != LOOKUP) {
		return EROFS;
	}
	if (node->type != MOCKFS_ROOT && node->type != MOCKFS_DEV) {
		return ENOTDIR;
	}
	if (len == 2 && !memcmp(cn->cn_nameptr, "..", 2)) {
		id = id ? data->index->entries[id - 1].parent : 0;
	} else if (len != 1 || cn->cn_nameptr[0] != '.') {
		id = a8_files_child(data->index, id, cn->cn_nameptr, len);
		if (!id) {
			return ENOENT;
		}
	}
	return mockfs_fsnode_vnode(data->nodes[id], out);
}

static int
a8_startup_getattr(mockfs_fsnode_t node, struct vnode_attr *va)
{
	const struct a8_file_entry *e = a8_startup_entry(node);
	uint32_t allocated = e ? a8_files_extent(a8_startup_data(node)->index, e) : 0;
	VATTR_RETURN(va, va_mode, e ? e->mode & 07777 : 0555);
	VATTR_RETURN(va, va_uid, e ? e->uid : 0);
	VATTR_RETURN(va, va_gid, e ? e->gid : 0);
	VATTR_RETURN(va, va_flags, 0);
	VATTR_RETURN(va, va_nlink, 1);
	VATTR_RETURN(va, va_fsid, node->mnt->mnt_vfsstat.f_fsid.val[0]);
	VATTR_RETURN(va, va_fsid64, node->mnt->mnt_vfsstat.f_fsid);
	VATTR_RETURN(va, va_fileid, node->startup_id + 2);
	VATTR_RETURN(va, va_parentid, e ? e->parent + 2 : 2);
	VATTR_RETURN(va, va_total_size, node->size);
	VATTR_RETURN(va, va_total_alloc, allocated);
	VATTR_RETURN(va, va_data_size, node->size);
	VATTR_RETURN(va, va_data_alloc, allocated);
	return 0;
}

static int
a8_startup_readdir(struct vnop_readdir_args *ap)
{
	mockfs_fsnode_t node = (mockfs_fsnode_t)ap->a_vp->v_data;
	if (node->pair != A8_STARTUP) {
		return err_readdir(ap);
	}
	if (ap->a_vp->v_type != VDIR) {
		return ENOTDIR;
	}
	if (ap->a_flags & VNODE_READDIR_EXTENDED) {
		return ENOTSUP;
	}
	if (ap->a_eofflag) {
		*ap->a_eofflag = 0;
	}
	if (ap->a_numdirent) {
		*ap->a_numdirent = 0;
	}
	uio_t uio = ap->a_uio;
	int written = 0;
	for (;;) {
		struct a8_files_dirent record;
		int more = a8_files_next(a8_startup_data(node)->index, node->startup_id,
		    uio_offset(uio), &record);
		if (more < 0) {
			return EINVAL;
		}
		if (!more) {
			if (ap->a_eofflag) {
				*ap->a_eofflag = 1;
			}
			return 0;
		}
		if (uio_resid(uio) < record.reclen) {
			return written ? 0 : EINVAL;
		}
		int error = uiomove((caddr_t)&record, record.reclen, uio);
		if (error) {
			return error;
		}
		++written;
		if (ap->a_numdirent) {
			*ap->a_numdirent = written;
		}
	}
}

/* Only allow read-only views or a signed cache's RX view. The normal
 * UBC and VM validators remain responsible for executable pages. */
static int
a8_startup_mmap_check(struct vnop_mmap_check_args *ap)
{
	mockfs_fsnode_t node = (mockfs_fsnode_t)ap->a_vp->v_data;
	if (!node || node->pair != A8_STARTUP || ap->a_vp->v_type != VREG) {
		return ENOTSUP;
	}
	if (ap->a_flags == VM_PROT_READ) {
		return 0;
	}
	if (ap->a_flags != (VM_PROT_READ | VM_PROT_EXECUTE) ||
	    node->startup_id <= A8_CACHE_DIR || !ubc_cs_blob_get(ap->a_vp, -1, -1, 0)) {
		return EACCES;
	}
	return 0;
}

static int
a8_cache_page(mockfs_fsnode_t node, uint32_t pos, uint8_t *dst)
{
	struct a8_startup *data = a8_startup_data(node);
	const struct a8_cache_record *r = &data->records[node->startup_id - A8_CACHE_DIR - 1];
	const uint8_t *hashes = (const uint8_t *)data->records + A8_FILES_PAGE;
	if (pos % A8_FILES_PAGE || pos >= r->size ||
	    jackpotlte_cache_read(r->fork, pos, dst)) {
		memset(dst, 0, A8_FILES_PAGE);
		sweet_early_mark(548, "v68 cache storage error");
		return EIO;
	}
	SHA256_CTX ctx;
	uint8_t digest[SHA256_DIGEST_LENGTH];
	SHA256_Init(&ctx);
	SHA256_Update(&ctx, dst, A8_FILES_PAGE);
	SHA256_Final(digest, &ctx);
	if (memcmp(digest, hashes + (r->first + pos / A8_FILES_PAGE) * sizeof(digest), sizeof(digest))) {
		memset(dst, 0, A8_FILES_PAGE);
		sweet_early_mark(549, "v68 cache page mismatch");
		return EIO;
	}
	return 0;
}

static int
a8_cache_read_uio(mockfs_fsnode_t node, uio_t uio)
{
	uint8_t *page = kalloc_data(A8_FILES_PAGE, Z_WAITOK);
	if (!page) {
		return ENOMEM;
	}
	int err = 0;
	while (uio_resid(uio) > 0 && (uint64_t)uio_offset(uio) < node->size) {
		uint32_t pos = (uint32_t)uio_offset(uio);
		uint32_t skip = pos % A8_FILES_PAGE;
		err = a8_cache_page(node, pos - skip, page);
		if (err) {
			break;
		}
		int count = (int)MIN((uint64_t)uio_resid(uio), A8_FILES_PAGE - skip);
		err = uiomove((caddr_t)page + skip, count, uio);
		if (err || uio_offset(uio) <= pos) {
			err = err ? err : EIO;
			break;
		}
	}
	kfree_data(page, A8_FILES_PAGE);
	return err;
}

/* Compact data files and symlinks have 4 KiB storage extents. A cluster
 * read rounded up to a full VM page could expose a neighbouring extent.
 * Read exactly through logical EOF, leaving executable I/O to cluster. */
static int
a8_startup_read(mockfs_fsnode_t node, uio_t uio)
{
	const struct a8_file_entry *e = a8_startup_entry(node);
	off_t pos = uio_offset(uio);
	if (!e || pos < 0 || uio_resid(uio) < 0) {
		return EINVAL;
	}
	if ((uint64_t)pos >= e->length || !uio_resid(uio)) {
		return 0;
	}
	if (node->startup_id > A8_CACHE_DIR) {
		return a8_cache_read_uio(node, uio);
	}
	uint32_t n = e->length - (uint32_t)pos;
	const uint8_t *src = a8_startup_data(node)->disk + e->offset + pos;
	return uiomove((caddr_t)src, (int)n, uio);
}

static int
a8_startup_copy(void *context, uint32_t offset, void *dst, uint32_t count)
{
	const struct a8_startup *data = context;
	memcpy(dst, data->disk + offset, count);
	return 0;
}

static int
a8_startup_pagein(mockfs_fsnode_t node, struct vnop_pagein_args *ap)
{
	struct a8_startup *data = a8_startup_data(node);
	upl_t pl = ap->a_pl;
	vm_offset_t addr;
	int err = EIO;
	if (!pl || !ap->a_size || ap->a_size > UINT32_MAX) {
		return EINVAL;
	}
	if (ap->a_size <= 1048576 && !(ap->a_size & PAGE_MASK) &&
	    !(ap->a_pl_offset & PAGE_MASK) && ap->a_f_offset >= 0 &&
	    !(ap->a_f_offset & PAGE_MASK) && (uint64_t)ap->a_f_offset < node->size &&
	    ubc_upl_map_range(pl, ap->a_pl_offset, ap->a_size, VM_PROT_DEFAULT, &addr) == KERN_SUCCESS) {
		if (node->startup_id > A8_CACHE_DIR) {
			if (PAGE_SIZE == A8_FILES_PAGE) {
				memset((void *)addr, 0, ap->a_size);
				err = 0;
				for (size_t i = 0; i < ap->a_size && ap->a_f_offset + i < node->size; i += A8_FILES_PAGE) {
					err = a8_cache_page(node, (uint32_t)(ap->a_f_offset + i), (uint8_t *)addr + i);
					if (err) {
						memset((void *)addr, 0, ap->a_size);
						break;
					}
				}
			}
		} else if (a8_files_pagein(data->index, node->startup_id, ap->a_f_offset,
		    (uint32_t)PAGE_SIZE, (void *)addr, (uint32_t)ap->a_size, a8_startup_copy, data)) {
			err = 0;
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
	return err;
}
