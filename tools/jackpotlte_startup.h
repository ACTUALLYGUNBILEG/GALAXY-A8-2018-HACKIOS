/* Private A8FILES1/2 fixture, read-only. Operate on a prevalidated, immutable
 * little-endian table in memory. No device I/O or executable mappings.
 * The caller owns the table and the backing image for the full lifetime.
 */
#ifndef JACKPOTLTE_STARTUP_H
#define JACKPOTLTE_STARTUP_H

#include <stddef.h>
#ifdef KERNEL
#include <sys/types.h>
#include <libkern/libkern.h>
#else
#include <stdint.h>
#include <string.h>
#endif

#define A8_FILES_BASE 1490944u
#define A8_FILES_PAGE 16384u
#define A8_FILES_NATIVE 4096u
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

/* Executables keep their original 16 KiB boundaries. The compact
 * format pads data and link extents to a 4 KiB storage block.
 */
static inline uint32_t
a8_files_extent(const struct a8_file_table *t, const struct a8_file_entry *e)
{
	uint32_t unit = ((e->mode & A8_FILES_KIND) == A8_FILES_REG &&
	    (e->mode & 0111)) ? A8_FILES_PAGE : t->page;
	return (e->length + unit - 1) & ~(unit - 1);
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
	    !((!memcmp(t->magic, "A8FILES1", 8) && t->page == A8_FILES_PAGE) ||
	    (!memcmp(t->magic, "A8FILES2", 8) && t->page == A8_FILES_NATIVE)) ||
	    t->unit != sizeof(struct a8_file_entry) || !t->count || t->count > A8_FILES_MAX ||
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
			if (kind != A8_FILES_REG || !(e->mode & 0111) || e->offset != (dyld ? 557056u : 0u) ||
			    e->length != (dyld ? 922912u : 541600u)) {
				return 0;
			}
		} else if (kind == A8_FILES_DIR) {
			if (e->length || e->offset) {
				return 0;
			}
		} else {
			if (kind == A8_FILES_REG && (e->mode & 0111)) {
				cursor = a8_files_round(cursor);
			}
			if (cursor > size || (kind != A8_FILES_REG && kind != A8_FILES_LINK) || !e->length ||
			    e->length > 4194304u || e->offset != cursor ||
			    a8_files_extent(t, e) > size - cursor) {
				return 0;
			}
			cursor += a8_files_extent(t, e);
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
	uint32_t remaining = (paging ? a8_files_extent(t, e) : e->length) - (uint32_t)off;
	*disk_offset = e->offset + (uint32_t)off;
	*count = requested < remaining ? requested : remaining;
	return 1;
}

/* A compact data extent can end partway through a 16 KiB VM page.
 * Read only file bytes from the backing store. Never expose the following
 * extent as padding. The reader must return zero only on an exact read.
 * Destination and immutable table must be disjoint. */
typedef int (*a8_files_reader)(void *, uint32_t, void *, uint32_t);

static inline int
a8_files_pagein(const struct a8_file_table *t, uint32_t id, uint64_t off,
    uint32_t page_size, void *dst, uint32_t length, a8_files_reader read_exact,
    void *context)
{
	uint32_t disk_offset, count;
	if (!t || !dst || !read_exact ||
	    (page_size != A8_FILES_NATIVE && page_size != A8_FILES_PAGE) ||
	    !length || length > 1048576u || (off & (page_size - 1)) || (length & (page_size - 1)) ||
	    !a8_files_range(t, id, off, length, 0, &disk_offset, &count) ||
	    disk_offset > t->size || count > t->size - disk_offset) {
		return 0;
	}
	if (read_exact(context, disk_offset, dst, count)) {
		memset(dst, 0, length);
		return 0;
	}
	memset((unsigned char *)dst + count, 0, length - count);
	return 1;
}

/* Classic XNU dirent records, for VFS conversion to the extended format.
 * Node zero is the implicit root. File IDs start at 2 and remain stable
 * across lookup, ".", ".." and repeated reads of the same table.
 * The caller checks access and commits the next offset only after copyout.
 */
struct a8_files_dirent {
	uint32_t ino;
	uint16_t reclen;
	uint8_t type, namelen;
	char name[80];
};

_Static_assert(offsetof(struct a8_files_dirent, name) == 8, "A8 dirent offset");

/* Return one record, zero at EOF, or -1 on invalid input. No partial
 * records or rounding of offsets in the middle of an entry. */
static inline int
a8_files_next(const struct a8_file_table *t, uint32_t dir, uint64_t offset,
    struct a8_files_dirent *out)
{
	if (!t || !out || dir > t->count || (offset & 3) || (dir &&
	    (t->entries[dir - 1].mode & A8_FILES_KIND) != A8_FILES_DIR)) {
		return -1;
	}
	for (uint32_t i = 0; i < t->count + 2; ++i) {
		uint32_t id;
		uint8_t type = 4; /* DT_DIR */
		const char *name;
		if (i < 2) {
			id = (i && dir) ? t->entries[dir - 1].parent : dir;
			name = i ? ".." : ".";
		} else {
			const struct a8_file_entry *e = &t->entries[i - 2];
			if (e->parent != dir) {
				continue;
			}
			id = i - 1;
			name = e->name;
			type = (uint8_t)((e->mode & A8_FILES_KIND) >> 12);
		}
		size_t len = strlen(name);
		uint16_t bytes = (uint16_t)(8 + ((len + 4) & ~(size_t)3));
		if (!offset) {
			memset(out, 0, sizeof(*out));
			out->ino = id + 2;
			out->reclen = bytes;
			out->type = type;
			out->namelen = (uint8_t)len;
			memcpy(out->name, name, len);
			return 1;
		}
		if (offset < bytes) {
			return -1;
		}
		offset -= bytes;
	}
	return offset ? -1 : 0;
}
#endif
