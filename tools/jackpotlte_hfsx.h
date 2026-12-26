/* Read-only 20H392 HFSX catalog probe for the A8 md0 diagnostic.
 * Catalog keys use binary UTF-16BE ordering. Only the fixed paths below,
 * inline extents and the observed three-level catalog are supported.
 * No VFS registration, filesystem mutation or execution of image data.
 * Structures: Apple Technical Note TN1150, HFS Plus Volume Format.
 */
#define A8_NODE_BYTES 8192u
#define A8_CATALOG_NODES 20480u

static struct {
	uint8_t catalog[80], node[A8_NODE_BYTES];
	uint32_t root;
} a8_hx;

static uint16_t
a8_be16(const uint8_t *p)
{
	return (uint16_t)((uint16_t)p[0] << 8 | p[1]);
}

static uint32_t
a8_be32(const uint8_t *p)
{
	return (uint32_t)a8_be16(p) << 16 | a8_be16(p + 2);
}

/* Read a sector through a data fork, then through the verified ext4 map.
 * For this fixture every inspected fork is smaller than 4 GiB. */
static int
a8_hx_sector(const uint8_t *fork, uint32_t sector, uint8_t *out)
{
	uint32_t size = a8_be32(fork + 4);
	uint32_t blocks = a8_be32(fork + 12);
	if (a8_be32(fork) || !size || sector > (size - 1) / 512 ||
	    blocks > A8_FILE_BLOCKS || blocks < (size - 1) / 4096 + 1) {
		return EINVAL;
	}
	uint32_t target = 0, block = sector / 8, base = 0;
	for (unsigned i = 0; i < 8; i++) {
		const uint8_t *extent = fork + 16 + 8 * i;
		uint32_t start = a8_be32(extent), len = a8_be32(extent + 4);
		if (!len) {
			if (start || base != blocks) {
				return EINVAL;
			}
			continue;
		}
		if (!start || start >= A8_FILE_BLOCKS || len > A8_FILE_BLOCKS - start ||
		    len > blocks - base) {
			return EINVAL;
		}
		if (block >= base && block - base < len) {
			target = start + (block - base);
		}
		base += len;
	}
	if (!target || base != blocks) {
		return EINVAL;
	}
	return a8_file_read(target * 8 + (sector & 7), out);
}

/* Clip before arithmetic on the caller's offset. On an I/O failure the
 * prefix already copied is reported separately. Never return fork slack. */
static int
a8_hx_read(const uint8_t *fork, int64_t offset, uint8_t *out, size_t count, size_t *done)
{
	uint32_t size = a8_be32(fork + 4);
	*done = 0;
	if (offset < 0 || a8_be32(fork)) {
		return EINVAL;
	}
	if (offset >= size || count == 0) {
		return 0;
	}
	uint32_t pos = (uint32_t)offset;
	count = MIN(count, (size_t)(size - pos));
	while (*done < count) {
		uint32_t skip = pos % 512;
		size_t n = MIN(count - *done, (size_t)(512 - skip));
		int err = a8_hx_sector(fork, pos / 512, a8_fs.buf);
		if (err) {
			return err;
		}
		memcpy(out + *done, a8_fs.buf + skip, n);
		*done += n;
		pos += (uint32_t)n;
	}
	return 0;
}

static int
a8_hx_node(uint32_t number)
{
	if (number >= A8_CATALOG_NODES) {
		return EINVAL;
	}
	for (unsigned i = 0; i < A8_NODE_BYTES / 512; i++) {
		int err = a8_hx_sector(a8_hx.catalog, number * (A8_NODE_BYTES / 512) + i,
		    a8_hx.node + 512 * i);
		if (err) {
			return err;
		}
	}
	return 0;
}

/* Names are ASCII with explicit length to include the four NULs in the
 * private hard-link directory. Other keys can contain any UTF-16 units. */
static int
a8_hx_compare(const uint8_t *key, uint32_t parent, const char *name, size_t length)
{
	uint32_t id = a8_be32(key + 2);
	if (id != parent) {
		return id < parent ? -1 : 1;
	}
	unsigned n = a8_be16(key + 6);
	for (unsigned i = 0; i < n && i < length; i++) {
		unsigned unit = a8_be16(key + 8 + i * 2);
		if (unit != (uint8_t)name[i]) {
			return unit < (uint8_t)name[i] ? -1 : 1;
		}
	}
	return n < length ? -1 : n > length ? 1 : 0;
}

