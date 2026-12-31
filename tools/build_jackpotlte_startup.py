"""Build a private 20H392 read-only startup image. Never commit its bytes."""
import argparse
import hashlib
from pathlib import Path
import struct

from check_jackpotlte_cache_reads import BASE, Catalog, cache_members
from inspect_jackpotlte_hfsx import require

PAGE = 16384


def build(compact, reader):
    require(hashlib.sha256(compact).hexdigest() ==
            "2d6ce2c42002dac1ad65abcffa3c70e4c6333b2d17074b5408ce4c3e4c2e02e5",
            "wrong 20H392 compact startup input")
    main, members, forks = cache_members(reader)
    table, n = struct.unpack_from("<II", main, 392)
    suffixes = [b""] + [struct.unpack_from("<32s", main, table + 56*i + 24)[0].split(b"\0")[0]
                        for i in range(n)]
    records, hashes = bytearray(), bytearray()
    for suffix, (_, head, size), fork in zip(suffixes, members, forks, strict=True):
        name = BASE.split("/")[-1].encode() + suffix
        allocated, start, blocks = struct.unpack_from(">III", fork, 12)
        require(len(name) < 80 and start and allocated == blocks and 0 < size <= blocks * 4096
                and size % PAGE == 0 and start + blocks <= 1 << 22 and not any(fork[24:]),
                "bad cache extent")
        records.extend(struct.pack("<80s80sII", name, fork, len(hashes) // 32, size))
        reader.image.seek(start * 4096)
        for i in range(0, size, PAGE):
            data = reader.image.read(PAGE)
            require(len(data) == PAGE and (i or data.startswith(head)), "bad cache read")
            hashes.extend(hashlib.sha256(data).digest())
    require(len(records) == 43 * 168 and len(hashes) == 167130 * 32, "unexpected image size")
    result = compact + bytes(-len(compact) % PAGE) + records + bytes(-len(records) % PAGE)
    return result + hashes + bytes(-len(hashes) % PAGE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("kernel", "root", "compact", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    with args.root.open("rb") as image:
        disk = build(args.compact.read_bytes(), Catalog(args.kernel.read_bytes(), image))
    from jackpotlte_pair import STARTUP_SHA, STARTUP_SIZE
    require(len(disk) == STARTUP_SIZE and hashlib.sha256(disk).hexdigest() == STARTUP_SHA,
            "startup disk contents differ from the pinned fixture")
    print(len(disk), STARTUP_SHA)
    with args.output.open("xb") as out:
        out.write(disk)
