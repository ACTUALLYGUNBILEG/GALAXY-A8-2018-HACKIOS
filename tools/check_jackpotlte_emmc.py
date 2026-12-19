#!/usr/bin/env python3
"""Run the A8 GPT parser and block strategy with no device.

Uses the functions from jackpotlte_emmc.c, replacing XNU buffers, MMIO and
block completion with a minimal host harness. CC may be set to "zig cc".
Optional --boot checks the HFSX slice in a packed BOOT image.
Optional --root reads a local HFSX image via a synthetic GPT partition.
Add --outer to read the image as /a8ios16.img on an ext4 test volume.
"""
import argparse
import os
import re
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile
import zlib


# Match the measured start LBA for file mode without copying private GPT sectors.
USERDATA_START = 8480768


def fixture(case, root_sectors=0, *, start_lba=2048):
    entries = bytearray(128 * 128)
    indices = {"wrong-slot": [12], "duplicate": [11, 12]}.get(case, [11])
    if root_sectors and case != "wrong-slot":
        indices = [24]
    for index in indices:
        at = index * 128
        entries[at] = int(case != "deleted")
        start = 32 if case == "outside" else start_lba
        end = start + (root_sectors - 1 if root_sectors else 65534 if case == "size" else 65535)
        struct.pack_into("<QQ", entries, at + 32, start, end)
        name = "USERDATA" if root_sectors else "BOOTX" if case == "prefix" else "BOOT"
        entries[at + 56:at + 56 + len(name) * 2] = name.encode("utf-16-le")
    hdr = bytearray(512)
    backup = max(131071, start_lba + root_sectors + 33)
    struct.pack_into("<8s4I4Q16xQIII", hdr, 0, b"EFI PART", 0x10000, 92, 0, 0,
                     1, backup, 33 if case == "overlap" else 34, backup - 33,
                     2, 128, 128, zlib.crc32(entries))
    struct.pack_into("<I", hdr, 16, zlib.crc32(hdr[:92]))
    if case == "header-crc":
        hdr[56] ^= 1
    if case == "entries-crc":
        entries[-1] ^= 1
    return hdr + entries


STUBS = r"""
#define _FILE_OFFSET_BITS 64
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#define fseeko _fseeki64
#define ftello _ftelli64
#endif
#define DEV_BSIZE 512
#define B_READ 1
#define FWRITE 2
#define MIN(a,b) ((a)<(b)?(a):(b))
#define strlcpy(d,s,n) snprintf((d),(n),"%s",(s))
static unsigned stage, reports;
static const char *detail;
static void sweet_early_mark(unsigned id, const char *text) {
    stage = id;
    detail = text;
    reports++;
}
#define lck_mtx_lock(p) ((void)0)
#define lck_mtx_unlock(p) ((void)0)
#define caddr_t char *
#define buf_count(b) ((b)->count)
#define buf_flags(b) ((b)->flags)
#define buf_blkno(b) ((b)->sector)
#define buf_setresid(b,n) ((b)->resid=(n))
#define buf_map(b,p) (*(p)=(b)->data,0)
#define buf_unmap(b) ((void)0)
#define buf_seterror(b,e) ((b)->error=(e))
#define buf_biodone(b) ((b)->completed++)
struct buffer {
    uint32_t flags, count, resid;
    int64_t sector;
    int error, completed;
    char data[65536];
};
typedef struct buffer *buf_t;
static bool emmc_diag=true, emmc_ready, emmc_fixture, emmc_first_read;
static uint8_t disk[33][512], emmc_bounce[512];
static uint32_t emmc_secsize=512, reads, fail;
static char emmc_partition_name[16];
/* Match Darwin's uint64_t for the driver's %llu output. */
static unsigned long long emmc_first_lba, emmc_nsectors;
static FILE *image;
static int corrupt;
static bool file_test;
#define __unused
#define dev_t int
#define u_long unsigned long
struct proc;
static uint64_t image_sectors;
static int emmc_probe_error(int, const char *);
static int emmc_read_sector(uint32_t lba, uint8_t *out) {
    if (lba == fail) return emmc_probe_error(ETIMEDOUT, "eMMC CMD17 timeout");
    if (!emmc_ready && lba < 2048) {
        assert(lba >= 1 && lba <= 33);
        memcpy(out,disk[lba-1],512);
    } else if (image) {
        assert(lba >= 2048 && lba - 2048 < image_sectors);
        if (!emmc_ready && !file_test) {
            assert(lba == 2048 + 32768 + (reads == 0 ? 2 : 16382));
            assert(reads < 2);
        }
        assert(!fseeko(image, (int64_t)(lba - 2048) * 512, SEEK_SET));
        assert(fread(out, 1, 512, image) == 512);
        if (file_test && !emmc_ready) {
            if (lba == 2050 && corrupt == 4) out[58] ^= 1;
            if (lba == 2050 && corrupt == 5) out[104] ^= 1;
            if (lba == 2056 && corrupt == 6) out[8] ^= 1;
            if (corrupt == 7 && stage == 294 && !memcmp(out,"HX\0\5\200\0\1\0",8)) out[100] ^= 1;
            if (lba == 2050 && corrupt == 8) out[96] |= 4;
        }
        if (!emmc_ready && corrupt == 1 && reads == 1) out[100] ^= 1;
        if (!emmc_ready && corrupt == 2) out[44] ^= 1;
        if (!emmc_ready && corrupt == 3) out[0] ^= 1;
        reads++;
    } else {
        assert(lba >= 2048 && lba < 2056);
        reads++;
        memset(out, (int)(lba-2048), 512);
    }
    return 0;
}
"""

