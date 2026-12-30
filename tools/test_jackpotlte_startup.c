/* PC test of a private A8FILES1 startup table. Never mount it on the host. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include "jackpotlte_startup.h"

static uint32_t
find_path(const struct a8_file_table *t, const char *path)
{
	uint32_t id = 0;
	while (*path == '/') {
		const char *s = ++path;
		while (*path && *path != '/') {
			++path;
		}
		id = a8_files_child(t, id, s, (size_t)(path - s));
		if (!id) {
			return 0;
		}
	}
	return *path ? 0 : id;
}

int
main(int argc, char **argv)
{
	assert(argc == 2);
	FILE *fp = fopen(argv[1], "rb");
	assert(fp && !fseek(fp, 0, SEEK_END));
	long size = ftell(fp);
	assert(size == 15810560 && !fseek(fp, A8_FILES_BASE, SEEK_SET));
	size_t available = (size_t)size - A8_FILES_BASE;
	struct a8_file_table *t = malloc(available);
	assert(t && fread(t, 1, available, fp) == available && !fclose(fp));
	assert(a8_files_valid(t, available, (uint32_t)size) && t->count == 652);
	assert(!a8_files_valid(t, sizeof(*t) + t->count * t->unit - 1, (uint32_t)size));
	assert(!a8_files_valid(t, available, (uint32_t)size - 1));
	uint32_t files = 0, pages = 0;
	for (uint32_t i = 1; i <= t->count; ++i) {
		struct a8_file_entry *e = &t->entries[i - 1];
		assert(a8_files_child(t, e->parent, e->name, strlen(e->name)) == i);
		uint32_t pos, n;
		assert(!a8_files_range(t, i, e->length, 1, 1, &pos, &n));
		assert(!a8_files_range(t, i, UINT64_MAX, 1, 0, &pos, &n));
		if ((e->mode & A8_FILES_KIND) != A8_FILES_REG) {
			assert(!a8_files_range(t, i, 0, 1, 0, &pos, &n));
			continue;
		}
		++files;
		for (uint32_t j = 0; j < e->length; j += 4096) {
			assert(a8_files_range(t, i, j, UINT32_MAX, 1, &pos, &n));
			assert(pos == e->offset + j && pos + n == e->offset + a8_files_round(e->length));
			assert(a8_files_range(t, i, j, UINT32_MAX, 0, &pos, &n));
			assert(pos == e->offset + j && pos + n == e->offset + e->length);
			++pages;
		}
		assert(a8_files_range(t, i, e->length - 1, 4096, 0, &pos, &n) && n == 1);
	}
	assert(files == 579);
	assert(find_path(t, "/System/Library/CoreServices/SpringBoard.app/SpringBoard"));
	assert(find_path(t, "/System/Library/CoreServices/SpringBoard.app/Info.plist"));
	assert(find_path(t, "/System/Library/xpc/launchd.plist"));
	assert(find_path(t, "/usr/libexec/backboardd") && find_path(t, "/usr/libexec/runningboardd"));
	assert(!find_path(t, "/sbin/Launchd") && !find_path(t, "/System/Library/Caches/Other"));
	uint32_t id = find_path(t, "/System/Library/Caches");
	assert(id);
	struct a8_file_entry *link = &t->entries[id - 1];
	const char *target = "/dev/a8hx/System/Library/Caches";
	assert((link->mode & A8_FILES_KIND) == A8_FILES_LINK && link->length == strlen(target));
	assert(!memcmp((const char *)t + (link->offset - A8_FILES_BASE), target, link->length));
	for (size_t i = 0; i < t->count; ++i) {
		struct a8_file_entry *e = &t->entries[i];
		struct a8_file_entry saved = *e;
		e->parent = (uint16_t)(i + 1);
		assert(!a8_files_valid(t, available, (uint32_t)size));
		*e = saved;
		e->offset ^= A8_FILES_PAGE;
		assert(!a8_files_valid(t, available, (uint32_t)size));
		*e = saved;
		memset(e->name, 'A', sizeof(e->name));
		assert(!a8_files_valid(t, available, (uint32_t)size));
		*e = saved;
	}
	printf("%u nodes, %u regular files, %u logical pages and %u corruptions passed\n",
	    t->count, files, pages, 3 * t->count);
	free(t);
	return 0;
}
