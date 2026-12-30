/* Private A8FILES1 fixture, read-only. Operate on a prevalidated, immutable
 * little-endian table in memory. No device I/O or executable mappings.
 * The caller owns the table and the backing image for the full lifetime.
 */
#ifndef JACKPOTLTE_STARTUP_H
#define JACKPOTLTE_STARTUP_H

#include <stdint.h>
#include <stddef.h>
#include <string.h>

#define A8_FILES_BASE 1490944u
#define A8_FILES_PAGE 16384u
#define A8_FILES_MAX  768u
#define A8_FILES_DIR  0040000u
#define A8_FILES_REG  0100000u
#define A8_FILES_LINK 0120000u
#define A8_FILES_KIND 0170000u

struct a8_file_entry {
	uint16_t parent, mode, uid, gid;
	uint32_t offset, length;
	char name[80];
};

struct a8_file_table {
	char magic[8];
	uint32_t count, unit, size, page, init, dyld;
	struct a8_file_entry entries[];
};

_Static_assert(sizeof(struct a8_file_table) == 32, "A8 header size");
_Static_assert(sizeof(struct a8_file_entry) == 96, "A8 entry size");

static inline uint32_t
a8_files_round(uint32_t n)
{
	return (n + A8_FILES_PAGE - 1) & ~(A8_FILES_PAGE - 1);
}

/* Parent zero is the implicit root. Case-sensitive lookup never follows
 * aliases. The VFS caller must keep normal per-component permission checks.
 */
static inline uint32_t
a8_files_child(const struct a8_file_table *t, uint32_t parent, const char *name, size_t n)
{
	if (!name || !n || n >= 80 || parent > t->count || memchr(name, 0, n)) {
		return 0;
	}
	for (uint32_t i = parent; i < t->count; ++i) {
		const struct a8_file_entry *e = &t->entries[i];
		if (e->parent == parent && !e->name[n] && !memcmp(e->name, name, n)) {
			return i + 1;
		}
	}
	return 0;
}

/* Table bounds, hierarchy and extent checks only. Original file bytes,
 * hashes, mode, path order and exact alias targets are verified on the PC.
 */
static inline int
a8_files_valid(const struct a8_file_table *t, size_t available, uint32_t size)
{
	if (!t || (uintptr_t)t % _Alignof(struct a8_file_table) || available < sizeof(*t) ||
	    memcmp(t->magic, "A8FILES1", 8) || t->unit != sizeof(struct a8_file_entry) ||
	    t->page != A8_FILES_PAGE || !t->count || t->count > A8_FILES_MAX ||
	    size != t->size || size > 32u * 1024 * 1024 || size < A8_FILES_BASE ||
	    !t->init || t->init > t->count || !t->dyld || t->dyld > t->count || t->init == t->dyld) {
		return 0;
	}
	uint32_t used = (uint32_t)sizeof(*t) + t->count * t->unit;
	uint32_t cursor = A8_FILES_BASE + a8_files_round(used);
	if (available < used || cursor > size) {
		return 0;
	}
	for (uint32_t i = 0; i < t->count; ++i) {
		const struct a8_file_entry *e = &t->entries[i];
		if (e->parent > i || (e->parent &&
		    (t->entries[e->parent - 1].mode & A8_FILES_KIND) != A8_FILES_DIR)) {
			return 0;
		}
		size_t n = 0;
		while (n < sizeof(e->name) && e->name[n]) {
			if (e->name[n] < ' ' || e->name[n] > '~' || e->name[n] == '/') {
				return 0;
			}
			++n;
		}
		if (!n || n == sizeof(e->name) || !strcmp(e->name, ".") || !strcmp(e->name, "..") ||
		    a8_files_child(t, e->parent, e->name, n) != i + 1) {
			return 0;
		}
		for (size_t j = n; j < sizeof(e->name); ++j) {
			if (e->name[j]) {
				return 0;
			}
		}
		uint32_t kind = e->mode & A8_FILES_KIND;
		if (i + 1 == t->init || i + 1 == t->dyld) {
			int dyld = i + 1 == t->dyld;
			if (kind != A8_FILES_REG || e->offset != (dyld ? 557056u : 0u) ||
			    e->length != (dyld ? 922912u : 541600u)) {
				return 0;
			}
		} else if (kind == A8_FILES_DIR) {
			if (e->length || e->offset) {
				return 0;
			}
		} else {
			if ((kind != A8_FILES_REG && kind != A8_FILES_LINK) || !e->length ||
			    e->length > 4194304u || e->offset != cursor ||
			    a8_files_round(e->length) > size - cursor) {
				return 0;
			}
			cursor += a8_files_round(e->length);
		}
	}
	uint32_t sbin = a8_files_child(t, 0, "sbin", 4);
	uint32_t usr = a8_files_child(t, 0, "usr", 3);
	uint32_t lib = a8_files_child(t, usr, "lib", 3);
	return cursor == size && sbin && usr && lib &&
	       a8_files_child(t, sbin, "launchd", 7) == t->init &&
	       a8_files_child(t, lib, "dyld", 4) == t->dyld;
}

/* Limit normal reads to logical EOF and paging reads to the file's own
 * zero-padded tail. No block may be borrowed from the next extent.
 */
static inline int
a8_files_range(const struct a8_file_table *t, uint32_t id, uint64_t off,
    uint32_t requested, int paging, uint32_t *disk_offset, uint32_t *count)
{
	if (!id || id > t->count || !disk_offset || !count) {
		return 0;
	}
	const struct a8_file_entry *e = &t->entries[id - 1];
	if ((e->mode & A8_FILES_KIND) != A8_FILES_REG || off >= e->length || !requested) {
		return 0;
	}
	uint32_t remaining = (paging ? a8_files_round(e->length) : e->length) - (uint32_t)off;
	*disk_offset = e->offset + (uint32_t)off;
	*count = requested < remaining ? requested : remaining;
	return 1;
}
#endif