MAIN = r"""
static void check_ram(void) {
    /* Identity map for a test double returning 0x00, 0x01, ... per sector.
     * Only the first eight sectors have backing. A full-sector write must
     * work even at the last LBA without reading the underlying volume. */
    emmc_ready = true;
    emmc_diag = false;
    emmc_nsectors = A8_FILE_SECTORS;
    a8_runs[0] = (struct a8_run){0, 256, A8_FILE_BLOCKS};
    a8_nruns = 1;
    uint32_t value;
    uint64_t count;
    struct buffer b;
#define IO(cmd,var) jackpotlte_emmc_ioctl(0,cmd,(char *)&(var),0,NULL,0)
#define REQUEST(flags_,sector_,count_,expected_) do { \
    b.flags = (flags_); b.sector = (sector_); b.count = (count_); b.error = b.completed = 0; \
    jackpotlte_emmc_strategy(&b); \
    assert(b.error == (expected_) && b.resid == (b.error ? b.count : 0) && b.completed == 1); \
} while (0)
    a8_ram = calloc(1, sizeof(*a8_ram));
    assert(a8_ram);
    for (unsigned mode = 0; mode < 3; mode++) {
        a8_file_active = mode != 0;
        emmc_diag = mode == 1;
        emmc_fixture = mode == 2;
        assert(!IO(DKIOCISWRITABLE,value) && !value);
        assert(jackpotlte_emmc_open(0,FWRITE,0,NULL) == EROFS);
        REQUEST(0,0,512,EROFS);
    }
    emmc_fixture = false;
    assert(!IO(DKIOCISWRITABLE,value) && value == 1);
    assert(!jackpotlte_emmc_open(0,FWRITE,0,NULL));
    assert(!IO(DKIOCGETMAXBLOCKCOUNTWRITE,count) && count == 128);
    assert(!IO(DKIOCGETMAXBYTECOUNTWRITE,count) && count == 65536);
    assert(!IO(DKIOCGETMAXSEGMENTCOUNTWRITE,count) && count == 16);
    assert(!IO(DKIOCGETMAXSEGMENTBYTECOUNTWRITE,count) && count == 65536);
    REQUEST(B_READ,0,4096,0);
    for (unsigned i = 0; i < 4096; i++) assert(b.data[i] == i/512);
    memset(b.data, 42, 512);
    REQUEST(0,1,33,0);
    assert(stage == 306 && reads == 9 && a8_ram->used == 1);
    REQUEST(B_READ,0,1536,0);
    for (unsigned i = 0; i < 1536; i++)
        assert(b.data[i] == ((i >= 512 && i < 545) ? 42 : i/512));
    /* Failing to fetch a short tail must not change the first sector. */
    fail = 2050;
    memset(b.data, 21, 1024);
    REQUEST(0,1,513,ETIMEDOUT);
    assert(stage == 307 && a8_ram->used == 1 && !a8_ram_lookup(2));
    REQUEST(B_READ,1,512,0);
    assert(b.data[0] == 42 && b.data[33] == 1);
    fail = 0;
    memset(b.data, 8, sizeof(b.data));
    REQUEST(0,1,17,0);
    REQUEST(B_READ,1,512,0);
    assert(b.data[16] == 8 && b.data[17] == 42 && b.data[33] == 1);
    REQUEST(0,-1,512,EINVAL);
    REQUEST(0,A8_FILE_SECTORS-1,513,EINVAL);
    REQUEST(0,0,65537,EINVAL);
    assert(a8_ram->used == 1);
    unsigned before = reads;
    memset(b.data, 55, 512);
    REQUEST(0,A8_FILE_SECTORS-1,512,0);
    memset(b.data, 0, 512);
    REQUEST(B_READ,A8_FILE_SECTORS-1,512,0);
    assert(b.data[0] == 55 && b.data[511] == 55);
    value = 4096;
    assert(!IO(DKIOCSETBLOCKSIZE,value));
    assert(!IO(DKIOCGETMAXBLOCKCOUNTWRITE,count) && count == 16);
    /* Leave only one sector free. Verify no prefix is published on ENOSPC. */
    for (unsigned i=0; i<255; i++) {
        memset(b.data, (int)i, sizeof(b.data));
        REQUEST(0,1+i*16,65536,0);
    }
    emmc_secsize = 512;
    memset(b.data, 96, sizeof(b.data));
    REQUEST(0,8+255*128,125*512,0);
    assert(a8_ram->used == A8_RAM_SLOTS - 1);
    REQUEST(0,0,1536,ENOSPC);
    assert(stage == 307 && !a8_ram_lookup(0) && !a8_ram_lookup(2));
    assert(a8_ram_lookup(1)[0] == 8);
    REQUEST(0,0,512,0);
    assert(a8_ram->used == A8_RAM_SLOTS);
    REQUEST(0,2,512,ENOSPC);
    /* Check collision chains and cross-size reads after filling the table. */
    for (unsigned i=0; i<255; i++) {
        REQUEST(B_READ,8+i*128,65536,0);
        for (unsigned j=0; j<65536; j++) assert((uint8_t)b.data[j] == i);
    }
    memset(b.data, 19, 512);
    REQUEST(0,0,512,0);
    assert(a8_ram_lookup(0)[0] == 19 && a8_ram->used == A8_RAM_SLOTS && reads == before);
    free(a8_ram);
    a8_ram = NULL;
    REQUEST(0,0,512,EROFS);
    REQUEST(B_READ,0,1024,0);
    assert(b.data[0] == 0 && b.data[512] == 1 && reads == before + 2);
    printf("volatile 16 MiB full, overwrite, fallback, mixed I/O and rollback OK\n");
#undef REQUEST
#undef IO
}

static void check_boot(const char *path, const char *test) {
    image = fopen(path, "rb");
    assert(image);
    image_sectors = 65536;
    assert(emmc_find_partition("A8HFSX") == EINVAL);
    emmc_diag = false;
    const uint32_t start = 2048 + 32768;
    if (!strcmp(test,"alternate")) corrupt = 1;
    if (!strcmp(test,"geometry")) corrupt = 2;
    if (!strcmp(test,"signature")) corrupt = 3;
    if (!strcmp(test,"timeout")) fail = start + 16382;
    int error = emmc_find_partition("A8HFSX");
    if (strcmp(test,"valid")) {
        assert(error && !emmc_fixture && !emmc_first_lba && !emmc_nsectors);
        if (corrupt || fail) {
            assert(stage == 274 && reads == (fail ? 1 : 2));
            assert(error == (fail ? ETIMEDOUT : EINVAL));
        } else assert(!reads);
        fclose(image);
        return;
    }
    assert(!error && emmc_fixture && emmc_first_lba == start && emmc_nsectors == 16384);
    assert(stage == 274 && reads == 2);
    emmc_ready = true;
    assert(emmc_find_partition("A8HFSX") == EINVAL);
    uint32_t value = 4096;
    uint64_t count;
#define IO(cmd,var) jackpotlte_emmc_ioctl(0,cmd,(char *)&(var),0,NULL,0)
    assert(jackpotlte_emmc_ioctl(0,DKIOCSETBLOCKSIZE,(char *)&value,0,NULL,1) == ENODEV);
    assert(!IO(DKIOCISWRITABLE,value) && !value);
    assert(!IO(DKIOCGETMAXBYTECOUNTWRITE,count) && count == 0);
    assert(!IO(DKIOCGETMAXBYTECOUNTREAD,count) && count == 65536);
    assert(!IO(DKIOCGETMAXSEGMENTCOUNTREAD,count) && count == 16);
    value = 513;
    assert(IO(DKIOCSETBLOCKSIZE,value) == EINVAL);
    FILE *reference = fopen(path, "rb");
    assert(reference);
    struct buffer b;
    char expected[65536];
    for (unsigned block=512; block<=4096; block*=8) {
        value = block;
        assert(!IO(DKIOCSETBLOCKSIZE,value));
        assert(!IO(DKIOCGETBLOCKCOUNT,count) && count == 8388608/block);
        assert(!IO(DKIOCGETMAXBLOCKCOUNTREAD,count) && count == 65536/block);
        for (unsigned n=4096; n<=65536; n*=16) {
            assert(!fseeko(reference,16777216,SEEK_SET));
            for (unsigned off=0; off<8388608; off+=n) {
                assert(fread(expected,1,n,reference) == n);
                b = (struct buffer){.flags=B_READ, .count=n, .sector=off/block};
                jackpotlte_emmc_strategy(&b);
                assert(!b.error && !b.resid && b.completed == 1 && !memcmp(expected,b.data,n));
                if (reads == 10) assert(stage == 278 && !strcmp(detail,"first root read OK"));
            }
        }
        int64_t bad[] = {-1, 8388608/block, 8388608/block-1, INT64_MAX};
        for (unsigned i=0; i<4; i++) {
            b = (struct buffer){.flags=B_READ,.count=block+1,.sector=bad[i]};
            jackpotlte_emmc_strategy(&b);
            assert(b.error == EINVAL && b.resid == b.count && b.completed == 1 && stage == 279);
        }
    }
    b = (struct buffer){.count=4096};
    jackpotlte_emmc_strategy(&b);
    assert(b.error == EROFS && b.completed == 1 && b.resid == 4096);
    assert(reads == 2 + 4*16384);
    fail = start + 2;
    b = (struct buffer){.flags=B_READ,.count=4096};
    jackpotlte_emmc_strategy(&b);
    assert(b.error == ETIMEDOUT && b.completed == 1 && b.resid == 3072 && stage == 279);
    fclose(reference);
    fclose(image);
#undef IO
}

/* Directly test the leaf checks even on a host without a full 16 GiB fixture. */
static void check_extents(void) {
    a8_fs.blocks = A8_FILE_BLOCKS + 65536;
    /* Two contiguous logical runs, 32768 and 1 initialized blocks. */
    const uint8_t leaf[60] = {
        10,243, 2,0, 4,0, 0,0, 0,0,0,0,
        0,0,0,0, 0,128, 0,0, 16,0,0,0,
        0,128,0,0, 1,0, 0,0, 16,128,0,0
    };
    uint32_t next = 0;
    assert(!a8_extents(leaf, 0, true, &next) && next == 32769 && a8_nruns == 2);
    /* Bad magic, entry count, capacity, depth, zero length, unwritten,
     * 48-bit address, block zero, physical overrun, hole and overlap. */
    const uint8_t edits[][2] = {
        {0,0}, {2,5}, {4,3}, {6,3}, {17,0}, {16,1},
        {18,1}, {20,0}, {23,1}, {24,1}, {32,15}
    };
    for (unsigned i=0; i<sizeof(edits)/sizeof(edits[0]); i++) {
        uint8_t h[60];
        memcpy(h, leaf, sizeof(h));
        h[edits[i][0]] = edits[i][1];
        a8_nruns = a8_fs.nodes = next = 0;
        assert(a8_extents(h, h[6], true, &next) == EINVAL);
    }
    uint8_t h[60];
    memcpy(h, leaf, sizeof(h));
    next = A8_FILE_BLOCKS - 1;
    memcpy(h + 12, &next, 4);
    a8_nruns = a8_fs.nodes = 0;
    assert(a8_extents(h, 0, true, &next) == EINVAL);
    next = 0;
    a8_fs.nodes = 64;
    assert(a8_extents(leaf, 0, true, &next) == EINVAL);
    a8_fs.nodes = 0;
    a8_nruns = A8_MAX_RUNS;
    assert(a8_extents(leaf, 0, true, &next) == EINVAL);
    assert(!reads);
}

static void check_root(const char *path, const char *outer, const char *case_name) {
    file_test = outer != NULL;
    image = fopen(outer ? outer : path, "rb");
    FILE *reference = fopen(path, "rb");
    assert(image && reference && !fseeko(image, 0, SEEK_END));
    image_sectors = ftello(image) / 512;
    emmc_diag = false;
    assert(emmc_find_partition("BOOT") == EINVAL);
    if (file_test) {
        if (!strcmp(case_name, "dirty")) corrupt = 4;
        if (!strcmp(case_name, "uuid")) corrupt = 5;
        if (!strcmp(case_name, "descriptor")) corrupt = 6;
        if (!strcmp(case_name, "headers")) corrupt = 7;
        if (!strcmp(case_name, "recovery")) corrupt = 8;
        if (!strcmp(case_name, "timeout")) fail = 2050;
        int err = emmc_find_partition("A8FILE");
        if (strcmp(case_name, "valid")) {
            assert(err && !a8_file_active && !emmc_first_lba && !emmc_nsectors);
            if (corrupt == 7) assert(stage == 295);
            if (corrupt == 4 || corrupt == 5 || corrupt == 8 || fail) assert(stage == 292);
            if (corrupt == 6) assert(stage == 293);
            fclose(reference);
            fclose(image);
            return;
        }
        printf("file selection err=%d stage=%u %s runs=%u\n",err,stage,detail,a8_nruns);
        fflush(stdout);
        assert(!err && a8_file_active && !emmc_fixture && stage == 295);
        assert(emmc_first_lba == 2048 && emmc_nsectors == A8_FILE_SECTORS);
        uint8_t sector[512];
        assert(a8_file_read(A8_FILE_SECTORS, sector) == EINVAL);
        for (unsigned i=0; i<a8_nruns; i++) {
            const struct a8_run *r = &a8_runs[i];
            uint64_t off = (uint64_t)r->logical * 4096;
            assert(!fseeko(reference,off,SEEK_SET));
            uint8_t expected[512];
            assert(fread(expected,1,512,reference)==512);
            assert(!a8_file_read(off/512,sector) && !memcmp(expected,sector,512));
            off += (uint64_t)r->count * 4096 - 512;
            assert(!fseeko(reference,off,SEEK_SET));
            assert(fread(expected,1,512,reference)==512);
            assert(!a8_file_read(off/512,sector) && !memcmp(expected,sector,512));
        }
        reads = reports = 0;
    } else {
        assert(!emmc_find_partition("USERDATA"));
        assert(emmc_first_lba == 2048 && emmc_nsectors == image_sectors);
    }
    emmc_ready = true;
    unsigned long long page;
    unsigned pages = 0;
    while (scanf("%llu", &page) == 1) {
        char expected[4096];
        assert(page < emmc_nsectors / 8);
        assert(!fseeko(reference, page * 4096, SEEK_SET));
        assert(fread(expected, 1, 4096, reference) == 4096);
        for (emmc_secsize=512; emmc_secsize<=4096; emmc_secsize*=8) {
            struct buffer b = {.flags=B_READ, .count=4096, .sector=page*(4096/emmc_secsize)};
            jackpotlte_emmc_strategy(&b);
            assert(!b.error && !b.resid && b.completed == 1);
            assert(!memcmp(b.data,expected,4096));
        }
        pages++;
    }
    assert(pages && reads == pages * 16 && reports == (file_test ? 2u : 0u));
    emmc_secsize = 4096;
    struct buffer b = {.flags=B_READ, .count=1, .sector=emmc_nsectors/8};
    jackpotlte_emmc_strategy(&b);
    assert(b.error == EINVAL && b.resid == 1 && b.completed == 1);
    b = (struct buffer){.count=4096};
    jackpotlte_emmc_strategy(&b);
    assert(b.error == EROFS && b.resid == 4096 && b.completed == 1);
    assert(reads == pages * 16 && reports == (file_test ? 4u : 0u));
    printf("%u pages verified twice, %u sector reads\n",pages,reads);
    fclose(reference);
    fclose(image);
}
int main(int argc, char **argv) {
    assert(argc == 4 || argc == 6);
    jackpotlte_emmc_report_probe();
    assert(!reports);
    FILE *in = fopen(argv[1], "rb");
    assert(in && fread(disk,1,sizeof(disk),in) == sizeof(disk));
    fclose(in);
    if (!strcmp(argv[2],"ram")) {
        check_ram();
        return 0;
    }
    if (!strcmp(argv[2],"extents")) {
        check_extents();
        return 0;
    }
    if (!strncmp(argv[2],"slice-",6)) {
        check_boot(argv[3], argv[2]+6);
        return 0;
    }
    if (!strcmp(argv[2],"root")) {
        check_root(argv[3], argc == 6 ? argv[4] : NULL, argc == 6 ? argv[5] : "raw");
        return 0;
    }
    assert(emmc_find_partition("USERDATA") == EINVAL);
    assert(emmc_find_partition("SYSTEM") == EINVAL);
    emmc_diag = false;
    assert(emmc_find_partition("BOOT") == EINVAL);
    emmc_diag = true;
    fail = strcmp(argv[2],"timeout") == 0 ? 33 : 0;
    int error = emmc_find_partition("BOOT");
    if (strcmp(argv[2],"valid")) {
        assert(error && !emmc_first_lba && !emmc_nsectors);
        assert(emmc_probe_detail && !strcmp(emmc_probe_detail, argv[3]));
        emmc_probe_stage = 266;
        jackpotlte_emmc_report_probe();
        assert(stage == 266 && !strcmp(detail, argv[3]));
        return 0;
    }
    assert(!error && emmc_first_lba == 2048 && emmc_nsectors == 8);
    emmc_ready = true;
    emmc_probe_detail = "BOOT 4K read-only node ready";
    emmc_probe_stage = 265;
    assert(emmc_find_partition("BOOT") == EINVAL);
    struct buffer b = {.flags=B_READ, .count=4096};
    jackpotlte_emmc_strategy(&b);
    assert(!b.error && !b.resid && b.completed == 1 && reads == 8);
    for (int i=0;i<4096;i++) assert(b.data[i] == i/512);
    int64_t bad[] = {-1,8,INT64_MAX,(int64_t)1<<55};
    for (int i=0;i<4;i++) {
        b = (struct buffer){.flags=B_READ,.count=512,.sector=bad[i]};
        jackpotlte_emmc_strategy(&b);
        assert(b.error==EINVAL && b.completed==1 && b.resid==512 && reads==8);
    }
    b = (struct buffer){.flags=B_READ,.count=513,.sector=7};
    jackpotlte_emmc_strategy(&b);
    assert(b.error==EINVAL && reads==8 && b.resid==513);
    b = (struct buffer){.count=512};
    jackpotlte_emmc_strategy(&b);
    assert(b.error==EROFS && b.resid==512 && b.completed==1 && reads==8);
    fail=2050;
    b = (struct buffer){.flags=B_READ,.count=4096};
    jackpotlte_emmc_strategy(&b);
    assert(b.error==ETIMEDOUT && b.completed==1 && b.resid==3072 && reads==10);
    jackpotlte_emmc_report_probe();
    assert(stage == 265 && !strcmp(detail, argv[3]));
    return 0;
}
"""


