/* Read one fixed, fully allocated HFSX image from a clean ext4 volume.
 * Included after emmc_le32 and emmc_read_sector. This is a bounded
 * boot-time reader, not an ext4 mount. Never replay or modify the journal.
 * See https://www.kernel.org/doc/html/latest/filesystems/ext4/index.html
 */
#define A8_FILE_BLOCKS 4194304u /* 16 GiB, 4 KiB blocks */
#define A8_FILE_SECTORS (A8_FILE_BLOCKS * 8u)
#define A8_MAX_RUNS 2048u
#define A8_EXTENT_DEPTH 2u

struct a8_run {
	uint32_t logical, physical, count;
};
static struct a8_run a8_runs[A8_MAX_RUNS];
static unsigned a8_nruns;
static bool a8_file_active;

/* Only used before publishing the device. Keep scratch off the kernel stack. */
static struct {
	uint32_t start, blocks, inodes, per_group, seed, file_seed;
	unsigned desc, nodes, inode_size;
	bool checksums;
	uint8_t buf[4096], tree[A8_EXTENT_DEPTH][4096];
} a8_fs;

static uint16_t
a8_u16(const uint8_t *p)
{
	return (uint16_t)(p[0] | (uint16_t)p[1] << 8);
}

static uint32_t
a8_crc32c(uint32_t crc, const uint8_t *p, size_t size)
{
	while (size--) {
		crc ^= *p++;
		for (unsigned bit = 0; bit < 8; bit++) {
			crc = (crc >> 1) ^ (0x82f63b78u & -(crc & 1u));
		}
	}
	return crc;
}

static uint32_t
a8_crc_number(uint32_t seed, uint32_t number)
{
	/* The target and the host harness are little-endian. */
	return a8_crc32c(seed, (const uint8_t *)&number, 4);
}

static int
a8_read_block(uint32_t block, uint8_t *buf)
{
	if (block >= a8_fs.blocks) {
		return EINVAL;
	}
	for (unsigned i = 0; i < 8; i++) {
		int err = emmc_read_sector(a8_fs.start + block * 8 + i, buf + 512 * i);
		if (err) {
			return err;
		}
	}
	return 0;
}

static int
a8_super(uint64_t first, uint64_t sectors)
{
	if (sectors < A8_FILE_SECTORS || first > UINT32_MAX ||
	    sectors - 1 > UINT32_MAX - first) {
		return EINVAL;
	}
	a8_fs.start = (uint32_t)first;
	a8_fs.blocks = (uint32_t)(sectors / 8);
	int err = a8_read_block(0, a8_fs.buf);
	if (err) {
		return err;
	}
	const uint8_t *sb = a8_fs.buf + 1024;
	uint32_t features = emmc_le32(sb + 96);
	uint32_t ro = emmc_le32(sb + 100);
	uint32_t blocks = emmc_le32(sb + 4);
	uint32_t bpg = emmc_le32(sb + 32);
	uint32_t ipg = emmc_le32(sb + 40);
	a8_fs.inode_size = a8_u16(sb + 88);
	if (a8_fs.inode_size != 256 && a8_fs.inode_size != 512) {
		return EINVAL;
	}
	/* Require FILETYPE and EXTENTS. Allow 64BIT, FLEX_BG, CSUM_SEED,
	 * large directories and encryption support on the volume only.
	 * Reject RECOVER, META_BG, inline data, bigalloc and orphan recovery. */
	if (a8_u16(sb + 56) != 0xef53 || a8_u16(sb + 58) != 1 ||
	    (features & 0x42) != 0x42 || (features & ~0x162c2u) ||
	    (ro & (0x200u | 0x10000u)) || emmc_le32(sb + 232) ||
	    emmc_le32(sb + 20) || emmc_le32(sb + 24) != 2 ||
	    emmc_le32(sb + 28) != 2 ||
	    !bpg || bpg > 32768 || !ipg || ipg > 32768 || ipg % (4096 / a8_fs.inode_size) ||
	    blocks < A8_FILE_BLOCKS || blocks > a8_fs.blocks ||
	    ((features & 0x80) && emmc_le32(sb + 336))) {
		return EINVAL;
	}
	a8_fs.inodes = emmc_le32(sb);
	a8_fs.blocks = blocks;
	a8_fs.per_group = ipg;
	a8_fs.desc = (features & 0x80) ? a8_u16(sb + 254) : 32;
	if (((features & 0x80) && a8_fs.desc != 64) ||
	    (uint64_t)a8_fs.inodes > (uint64_t)((blocks - 1) / bpg + 1) * ipg) {
		return EINVAL;
	}
	a8_fs.checksums = (ro & 0x400) != 0;
	if (a8_fs.checksums) {
		if (sb[373] != 1 || a8_crc32c(~0u, sb, 1020) != emmc_le32(sb + 1020)) {
			return EINVAL;
		}
		a8_fs.seed = (features & 0x2000) ? emmc_le32(sb + 624) :
		    a8_crc32c(~0u, sb + 104, 16);
	}
	return 0;
}

