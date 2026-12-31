/* Only included by MockFS vfsops. Preserve the original pair as a control.
 * DKIOCGETMEMDEVINFO truncates mi_base. Verify the real md0 device number
 * and obtain its full virtual range from memdev before dereferencing it. */
#include <libkern/crypto/sha2.h>
extern dev_t mdevlookup(int);
extern int mdevgetrange(int, uint64_t *, uint64_t *);

#define A8_LOCAL_INDEX 65536u
#define A8_INDEX_SIZE 81920u
#define A8_DISK_BYTES 8884224u
#define A8_RECORDS 8896512u
#define A8_DISK_MAPPED 14270464u
#define A8_META_SIZE (A8_DISK_MAPPED - A8_RECORDS)
_Static_assert(sizeof(struct a8_file_table) + sizeof(struct a8_file_entry) * A8_STARTUP_COUNT
    <= A8_INDEX_SIZE, "expanded table");
_Static_assert(A8_FILES_PAGE + 167130 * SHA256_DIGEST_LENGTH <= A8_META_SIZE, "page digests");

/* Expand the compact local index with immutable external extents.
 * Replace the diagnostic Caches link before publishing the root. */
static int
a8_add_caches(struct a8_startup *data)
{
	struct a8_file_table *t = data->index;
	struct a8_file_entry *caches = &t->entries[5];
	if (caches->parent != 5 || strcmp(caches->name, "Caches") ||
	    (caches->mode & A8_FILES_KIND) != A8_FILES_LINK) {
		return EINVAL;
	}
	caches->mode = A8_FILES_DIR | 0755;
	caches->offset = caches->length = 0;
	t->entries[A8_LOCAL_COUNT] = (struct a8_file_entry){
		.parent = 6, .mode = A8_FILES_DIR | 0755, .name = "com.apple.dyld"
	};
	uint32_t first = 0;
	for (unsigned i = 0; i < 43; i++) {
		const struct a8_cache_record *r = &data->records[i];
		if (!r->size || r->size % A8_FILES_PAGE || r->first != first ||
		    r->size / A8_FILES_PAGE > 167130 - first || !r->name[0] || r->name[79] ||
		    strchr(r->name, '/')) {
			return EINVAL;
		}
		struct a8_file_entry *file = &t->entries[A8_CACHE_DIR + i];
		*file = (struct a8_file_entry){ .parent = A8_CACHE_DIR,
		    .mode = A8_FILES_REG | 0755, .length = r->size };
		memcpy(file->name, r->name, sizeof(file->name));
		first += r->size / A8_FILES_PAGE;
	}
	t->count = A8_STARTUP_COUNT;
	return first == 167130 ? 0 : EINVAL;
}

/* No binary child lists for the indexed tree. Children are found by
 * table lookup and owned exclusively by the mount's array. */
static void
a8_startup_free(struct a8_startup *data)
{
	for (unsigned i = A8_STARTUP_COUNT + 1; i != 0; --i) {
		mockfs_fsnode_t node = data->nodes[i - 1];
		if (node) {
			node->parent = NULL;
			if (mockfs_fsnode_destroy(node)) {
				panic("A8 startup node still referenced");
			}
		}
	}
	if (data->records) {
		kfree_data(data->records, A8_META_SIZE);
	}
	if (data->index) {
		kfree_data(data->index, A8_INDEX_SIZE);
	}
	kfree_type(struct a8_startup, data);
}

