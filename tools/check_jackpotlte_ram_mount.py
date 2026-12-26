#!/usr/bin/env python3
"""Mount a local 20H392 test volume through the A8 RAM strategy under Linux.

Requires cc, nbdkit with development headers, and guestfish. Only a private
Unix socket is used. The backing ext4 regular file is opened read-only.
A synthetic GPT and file I/O stand in for the eMMC controller. Linux HFS+
performs real filesystem operations inside libguestfs. No Apple code runs.
"""
import argparse
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

from check_jackpotlte_emmc import driver_source, fixture
from inspect_jackpotlte_hfsx import IOS16_FILES, require


PLUGIN = r"""
#undef dev_t
#undef u_long
#undef caddr_t
#undef __unused
#define THREAD_MODEL NBDKIT_THREAD_MODEL_SERIALIZE_ALL_REQUESTS
#include <nbdkit-plugin.h>

static int prepare(void) {
    FILE *in = fopen(getenv("A8_TEST_GPT"), "rb");
    if (!in || fread(disk, 1, sizeof(disk), in) != sizeof(disk)) return -1;
    fclose(in);
    image = fopen(getenv("A8_TEST_OUTER"), "rb");
    if (!image || fseeko(image, 0, SEEK_END)) return -1;
    image_sectors = ftello(image) / 512;
    file_test = true;
    emmc_diag = false;
    if (emmc_find_partition("A8FILE") || !a8_file_active) {
        nbdkit_error("selection failed at %u: %s", stage, detail ? detail : "GPT");
        return -1;
    }
    a8_ram = calloc(1, sizeof(*a8_ram));
    if (!a8_ram) return -1;
    emmc_ready = true;
    return jackpotlte_emmc_open(0, FWRITE, 0, NULL) ? -1 : 0;
}

static void cleanup(void) {
    if (a8_ram) fprintf(stderr, "A8 volatile sectors used: %u\n", a8_ram->used);
    free(a8_ram);
    if (image) fclose(image);
}

static void *connect_disk(int readonly) { return NBDKIT_HANDLE_NOT_NEEDED; }
static int64_t capacity(void *handle) { return (int64_t)emmc_nsectors * DEV_BSIZE; }
static int limits(void *handle, uint32_t *min, uint32_t *pref, uint32_t *max) {
    uint64_t bytes = 0;
    if (jackpotlte_emmc_ioctl(0,DKIOCGETMAXBYTECOUNTWRITE,(char *)&bytes,0,NULL,0)) return -1;
    *min = DEV_BSIZE;
    *pref = 4096;
    *max = (uint32_t)bytes;
    return 0;
}

static int transfer(void *buf, uint32_t count, uint64_t offset, int op) {
    if (offset % DEV_BSIZE || count > A8_RAM_MAX_IO) {
        nbdkit_set_error(EINVAL);
        return -1;
    }
    struct buffer b = {.flags=op, .count=count, .sector=offset / DEV_BSIZE};
    if (!op) memcpy(b.data,buf,count);
    jackpotlte_emmc_strategy(&b);
    if (b.error || b.resid || b.completed != 1) {
        nbdkit_set_error(b.error ? b.error : EIO);
        return -1;
    }
    if (op) memcpy(buf,b.data,count);
    return 0;
}
static int read_disk(void *h, void *buf, uint32_t n, uint64_t off) {
    return transfer(buf,n,off,B_READ);
}
static int write_disk(void *h, const void *buf, uint32_t n, uint64_t off) {
    return transfer((void *)buf,n,off,0);
}
static int sync_disk(void *h) {
    return jackpotlte_emmc_ioctl(0,DKIOCSYNCHRONIZECACHE,NULL,0,NULL,0);
}
static struct nbdkit_plugin plugin = {
    .name="a8ram", .get_ready=prepare, .open=connect_disk, .get_size=capacity,
    .block_size=limits, .pread=read_disk, .pwrite=write_disk, .flush=sync_disk,
    .cleanup=cleanup,
};
NBDKIT_REGISTER_PLUGIN(plugin)
"""

MARKER = "/private/var/tmp/a8-ram-overlay-check"
CHECK = """
run
blockdev-getsize64 /dev/sda
mount-vfs ro hfsplus /dev/sda /
checksum sha256 /sbin/launchd
checksum sha256 /usr/lib/dyld
exists {marker}
"""
WRITE = """
remount / rw:true
mkdir-p /private/var/tmp
write {marker} overlay-data
sync
umount-all
mount-vfs ro hfsplus /dev/sda /
cat {marker}
checksum sha256 /sbin/launchd
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outer", type=Path, help="clean ext4 regular file with /a8ios16.img")
    args = parser.parse_args()
    outer = args.outer.resolve()
    require(outer.is_file() and outer.stat().st_size % 4096 == 0, "need ext4 regular file")
    with tempfile.TemporaryDirectory(prefix="a8ram-", dir="/tmp") as name:
        tmp = Path(name)
        gpt, source, plugin = tmp/"gpt", tmp/"a8ram.c", tmp/"a8ram.so"
        gpt.write_bytes(fixture("valid", outer.stat().st_size // 512))
        source.write_text(driver_source() + PLUGIN)
        cc = shlex.split(os.environ.get("CC", "cc"))
        subprocess.run([*cc, "-std=c11", "-fPIC", "-shared", "-O2", "-UNDEBUG",
                        str(source), "-o", str(plugin)], check=True)
        env = dict(os.environ, A8_TEST_GPT=str(gpt), A8_TEST_OUTER=str(outer),
                   LIBGUESTFS_BACKEND="direct")
        for attempt in range(2):
            # A fresh process for each boot prevents cached data surviving a reset.
            sock = tmp / f"disk{attempt}"
            script = f'add-drive "" format:raw protocol:nbd server:unix:{sock}\n'
            script += (CHECK + (WRITE if not attempt else "")).format(marker=MARKER)
            script += "umount-all\nshutdown\n"
            (tmp/"commands").write_text(script)
            proc = subprocess.run(["nbdkit", "-U", str(sock), "--run",
                                   f"guestfish -f {tmp}/commands", str(plugin)],
                                  env=env, capture_output=True, text=True, timeout=240)
            print(proc.stderr, end="")
            print(proc.stdout, end="")
            proc.check_returncode()
            launch = IOS16_FILES["/sbin/a8launchd"][1]
            expected = [str(16 << 30), launch, IOS16_FILES["/usr/lib/dyld"][1], "false"]
            if not attempt:
                expected += ["overlay-data", launch]
            results = [s for s in proc.stdout.splitlines() if not s.startswith("A8 eMMC: GPT ")]
            require(results == expected, "unexpected filesystem result")
            lines = [s for s in proc.stderr.splitlines() if s.startswith("A8 volatile sectors used:")]
            require(len(lines) == 1 and (int(lines[0].split()[-1]) > 0) == (attempt == 0),
                    "unexpected number of dirty sectors")
    print("Linux HFS+ remount, write, readback after remount and reset OK")


if __name__ == "__main__":
    main()