def driver_source():
    """Build a host translation unit using the same storage code as XNU."""
    src = Path(__file__).with_name("jackpotlte_emmc.c").read_text(encoding="utf-8")
    for header in ("jackpotlte_ext4.h", "jackpotlte_hfsx.h"):
        src = src.replace(f'#include "{header}"', Path(__file__).with_name(header).read_text(encoding="utf-8"))
    report = src[src.index("static const char *emmc_probe_detail;"):src.index("static LCK_GRP_DECLARE")]
    gpt = src[src.index("static uint32_t\nemmc_le32"):src.index("static int\nemmc_scan_gpt")]
    open_device = src[src.index("static int\njackpotlte_emmc_open"):src.index("static int\njackpotlte_emmc_close")]
    strategy = src[src.index("static void\njackpotlte_emmc_strategy"):
                   src.index("static int\njackpotlte_emmc_ioctl")]
    ioctl = src[src.index("static int\njackpotlte_emmc_ioctl"):
                src.index("static int\njackpotlte_emmc_bioctl")]
    commands = sorted(set(re.findall(r"case (DKIOC[A-Z]+):", ioctl)))
    ioctl = "enum {" + ",".join(commands) + "};\n" + ioctl
    return STUBS + report + gpt + open_device + strategy + ioctl


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boot", type=Path, help="packed Android BOOT regular file")
    parser.add_argument("--root", type=Path, help="16 GiB HFSX regular file on a POSIX host")
    parser.add_argument("--outer", type=Path, help="host ext4 image containing /a8ios16.img")
    parser.add_argument("--launch-source", type=Path,
                        help="compare launch files with the OS staging tar and include library pages")
    args = parser.parse_args()
    if args.launch_source and (not args.root or not args.launch_source.is_file()):
        parser.error("--launch-source needs a regular staging tar and --root")
    if args.outer and (not args.root or not args.outer.is_file() or args.outer.stat().st_size % 512):
        parser.error("--outer needs a regular sector-aligned image and --root")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        harness = base / "check.c"
        exe = base / "check.exe"
        harness.write_text(driver_source() + MAIN, encoding="utf-8")
        cc = shlex.split(os.environ.get("CC", "cc"))
        subprocess.run([*cc, "-std=c11", "-UNDEBUG", str(harness), "-o", str(exe)], check=True)
        for case, detail in {
            "valid": "BOOT 4K read-only node ready", "duplicate": "GPT duplicate BOOT",
            "deleted": "GPT BOOT missing", "outside": "GPT BOOT range invalid",
            "size": "GPT BOOT size mismatch", "prefix": "GPT BOOT missing",
            "overlap": "GPT layout unsupported", "header-crc": "GPT header CRC mismatch",
            "entries-crc": "GPT entries CRC mismatch", "timeout": "eMMC CMD17 timeout",
        }.items():
            image = base / "fixture.bin"
            image.write_bytes(fixture(case))
            subprocess.run([str(exe), str(image), case, detail], check=True, stdout=subprocess.PIPE)
            print(f"{case} OK")
        subprocess.run([str(exe), str(image), "extents", "-"], check=True)
        print("extent limits and malformed leaves OK")
        subprocess.run([str(exe), str(image), "ram", "-"], check=True)
        if args.boot:
            if not args.boot.is_file() or not (24 << 20) <= args.boot.stat().st_size <= (32 << 20):
                parser.error("expected a regular Android BOOT image")
            for case in ("valid", "wrong-slot", "duplicate", "size", "deleted", "outside",
                         "header-crc", "entries-crc", "alternate", "geometry", "signature", "timeout"):
                image.write_bytes(fixture(case))
                subprocess.run([str(exe), str(image), "slice-" + case, str(args.boot)],
                               check=True, stdout=subprocess.PIPE)
                print(f"BOOT slice {case} OK")
        if args.root:
            from inspect_jackpotlte_hfsx import inspect
            if not args.root.is_file() or args.root.stat().st_size != 16 << 30:
                parser.error("expected a regular 16 GiB HFSX file")
            pages = set()
            inspect(args.root, sectors=pages, ios_cache=bool(args.outer),
                    libraries=bool(args.launch_source), launch_source=args.launch_source)
            # Include both VHBs, the bitmap, all inline catalog pages and
            # every inspected byte of launchd, dyld and SpringBoard.
            cases = ["root"]
            if args.outer:
                cases = ["wrong-slot", "dirty", "recovery", "headers", "timeout"]
                with args.outer.open("rb") as stream:
                    stream.seek(1024 + 100)
                    if int.from_bytes(stream.read(4), "little") & 0x400:
                        cases.extend(("uuid", "descriptor"))
                cases.append("valid")
            for case in cases:
                image.write_bytes(fixture(case, (args.outer or args.root).stat().st_size // 512))
                extra = [str(args.outer), case] if args.outer else []
                subprocess.run([str(exe), str(image), "root", str(args.root), *extra], check=True,
                               input="".join(f"{p}\n" for p in sorted(pages)), text=True)
                print(f"root {case} OK", flush=True)


if __name__ == "__main__":
    main()