static int
a8_startup_mount(mount_t mp, vnode_t vp, const dk_memdev_info_t *info)
{
	static const uint8_t expected[SHA256_DIGEST_LENGTH] = {
		0x8c, 0xa7, 0x28, 0x20, 0x83, 0x73, 0x3c, 0x74,
		0x28, 0x7c, 0xfa, 0x55, 0x46, 0xb8, 0x36, 0xac,
		0xf3, 0xfb, 0xc7, 0x0d, 0xe7, 0xc2, 0xf0, 0xee,
		0xff, 0x1b, 0xfc, 0xb6, 0x2c, 0x0f, 0xea, 0x61,
	};
	uint64_t base, size;
	if (mdevlookup(0) != vp->v_rdev || mdevgetrange(0, &base, &size) ||
	    !base || (base & (A8_FILES_PAGE - 1)) || (uint32_t)(base >> 12) != info->mi_base ||
	    size != A8_DISK_MAPPED || size != vp->v_specdevsize ||
	    info->mi_size != (size >> 12) || mp->mnt_data) {
		return EINVAL;
	}
	const uint8_t *disk = (const uint8_t *)(uintptr_t)base;
	for (unsigned i = A8_DISK_BYTES; i < A8_RECORDS; ++i) {
		if (disk[i]) {
			return EINVAL;
		}
	}
	struct a8_startup *data = kalloc_type(struct a8_startup, Z_WAITOK | Z_ZERO);
	if (!data) {
		return ENOMEM;
	}
	data->index = kalloc_data(A8_INDEX_SIZE, Z_WAITOK);
	data->records = kalloc_data(A8_META_SIZE, Z_WAITOK);
	if (!data->index || !data->records) {
		a8_startup_free(data);
		return ENOMEM;
	}
	memcpy(data->index, disk + A8_FILES_BASE, A8_LOCAL_INDEX);
	memcpy(data->records, disk + A8_RECORDS, A8_META_SIZE);

	/* Hash the private copy of the table that will actually be used.
	 * This pins the fixture and all offsets, independent of XNU's
	 * regular code signature checks on the individual executables. */
	uint8_t digest[SHA256_DIGEST_LENGTH];
	SHA256_CTX ctx;
	SHA256_Init(&ctx);
	SHA256_Update(&ctx, disk, A8_FILES_BASE);
	SHA256_Update(&ctx, data->index, A8_LOCAL_INDEX);
	SHA256_Update(&ctx, disk + A8_FILES_BASE + A8_LOCAL_INDEX,
	    A8_RECORDS - A8_FILES_BASE - A8_LOCAL_INDEX);
	SHA256_Update(&ctx, data->records, A8_META_SIZE);
	SHA256_Final(digest, &ctx);
	const struct a8_file_table *t = data->index;
	if (memcmp(digest, expected, sizeof(expected)) || t->count != A8_LOCAL_COUNT ||
	    t->page != A8_FILES_NATIVE || !a8_files_valid(t, A8_LOCAL_INDEX, A8_DISK_BYTES) ||
	    a8_add_caches(data)) {
		a8_startup_free(data);
		return EINVAL;
	}
	data->disk = disk;
	data->common.mockfs_memdev_base = info->mi_base;
	data->common.mockfs_memdev_size = info->mi_size;
	for (unsigned i = 0; i <= A8_STARTUP_COUNT; ++i) {
		const struct a8_file_entry *e = i ? &t->entries[i - 1] : NULL;
		uint16_t kind = e ? e->mode & A8_FILES_KIND : 0;
		uint8_t type = !i ? MOCKFS_ROOT : kind == A8_FILES_DIR ? MOCKFS_DEV :
		    kind == A8_FILES_LINK ? MOCKFS_SYSTEM : MOCKFS_FILE;
		int error = mockfs_fsnode_create(mp, type, &data->nodes[i]);
		if (error) {
			a8_startup_free(data);
			return error;
		}
		mockfs_fsnode_t node = data->nodes[i];
		node->pair = A8_STARTUP;
		node->startup_id = (uint16_t)i;
		node->size = e ? e->length : 0;
		node->parent = e ? data->nodes[e->parent] : NULL;
	}
	lck_mtx_init(&data->common.mockfs_mnt_mtx, &mockfs_mtx_grp, LCK_ATTR_NULL);
	/* XNU derives stat.st_dev from mnt_vfsstat, including for a root
	 * mounted by vfc_mountroot. Give this volume its own real identity
	 * before any cache vnode can be looked up. */
	vfs_getnewfsid(mp);
	data->common.mockfs_root = data->nodes[0];
	mp->mnt_data = (typeof(mp->mnt_data))data;
	sweet_early_mark(545, "v68 startup disk ready");
	return 0;
}

/* Invert the same numbering used by getattr and readdir. A reverse
 * lookup can create an uncached vnode before a namei lookup supplies
 * its name. build_path can recover a missing parent via va_parentid. */
static int
a8_startup_vget(mount_t mp, ino64_t ino, vnode_t *out, __unused vfs_context_t ctx)
{
	mockfs_mount_t common = (mockfs_mount_t)mp->mnt_data;
	*out = NULL;
	if (!common || !common->mockfs_root || common->mockfs_root->pair != A8_STARTUP) {
		return ENOTSUP;
	}
	if (ino < 2 || ino - 2 > A8_STARTUP_COUNT) {
		return ENOENT;
	}
	struct a8_startup *data = (struct a8_startup *)common;
	uint32_t id = (uint32_t)(ino - 2);
	int error = mockfs_fsnode_vnode(data->nodes[id], out);
	if (!error && id) {
		const char *name = data->index->entries[id - 1].name;
		vnode_update_identity(*out, NULL, name, (int)strlen(name), 0, VNODE_UPDATE_NAME);
	}
	return error;
}