/* The result points into the shared node buffer until the next lookup. */
static int
a8_hx_lookup(uint32_t root, uint32_t parent, const char *name, size_t length,
    uint16_t type, const uint8_t **result)
{
	const uint8_t *node = a8_hx.node;
	uint32_t number = root;
	for (unsigned level = 3; level; level--) {
		if (!number) {
			return EINVAL;
		}
		int err = a8_hx_node(number);
		if (err) {
			return err;
		}
		uint16_t n = a8_be16(node + 10);
		if (node[8] != (level == 1 ? 0xff : 0) || node[9] != level ||
		    !n || n > (A8_NODE_BYTES - 16) / 12) {
			return EINVAL;
		}
		uint32_t limit = A8_NODE_BYTES - 2 * (n + 1);
		const uint8_t *match = NULL;
		unsigned bytes = 0;
		unsigned start = a8_be16(node + A8_NODE_BYTES - 2);
		if (start != 14) {
			return EINVAL;
		}
		for (unsigned i = 0; i < n; i++) {
			unsigned end = a8_be16(node + A8_NODE_BYTES - 4 - 2 * i);
			if (end > limit || start + 10 > end) {
				return EINVAL;
			}
			const uint8_t *key = node + start;
			unsigned chars = a8_be16(key + 6), body = start + 8 + chars * 2;
			if (chars > 255 || a8_be16(key) != 6 + chars * 2 ||
			    body + 2 > end || (level > 1 && end - body != 4)) {
				return EINVAL;
			}
			int cmp = a8_hx_compare(key, parent, name, length);
			if (level == 1 ? cmp == 0 : cmp <= 0) {
				if (match && level == 1) {
					return EINVAL;
				}
				match = node + body;
				bytes = end - body;
			}
			start = end;
		}
		if (!match) {
			return ENOENT;
		}
		if (level == 1) {
			if (a8_be16(match) != type || bytes != (type == 1 ? 88u : 248u)) {
				return EINVAL;
			}
			*result = match;
			return 0;
		}
		number = a8_be32(match);
	}
	return EINVAL;
}

/* Consume the alias before reusing the shared catalog node buffer. */
static int
a8_hx_resolve_link(uint32_t root, const uint8_t **record)
{
	const uint8_t *rec = *record;
	static const char dir[] = "\0\0\0\0HFS+ Private Data";
	uint32_t ino = a8_be32(rec + 44);
	if (memcmp(rec + 48, "hlnkhfs+", 8) || !ino) {
		return EINVAL;
	}
	int err = a8_hx_lookup(root, 2, dir, sizeof(dir) - 1, 1, &rec);
	if (err) {
		return err;
	}
	char name[15]; /* iNode plus at most ten decimal digits */
	size_t start = sizeof(name);
	do {
		name[--start] = (char)('0' + ino % 10);
		ino /= 10;
	} while (ino);
	start -= 5;
	memcpy(name + start, "iNode", 5);
	err = a8_hx_lookup(root, a8_be32(rec + 8), name + start, sizeof(name) - start, 2, &rec);
	if (err) {
		return err;
	}
	*record = rec;
	return 0;
}

static int
a8_hx_file(uint32_t root, const char *path, bool link, uint32_t size, uint32_t expected)
{
	uint32_t parent = 2;
	const uint8_t *rec = NULL;
	for (;;) {
		const char *end = path;
		while (*end && *end != '/') {
			end++;
		}
		int err = a8_hx_lookup(root, parent, path, (size_t)(end - path),
		    *end ? 1 : 2, &rec);
		if (err) {
			return err;
		}
		if (!*end) {
			break;
		}
		parent = a8_be32(rec + 8);
		path = end + 1;
	}
	if (link) {
		int err = a8_hx_resolve_link(root, &rec);
		if (err) {
			return err;
		}
	}
	if (a8_be32(rec + 32) || a8_be16(rec + 42) != 0100755 ||
	    a8_be32(rec + 44) != (link ? 2u : 1u) || a8_be32(rec + 92) != size) {
		return EINVAL;
	}
	uint32_t crc = ~0u;
	for (uint32_t offset = 0; offset < size; offset += 512) {
		int err = a8_hx_sector(rec + 88, offset / 512, a8_fs.buf);
		if (err) {
			return err;
		}
		crc = emmc_crc32(crc, a8_fs.buf, MIN(512u, size - offset));
	}
	return (crc ^ ~0u) == expected ? 0 : EIO;
}

static int
a8_hx_probe(void)
{
	/* a8_file_prepare left the verified pair in a8_fs.buf. */
	memcpy(a8_hx.catalog, a8_fs.buf + 272, sizeof(a8_hx.catalog));
	if (a8_be32(a8_hx.catalog + 4) != A8_CATALOG_NODES * A8_NODE_BYTES) {
		return EINVAL;
	}
	int err = a8_hx_node(0);
	if (err) {
		return err;
	}
	const uint8_t *node = a8_hx.node;
	uint32_t root = a8_be32(node + 16);
	if (node[8] != 1 || a8_be16(node + 14) != 3 ||
	    a8_be16(node + 32) != A8_NODE_BYTES || a8_be32(node + 36) != A8_CATALOG_NODES ||
	    node[51] != 0xbc) {
		return EINVAL;
	}
	sweet_early_mark(315, "v46 binary HFSX catalog ready");
	a8_hx.root = root;
	static const struct {
		const char *path, *pass, *failed;
		uint32_t size, crc;
		bool link;
	} tests[] = {
		{ "sbin/launchd", "launchd bytes OK", "launchd read failed", 541600, 0x0dfa29eeu, false },
		{ "usr/lib/dyld", "dyld bytes OK", "dyld read failed", 922912, 0x7ee75892u, false },
		{ "System/Library/CoreServices/SpringBoard.app/SpringBoard",
		    "SpringBoard bytes OK", "SpringBoard read failed", 112960, 0x5935144fu, false },
		{ "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64",
		    "dyld cache main OK", "dyld cache read failed", 393216, 0x37d65434u, true }
	};
	for (unsigned i = 0; i < sizeof(tests) / sizeof(tests[0]); i++) {
		err = a8_hx_file(root, tests[i].path, tests[i].link, tests[i].size, tests[i].crc);
		sweet_early_mark(316 + i, err ? tests[i].failed : tests[i].pass);
		if (err) {
			return err;
		}
	}
	return 0;
}
