/* PC test of a private A8FILES1/2 startup table. Never mount it on the host. */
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

static void
check_directories(const struct a8_file_table *t, FILE *stream)
{
	uint8_t seen[A8_FILES_MAX + 1] = { 0 };
	struct a8_files_dirent record;
	uint32_t jobs = find_path(t, "/System/Library/LaunchDaemons");
	uint32_t bundle = find_path(t, "/System/Library/CoreServices/SpringBoard.app");
	assert(jobs && bundle);
	uint32_t dirs = 0, entries = 0;
	for (uint32_t id = 0; id <= t->count; ++id) {
		if (id && (t->entries[id - 1].mode & A8_FILES_KIND) != A8_FILES_DIR) {
			assert(a8_files_next(t, id, 0, &record) == -1);
			continue;
		}
		++dirs;
		if (stream) assert(fwrite(&id, sizeof(id), 1, stream) == 1);
		uint64_t pos = 0;
		uint32_t n = 0;
		int status;
		while ((status = a8_files_next(t, id, pos, &record)) == 1) {
			assert(record.namelen == strlen(record.name));
			assert(record.reclen <= sizeof(record) && !(record.reclen & 3));
			assert(record.reclen >= 8 + record.namelen + 1);
			for (size_t j = record.namelen; j < sizeof(record.name); ++j) {
				assert(!record.name[j]);
			}
			if (n < 2) {
				assert(!strcmp(record.name, n ? ".." : ".") && record.type == 4);
				assert(record.ino == 2 + ((n && id) ? t->entries[id - 1].parent : id));
			} else {
				uint32_t child = a8_files_child(t, id, record.name, record.namelen);
				assert(child && record.ino == child + 2 && !seen[child]);
				seen[child] = 1;
				assert(record.type == (t->entries[child - 1].mode >> 12));
				++entries;
			}
			struct a8_files_dirent repeat;
			assert(a8_files_next(t, id, pos, &repeat) == 1);
			assert(!memcmp(&repeat, &record, sizeof(record)));
			assert(a8_files_next(t, id, pos + 1, &repeat) == -1);
			assert(a8_files_next(t, id, pos + 4, &repeat) == -1);
			if (stream) assert(fwrite(&record, 1, record.reclen, stream) == record.reclen);
			pos += record.reclen;
			++n;
		}
		assert(!status && n >= 2 && a8_files_next(t, id, pos + 4, &record) == -1);
		if (stream) {
			uint32_t end = 0;
			assert(fwrite(&end, sizeof(end), 1, stream) == 1);
		}
		if (!id) assert(n == 9 + 2);
		if (id == jobs) assert(n == 489 + 2);
		if (id == bundle) assert(n == 77 + 2);
	}
	assert(entries == t->count && a8_files_next(t, t->count + 1, 0, &record) == -1);
	assert(a8_files_next(t, 0, UINT64_MAX - 3, &record) == -1);
	printf("%u directories enumerated %u unique children including 489 jobs and 77 bundle entries\n",
	    dirs, entries);
}

int
main(int argc, char **argv)
{
	assert(argc == 2 || argc == 3);
	FILE *fp = fopen(argv[1], "rb");
	assert(fp && !fseek(fp, 0, SEEK_END));
	long size = ftell(fp);
	assert((size == 15810560 || size == 8884224) && !fseek(fp, A8_FILES_BASE, SEEK_SET));
	size_t available = (size_t)size - A8_FILES_BASE;
	struct a8_file_table *t = malloc(available);
	assert(t && fread(t, 1, available, fp) == available && !fclose(fp));
	assert(a8_files_valid(t, available, (uint32_t)size) && t->count == 652);
	assert(!a8_files_valid(t, sizeof(*t) + t->count * t->unit - 1, (uint32_t)size));
	assert(!a8_files_valid(t, available, (uint32_t)size - 1));
	t->page ^= A8_FILES_NATIVE | A8_FILES_PAGE;
	assert(!a8_files_valid(t, available, (uint32_t)size));
	t->page ^= A8_FILES_NATIVE | A8_FILES_PAGE;
	uint32_t files = 0, pages = 0, programs = 0;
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
		uint32_t unit = t->page;
		if (e->mode & 0111) {
			++programs;
			unit = A8_FILES_PAGE;
		}
		uint32_t padded = ((e->length + unit - 1) / unit) * unit;
		assert(e->offset % unit == 0 && e->offset + padded <= size);
		if (e->offset >= A8_FILES_BASE) {
			const unsigned char *data = (const unsigned char *)t + (e->offset - A8_FILES_BASE);
			for (uint32_t j = e->length; j < padded; ++j) assert(!data[j]);
		}
		for (uint32_t j = 0; j < e->length; j += 4096) {
			assert(a8_files_range(t, i, j, UINT32_MAX, 1, &pos, &n));
			assert(pos == e->offset + j && pos + n == e->offset + padded);
			assert(a8_files_range(t, i, j, UINT32_MAX, 0, &pos, &n));
			assert(pos == e->offset + j && pos + n == e->offset + e->length);
			++pages;
		}
		assert(a8_files_range(t, i, e->length - 1, 4096, 0, &pos, &n) && n == 1);
	}
	assert(files == 579 && programs == 6 && pages == 2137);
	FILE *stream = NULL;
	if (argc == 3) {
		stream = fopen(argv[2], "wbx");
		assert(stream);
	}
	check_directories(t, stream);
	if (stream) assert(!fclose(stream));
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