static int
a8_inode(uint32_t ino, uint8_t *inode)
{
	if (!ino || ino > a8_fs.inodes) {
		return EINVAL;
	}
	uint32_t group = (ino - 1) / a8_fs.per_group;
	uint32_t index = (ino - 1) % a8_fs.per_group;
	uint32_t per_block = 4096 / a8_fs.desc;
	int err = a8_read_block(1 + group / per_block, a8_fs.buf);
	if (err) {
		return err;
	}
	uint8_t *g = a8_fs.buf + group % per_block * a8_fs.desc;
	if (a8_fs.checksums) {
		uint16_t sum = a8_u16(g + 30);
		g[30] = g[31] = 0;
		if ((uint16_t)a8_crc32c(a8_crc_number(a8_fs.seed, group), g, a8_fs.desc) != sum) {
			return EINVAL;
		}
	}
	uint32_t table = emmc_le32(g + 8);
	uint32_t per_inode_block = 4096 / a8_fs.inode_size;
	if (!table || table >= a8_fs.blocks || index / per_inode_block >= a8_fs.blocks - table ||
	    (a8_fs.desc == 64 && emmc_le32(g + 40))) {
		return EINVAL;
	}
	err = a8_read_block(table + index / per_inode_block, a8_fs.buf);
	if (err) {
		return err;
	}
	memcpy(inode, a8_fs.buf + index % per_inode_block * a8_fs.inode_size, a8_fs.inode_size);
	if (a8_fs.checksums) {
		uint32_t sum = a8_u16(inode + 124) | (uint32_t)a8_u16(inode + 130) << 16;
		inode[124] = inode[125] = inode[130] = inode[131] = 0;
		a8_fs.file_seed = a8_crc32c(a8_crc_number(a8_fs.seed, ino), inode + 100, 4);
		if (a8_u16(inode + 128) < 4 || a8_crc32c(a8_fs.file_seed, inode, a8_fs.inode_size) != sum) {
			return EINVAL;
		}
	}
	/* Require an allocated inode with extents. No encryption, compression,
	 * inline data, verity or case folding on either object. */
	uint32_t flags = emmc_le32(inode + 32);
	if (!(flags & 0x80000u) || (flags & 0x50100804u) ||
	    emmc_le32(inode + 20) || !a8_u16(inode + 26)) {
		return EINVAL;
	}
	return 0;
}

/* The outer path is exactly /a8ios16.img. Only a small, linear root
 * directory is supported. No symlinks, directory traversal or htree. */
static int
a8_find_file(uint8_t *inode)
{
	static const char name[] = "a8ios16.img";
	int err = a8_inode(2, inode);
	if (err) {
		return err;
	}
	const uint8_t *map = inode + 40;
	uint32_t block = emmc_le32(map + 20);
	if ((a8_u16(inode) & 0xf000) != 0x4000 || (emmc_le32(inode + 32) & 0x1000) ||
	    emmc_le32(inode + 4) != 4096 || emmc_le32(inode + 108) ||
	    a8_u16(map) != 0xf30a || a8_u16(map + 2) != 1 ||
	    a8_u16(map + 4) != 4 || a8_u16(map + 6) || emmc_le32(map + 12) ||
	    emmc_le32(map + 16) != 1 || !block) {
		return EINVAL;
	}
	err = a8_read_block(block, a8_fs.buf);
	if (err) {
		return err;
	}
	uint32_t end = 4096, found = 0;
	if (a8_fs.checksums) {
		end -= 12;
		if (emmc_le32(a8_fs.buf + end) || emmc_le32(a8_fs.buf + end + 4) != 0xde00000cu ||
		    a8_crc32c(a8_fs.file_seed, a8_fs.buf, end) != emmc_le32(a8_fs.buf + end + 8)) {
			return EINVAL;
		}
	}
	for (unsigned i = 0; i < end;) {
		if (end - i < 8) {
			return EINVAL;
		}
		const uint8_t *p = a8_fs.buf + i;
		unsigned len = a8_u16(p + 4);
		if (len < 8 || len % 4 || len > end - i || p[6] > len - 8) {
			return EINVAL;
		}
		if (emmc_le32(p) && p[6] == sizeof(name) - 1 && !memcmp(p + 8, name, p[6])) {
			if (found || p[7] != 1) {
				return EINVAL;
			}
			found = emmc_le32(p);
		}
		i += len;
	}
	if (found < 11) {
		return ENOENT;
	}
	err = a8_inode(found, inode);
	if (err) {
		return err;
	}
	if ((a8_u16(inode) & 0xf000) != 0x8000 || a8_u16(inode + 26) != 1 ||
	    a8_u16(inode + 2) || a8_u16(inode + 120) || (a8_u16(inode) & 0022) ||
	    emmc_le32(inode + 4) || emmc_le32(inode + 108) != 4) {
		return EINVAL;
	}
	return 0;
}

