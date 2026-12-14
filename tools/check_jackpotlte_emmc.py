#!/usr/bin/env python3
"""Run the A8 GPT parser and block strategy on synthetic sectors, with no device.

Uses the functions from jackpotlte_emmc.c, replacing XNU buffers, MMIO and
block completion with a minimal host harness. CC may be set to "zig cc".
"""
import os
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile
import zlib


def fixture(case):
    entries = bytearray(128 * 128)
    for index in ([11, 12] if case == "duplicate" else [11]):
        at = index * 128
        entries[at] = int(case != "deleted")
        start = 32 if case == "outside" else 2048
        end = start + (65534 if case == "size" else 65535)
        struct.pack_into("<QQ", entries, at + 32, start, end)
        name = "BOOTX" if case == "prefix" else "BOOT"
        entries[at + 56:at + 56 + len(name) * 2] = name.encode("utf-16-le")
    hdr = bytearray(512)
    struct.pack_into("<8s4I4Q16xQIII", hdr, 0, b"EFI PART", 0x10000, 92, 0, 0,
                     1, 131071, 33 if case == "overlap" else 34, 131038,
                     2, 128, 128, zlib.crc32(entries))
    struct.pack_into("<I", hdr, 16, zlib.crc32(hdr[:92]))
    if case == "header-crc":
        hdr[56] ^= 1
    if case == "entries-crc":
        entries[-1] ^= 1
    return hdr + entries


STUBS = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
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
static bool emmc_diag=true, emmc_ready;
static uint8_t disk[33][512], emmc_bounce[512];
static uint32_t emmc_secsize=512, reads, fail;
static char emmc_partition_name[16];
static uint64_t emmc_first_lba, emmc_nsectors;
static int emmc_probe_error(int, const char *);
static int emmc_read_sector(uint32_t lba, uint8_t *out) {
    if (lba == fail) return emmc_probe_error(ETIMEDOUT, "eMMC CMD17 timeout");
    if (!emmc_ready) {
        assert(lba >= 1 && lba <= 33);
        memcpy(out,disk[lba-1],512);
    } else {
        assert(lba >= 2048 && lba < 2056);
        reads++;
        memset(out, (int)(lba-2048), 512);
    }
    return 0;
}
"""

MAIN = r"""
int main(int argc, char **argv) {
    assert(argc == 4);
    jackpotlte_emmc_report_probe();
    assert(!reports);
    FILE *in = fopen(argv[1], "rb");
    assert(in && fread(disk,1,sizeof(disk),in) == sizeof(disk));
    fclose(in);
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


if __name__ == "__main__":
    main()
