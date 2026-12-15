#!/usr/bin/env python3
"""Run the A8 GPT parser and block strategy with no device.

Uses the functions from jackpotlte_emmc.c, replacing XNU buffers, MMIO and
block completion with a minimal host harness. CC may be set to "zig cc".
Optional --root reads a local HFSX image via a synthetic GPT partition.
"""
import argparse
import os
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile
import zlib


def fixture(case, root_sectors=0):
    entries = bytearray(128 * 128)
    for index in ([11, 12] if case == "duplicate" else [11]):
        at = index * 128
        entries[at] = int(case != "deleted")
        start = 32 if case == "outside" else 2048
        end = start + (root_sectors - 1 if root_sectors else 65534 if case == "size" else 65535)
        struct.pack_into("<QQ", entries, at + 32, start, end)
        name = "USERDATA" if root_sectors else "BOOTX" if case == "prefix" else "BOOT"
        entries[at + 56:at + 56 + len(name) * 2] = name.encode("utf-16-le")
    hdr = bytearray(512)
    struct.pack_into("<8s4I4Q16xQIII", hdr, 0, b"EFI PART", 0x10000, 92, 0, 0,
                     1, 131071 + root_sectors, 33 if case == "overlap" else 34, 131038 + root_sectors,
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
#include <string.h>
#ifdef _WIN32
#define fseeko _fseeki64
#define ftello _ftelli64
#endif
#define DEV_BSIZE 512
#define B_READ 1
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
    char data[4096];
};
typedef struct buffer *buf_t;
static bool emmc_diag=true, emmc_ready, emmc_fixture, emmc_first_read;
static uint8_t disk[33][512], emmc_bounce[512];
static uint32_t emmc_secsize=512, reads, fail;
static char emmc_partition_name[16];
/* Match Darwin's uint64_t for the driver's %llu output. */
static unsigned long long emmc_first_lba, emmc_nsectors;
static FILE *image;
static uint64_t image_sectors;
static int emmc_probe_error(int, const char *);
static int emmc_read_sector(uint32_t lba, uint8_t *out) {
    if (lba == fail) return emmc_probe_error(ETIMEDOUT, "eMMC CMD17 timeout");
    if (!emmc_ready) {
        assert(lba >= 1 && lba <= 33);
        memcpy(out,disk[lba-1],512);
    } else if (image) {
        assert(lba >= 2048 && lba - 2048 < image_sectors);
        assert(!fseeko(image, (int64_t)(lba - 2048) * 512, SEEK_SET));
        assert(fread(out, 1, 512, image) == 512);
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
static void check_root(const char *path) {
    image = fopen(path, "rb");
    FILE *reference = fopen(path, "rb");
    assert(image && reference && !fseeko(image, 0, SEEK_END));
    image_sectors = ftello(image) / 512;
    emmc_diag = false;
    assert(emmc_find_partition("BOOT") == EINVAL);
    assert(!emmc_find_partition("USERDATA"));
    assert(emmc_first_lba == 2048 && emmc_nsectors == image_sectors);
    emmc_ready = true;
    unsigned long long page;
    unsigned pages = 0;
    while (scanf("%llu", &page) == 1) {
        char expected[4096];
        assert(page < image_sectors / 8);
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
    assert(pages && reads == pages * 16 && !reports);
    emmc_secsize = 4096;
    struct buffer b = {.flags=B_READ, .count=1, .sector=image_sectors/8};
    jackpotlte_emmc_strategy(&b);
    assert(b.error == EINVAL && b.resid == 1 && b.completed == 1);
    b = (struct buffer){.count=4096};
    jackpotlte_emmc_strategy(&b);
    assert(b.error == EROFS && b.resid == 4096 && b.completed == 1);
    assert(reads == pages * 16 && !reports);
    printf("%u pages verified twice, %u sector reads\n",pages,reads);
    fclose(reference);
    fclose(image);
}
int main(int argc, char **argv) {
    assert(argc == 4);
    jackpotlte_emmc_report_probe();
    assert(!reports);
    FILE *in = fopen(argv[1], "rb");
    assert(in && fread(disk,1,sizeof(disk),in) == sizeof(disk));
    fclose(in);
    if (!strcmp(argv[2],"root")) {
        check_root(argv[3]);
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="16 GiB HFSX regular file on a POSIX host")
    args = parser.parse_args()
    src = Path(__file__).with_name("jackpotlte_emmc.c").read_text(encoding="utf-8")
    report = src[src.index("static const char *emmc_probe_detail;"):src.index("static LCK_GRP_DECLARE")]
    gpt = src[src.index("static uint32_t\nemmc_le32"):src.index("static int\nemmc_scan_gpt")]
    strategy = src[src.index("static void\njackpotlte_emmc_strategy"):
                   src.index("static int\njackpotlte_emmc_ioctl")]
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        harness = base / "check.c"
        exe = base / "check.exe"
        harness.write_text(STUBS + report + gpt + strategy + MAIN, encoding="utf-8")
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
        if args.root:
            from inspect_jackpotlte_hfsx import inspect
            if not args.root.is_file() or args.root.stat().st_size != 16 << 30:
                parser.error("expected a regular 16 GiB HFSX file")
            pages = set()
            inspect(args.root, sectors=pages)
            # Include both VHBs, the bitmap, all inline catalog pages and
            # every inspected byte of launchd, dyld and SpringBoard.
            image.write_bytes(fixture("root", args.root.stat().st_size // 512))
            subprocess.run([str(exe), str(image), "root", str(args.root)], check=True,
                           input="".join(f"{p}\n" for p in sorted(pages)), text=True)


if __name__ == "__main__":
    main()
