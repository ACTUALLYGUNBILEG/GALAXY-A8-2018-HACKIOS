"""Run the A8 HFSX catalog probe against a regular PC file with simulated sectors."""
import argparse
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

from check_jackpotlte_emmc import driver_source


TEST = r"""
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
    fclose(image);
    return result;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    assert(!trial(argv[1]) && stage == 319 && reports == 5);
    printf("four files OK, %u sector reads\n", reads);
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