static int
a8_extents(const uint8_t *header, unsigned depth, bool root, uint32_t *next)
{
	unsigned n = a8_u16(header + 2);
	unsigned capacity = root ? 4 : 340;
	if (a8_u16(header) != 0xf30a || !n || n > capacity ||
	    a8_u16(header + 4) != capacity || a8_u16(header + 6) != depth ||
	    depth > A8_EXTENT_DEPTH || ++a8_fs.nodes > 64) {
		return EINVAL;
	}
	if (!root && a8_fs.checksums &&
	    a8_crc32c(a8_fs.file_seed, header, 4092) != emmc_le32(header + 4092)) {
		return EINVAL;
	}
	for (unsigned i = 0; i < n; i++) {
		const uint8_t *p = header + 12 + 12 * i;
		if (emmc_le32(p) != *next) {
			return EINVAL; /* no holes, duplicate logical ranges or reordered nodes */
		}
		if (depth) {
			uint8_t *child = a8_fs.tree[depth - 1];
			uint32_t block = emmc_le32(p + 4);
			if (!block || a8_u16(p + 8)) {
				return EINVAL;
			}
			int err = a8_read_block(block, child);
			if (!err) {
				err = a8_extents(child, depth - 1, false, next);
			}
			if (err) {
				return err;
			}
		} else {
			uint32_t len = a8_u16(p + 4), start = emmc_le32(p + 8);
			if (!len || len > 32768 || len > A8_FILE_BLOCKS - *next ||
			    a8_u16(p + 6) || !start || start >= a8_fs.blocks ||
			    len > a8_fs.blocks - start || a8_nruns >= A8_MAX_RUNS) {
				return EINVAL;
			}
			for (unsigned j = 0; j < a8_nruns; j++) {
				struct a8_run *r = &a8_runs[j];
				if (r->physical < start + len && start < r->physical + r->count) {
					return EINVAL;
				}
			}
			a8_runs[a8_nruns++] = (struct a8_run){ *next, start, len };
			*next += len;
		}
	}
	return 0;
}

static int
a8_file_read(uint64_t sector, uint8_t *buf)
{
	if (sector >= A8_FILE_SECTORS) {
		return EINVAL;
	}
	uint32_t block = (uint32_t)sector / 8;
	unsigned lo = 0, hi = a8_nruns;
	while (lo < hi) {
		unsigned mid = lo + (hi - lo) / 2;
		const struct a8_run *r = &a8_runs[mid];
		if (block < r->logical) {
			hi = mid;
		} else if (block - r->logical >= r->count) {
			lo = mid + 1;
		} else {
			uint32_t phys = r->physical + (block - r->logical);
			return emmc_read_sector(a8_fs.start + phys * 8 + ((uint32_t)sector & 7), buf);
		}
	}
	return EINVAL;
}

static int
a8_file_prepare(uint64_t first, uint64_t sectors)
{
	uint8_t inode[512];
	uint32_t next = 0;
	a8_nruns = a8_fs.nodes = 0;
	int err = a8_super(first, sectors);
	if (err) {
		sweet_early_mark(292, "unsupported or dirty ext4");
		return err;
	}
	sweet_early_mark(292, "ext4 superblock OK");
	err = a8_find_file(inode);
	if (err) {
		sweet_early_mark(293, err == ENOENT ? "a8ios16.img missing" : "ext4 directory or inode failed");
		return err;
	}
	sweet_early_mark(293, "a8ios16.img inode OK");
	err = a8_extents(inode + 40, a8_u16(inode + 46), true, &next);
	if (err || next != A8_FILE_BLOCKS) {
		sweet_early_mark(294, "invalid or incomplete file extents");
		return err ? err : EINVAL;
	}
	sweet_early_mark(294, "16 GiB ext4 extent map ready");
	uint8_t *vh = a8_fs.buf;
	err = a8_file_read(2, vh);
	if (!err) {
		err = a8_file_read(A8_FILE_SECTORS - 2, vh + 512);
	}
	/* Match the two headers of the local non-journaled 20H392 test
	 * image. The header CRC identifies the layout, not the file data. */
	if (err || memcmp(vh, vh + 512, 512) ||
	    memcmp(vh, "HX\0\5\200\0\1\0", 8) ||
	    (emmc_crc32(~0u, vh, 512) ^ ~0u) != 0xcffb4548u) {
		sweet_early_mark(295, "20H392 HFSX header mismatch or I/O");
		return err ? err : EINVAL;
	}
	sweet_early_mark(295, "20H392 HFSX header pair OK");
	return 0;
}
