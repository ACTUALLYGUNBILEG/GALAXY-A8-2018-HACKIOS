#!/usr/bin/env python3
"""Locate stages 503-510 in the exact 20H392 pair, using the observed load addresses.

All eight arguments are hexadecimal in screen order. No phone access or live
memory reads. File offsets and instructions refer to the original local files.
"""
import argparse
from dataclasses import dataclass
from pathlib import Path
import struct

from inspect_jackpotlte_hfsx import require
from jackpotlte_pair import DYLD_OFFSET, FILES, PAGE, make_pair


@dataclass(frozen=True)
class Segment:
    image: str
    name: str
    start: int
    size: int
    offset: int
    length: int
    prot: int

    def contains(self, address):
        return self.start <= address < self.start + self.size


def image_layout(data, image):
    pos, segments, entry = 32, [], None
    count, length = struct.unpack_from("<II", data, 16)
    for _ in range(count):
        cmd, size = struct.unpack_from("<II", data, pos)
        require(size >= 8 and pos + size <= 32 + length, "invalid command")
        if cmd == 0x19:
            name, va, vm, off, n, _, prot = struct.unpack_from("<16s4Q2I", data, pos + 8)
            if prot:
                require(n <= vm and off + n <= len(data), "bad segment")
                segments.append(Segment(image, name.rstrip(b"\0").decode(), va, vm, off, n, prot))
        elif cmd == 5:
            require(entry is None and struct.unpack_from("<II", data, pos + 8) == (6, 68),
                    "unexpected thread state")
            entry, = struct.unpack_from("<Q", data, pos + 16 + 32 * 8)
        pos += size
    require(pos == 32 + length and segments and segments[0].name == "__TEXT", "invalid image")
    return segments, entry


def layout(disk, entry, header):
    images = {name: disk[pos:pos + n] for (name, n, _), pos in zip(FILES, (0, DYLD_OFFSET))}
    result = []
    for name, data in images.items():
        segments, initial = image_layout(data, name)
        if name == "dyld":
            require(initial is not None and segments[0].contains(initial), "bad dyld entry")
            slide = entry - initial
        else:
            slide = header - segments[0].start
        require(slide >= 0 and slide % PAGE == 0, f"unaligned {name} slide, verify photo")
        for s in segments:
            addr = s.start + slide
            require(addr + s.size <= 0xfc0000000, "outside A8 user image range")
            result.append(Segment(name, s.name, addr, s.size, s.offset, s.length, s.prot))
    result.sort(key=lambda s: s.start)
    require(all(a.start + a.size <= b.start for a, b in zip(result, result[1:])), "overlapping images")
    return images, result


def locate(segments, address):
    for seg in segments:
        if seg.contains(address):
            delta = address - seg.start
            flags = "".join(c if seg.prot & bit else "-" for c, bit in zip("rwx", (1, 2, 4)))
            off = seg.offset + delta if delta < seg.length else None
            file = f"file +{off:#x}" if off is not None else "zero fill"
            return f"{seg.image} {seg.name}+{delta:#x}, {file}, initial {flags}", seg, off
    for base in (0xfffffc000, 0xfffff4000):
        if base <= address < base + PAGE:
            return f"commpage {base:#x}+{address - base:#x}", None, None
    return "outside the two images and commpages", None, None


def syndrome(esr):
    require(0 <= esr < 1 << 32, "invalid ESR")
    ec, fsc = esr >> 26, esr & 63
    if ec not in (0x20, 0x24):
        return f"EC {ec:#x}, no EL0 abort classification"
    operation = "instruction fetch" if ec == 0x20 else ("write" if esr & 64 else "read")
    if fsc < 16:
        kind = ("address size", "translation", "access flag", "permission")[fsc >> 2]
        status = f"{kind} level {fsc & 3}"
    else:
        status = f"FSC {fsc:#x}"
    return f"{operation}, {status}" + (", FAR invalid" if esr & (1 << 10) else "")


def report(directory, entry, header, pc, far, esr, code, sp, lr):
    images, segments = layout(make_pair(directory), entry, header)
    print(f"EL0 {syndrome(esr)}, exception code {code:#x}")
    for label, address in (("PC", pc), ("FAR", far), ("SP", sp), ("LR", lr)):
        if label == "FAR" and esr & (1 << 10):
            continue
        where, seg, off = locate(segments, address)
        print(f"{label} {address:#x}  {where}")
        if label == "PC" and seg and seg.prot & 4 and off is not None and not pc % 4:
            require(off + 4 <= seg.offset + seg.length, "truncated instruction")
            import capstone as cs
            decoder = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            instructions = decoder.disasm(images[seg.image][off:off + 4], pc)
            for insn in instructions:
                print(f"On-disk instruction  {insn.mnemonic} {insn.op_str}")
    if not esr & (1 << 10):
        print(f"FAR minus SP  {far - sp:+#x}")


def screen_value(raw):
    if raw.lower().startswith("0x"):
        raw = raw[2:]
    if not 1 <= len(raw) <= 16 or any(c not in "0123456789abcdefABCDEF" for c in raw):
        raise argparse.ArgumentTypeError("expected 1 to 16 hexadecimal digits")
    return int(raw, 16)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="private folder with launchd and dyld")
    for stage, name in enumerate(("entry", "header", "pc", "far", "esr", "code", "sp", "lr"), 503):
        parser.add_argument(name, type=screen_value, help=f"stage {stage}")
    report(**vars(parser.parse_args()))
