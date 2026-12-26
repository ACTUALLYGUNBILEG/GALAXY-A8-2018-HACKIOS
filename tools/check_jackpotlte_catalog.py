"""Run the A8 HFSX catalog probe against a regular PC file with simulated sectors."""
import argparse
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

from check_jackpotlte_emmc import driver_source


TEST = r"""
static void cache_links(void) {
    const char *dirs[] = {"System", "Library", "Caches", "com.apple.dyld"};
    uint32_t parent = 2, ids[43];
    const uint8_t *rec;
    for (size_t i=0; i<4; i++) {
        assert(!a8_hx_lookup(a8_hx.root, parent, dirs[i], strlen(dirs[i]), 1, &rec));
        parent = a8_be32(rec + 8);
    }
    const char *stem = "dyld_shared_cache_arm64";
    for (unsigned i=0; i<43; i++) {
        char name[64];
        const char *tail = i==27 || i==41 ? ".dylddata" :
                           i==28 || i==42 ? ".dyldlinkedit" : "";
        int n = i ? snprintf(name, sizeof(name), "%s.%02u%s", stem, i, tail)
                  : snprintf(name, sizeof(name), "%s", stem);
        assert(n > 0 && (size_t)n < sizeof(name));
        assert(a8_hx_cache_index(name, n) == 10+i);
        assert(!a8_hx_cache_index(name, n-1) && !a8_hx_cache_index(name, n+1));
        assert(!a8_hx_lookup(a8_hx.root, parent, name, n, 2, &rec));
        uint8_t alias[248];
        memcpy(alias, rec, sizeof(alias));
        const uint8_t *bad = alias;
        unsigned before = reads;
        alias[48] ^= 1;
        assert(a8_hx_resolve_link(a8_hx.root, &bad) == EINVAL && bad == alias);
        alias[48] ^= 1;
        memset(alias + 44, 0, 4);
        assert(a8_hx_resolve_link(a8_hx.root, &bad) == EINVAL && reads == before);
        /* Resolve directly from the reusable catalog node, like the vnode. */
        assert(!a8_hx_resolve_link(a8_hx.root, &rec));
        ids[i] = a8_be32(rec + 8);
        assert(ids[i] && a8_be32(rec + 44)==2 && a8_be32(rec + 92)>=4096);
        for (unsigned j=0; j<i; j++) assert(ids[j] != ids[i]);
        memset(alias + 44, 255, 4);
        assert(a8_hx_resolve_link(a8_hx.root, &bad) == ENOENT && bad == alias);
    }
    puts("43 distinct cache inodes, exact names and malformed aliases OK");
}

static void ranges(void) {
    const uint8_t *dir, *file;
    assert(!a8_hx_lookup(a8_hx.root, 2, "sbin", 4, 1, &dir));
    uint32_t parent = a8_be32(dir + 8);
    assert(a8_hx_lookup(a8_hx.root, parent, "Launchd", 7, 2, &file) == ENOENT);
    assert(a8_hx_lookup(a8_hx.root, parent, "launch", 6, 2, &file) == ENOENT);
    assert(!a8_hx_lookup(a8_hx.root, parent, "launchd", 7, 2, &file));
    uint8_t fork[80], buf[8194], expected[8192];
    memcpy(fork, file + 88, sizeof(fork));
    const uint32_t start = 159446u * 4096, size = 541600;
    /* Independent linear reference for this fixture, with guards at both ends. */
    const int64_t positions[] = {0, 1, 509, 511, 512, 513, 4091, 4095, 4096,
                                 8191, size-4097, size-19, size-1, size, size+1, INT64_MAX};
    const size_t lengths[] = {0, 1, 17, 64, 67, 512, 513, 4096, sizeof(expected)};
    size_t done, cases = 0;
    for (size_t i=0; i<sizeof(positions)/sizeof(positions[0]); i++) {
        int64_t off = positions[i];
        for (size_t j=0; j<sizeof(lengths)/sizeof(lengths[0]); j++) {
            size_t n = off >= size ? 0 : MIN(lengths[j], (size_t)(size-off));
            memset(buf, 0xa5, sizeof(buf));
            unsigned before = reads;
            assert(!a8_hx_read(fork, off, buf+1, lengths[j], &done) && done == n);
            assert(buf[0]==0xa5 && buf[n+1]==0xa5);
            if (n) {
                assert(!fseeko(image, start + off, SEEK_SET));
                assert(fread(expected, 1, n, image)==n && !memcmp(expected, buf+1, n));
            } else {
                assert(reads == before);
            }
            cases++;
        }
    }
    assert(!a8_hx_read(fork, size-1, buf, SIZE_MAX, &done) && done == 1);
    assert(a8_hx_read(fork, -1, buf, 1, &done)==EINVAL && !done);
    fail = 2048 + start / 512 + 1;
    assert(a8_hx_read(fork, 509, buf, 17, &done)==ETIMEDOUT && done==3);
    fail = 0;
    fork[0] = 1;
    assert(a8_hx_read(fork, 1, buf, 1, &done)==EINVAL && !done);
    fork[0] = 0;
    memset(fork+16, 0, 4);
    assert(a8_hx_read(fork, 1, buf, 1, &done)==EINVAL && !done);
    printf("%zu range checks, case, prefix, offset, timeout and malformed fork OK\n", cases);
}

static int trial(const char *path) {
    /* Identity ext4 mapping of a regular file. Do not mount anything. */
    image = fopen(path, "rb");
    assert(image && !fseeko(image, 0, SEEK_END));
    image_sectors = ftello(image) / 512;
    assert(image_sectors == A8_FILE_SECTORS);
    a8_fs.start = 2040;
    a8_runs[0] = (struct a8_run){0, 1, A8_FILE_BLOCKS};
    a8_nruns = 1;
    file_test = true;
    assert(!a8_file_read(2, a8_fs.buf));
    int result = a8_hx_probe();
    assert(!emmc_ready && !a8_file_active && !emmc_nsectors);
    if (!result && !flip && !fail) {
        printf("four files OK, %u sector reads\n", reads);
        ranges();
        cache_links();
    }
    fclose(image);
    return result;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    assert(!trial(argv[1]) && stage == 319 && reports == 5);
    /* Each offset affects only one host read. The disk remains unchanged. */
    const uint32_t sectors[] = {183682*8, 159446*8, 127542*8, 212871*8, 3049878*8};
    for (unsigned i=0; i<5; i++) {
        stage = reports = reads = 0;
        fail = 2048 + sectors[i];
        assert(trial(argv[1]) == ETIMEDOUT && stage == (i ? 315+i : 0));
        fail = 0;
        flip = 2048 + sectors[i];
        stage = reports = reads = 0;
        assert(trial(argv[1]) && stage == (i ? 315+i : 0));
        flip = 0;
    }
    /* Damage the index record count, first key and record boundaries. */
    flip = 2048 + (183682 + 2*270) * 8;
    unsigned edits[] = {8, 9, 10, 14, 20};
    for (unsigned i=0; i<sizeof(edits)/sizeof(edits[0]); i++) {
        pos = edits[i];
        assert(trial(argv[1]) == EINVAL && stage == 316);
    }
    flip += 15;
    pos = 511;
    assert(trial(argv[1]) == EINVAL && stage == 316);
    printf("timeouts, file corruption and invalid catalog nodes rejected\n");
    return 0;
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    if not args.image.is_file() or args.image.stat().st_size != 16 << 30:
        parser.error("expected a regular 16 GiB 20H392 HFSX file")
    source = driver_source().replace("static int corrupt;", "static int corrupt; static unsigned flip, pos=8;")
    vnode = Path(__file__).with_name("jackpotlte_vnode.h").read_text(encoding="utf-8")
    source += vnode[vnode.index("static unsigned\na8_hx_cache_index"):vnode.index("/* All callers pass")]
    source = source.replace("if (file_test && !emmc_ready)", "if (lba == flip) out[pos] ^= 255;\n"
                            "        if (file_test && !emmc_ready)")
    with tempfile.TemporaryDirectory() as tmp:
        c = Path(tmp) / "check.c"
        exe = Path(tmp) / "check.exe"
        c.write_text(source + TEST)
        subprocess.run([*shlex.split(os.environ.get("CC", "cc")), "-std=c11", "-UNDEBUG",
                        str(c), "-o", str(exe)], check=True)
        subprocess.run([str(exe), str(args.image)], check=True)


if __name__ == "__main__":
    main()
