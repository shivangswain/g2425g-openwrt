# SPDX-License-Identifier: GPL-2.0-only
"""Identify the reported Nokia variant from a saved text table, offline."""
from dataclasses import dataclass
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
MIB = 1 << 20
LINE = re.compile(r'mtd(\d+):\s+([\da-fA-F]{8})\s+([\da-fA-F]{8})\s+"([\w-]+)"')


@dataclass(frozen=True)
class Region:
    start: int
    length: int

    @property
    def end(self):
        return self.start + self.length

    def overlap(self, other):
        return max(0, min(self.end, other.end) - max(self.start, other.start))


def parse(text):
    rows = []
    lines = text.strip().splitlines()
    if not lines or lines[0].split() != ["dev:", "size", "erasesize", "name"]:
        raise ValueError("Expected a /proc/mtd text table")
    for index, line in enumerate(lines[1:]):
        m = LINE.fullmatch(line.strip())
        if not m or int(m[1]) != index:
            raise ValueError("Missing or malformed row %d" % index)
        size, block = int(m[2], 16), int(m[3], 16)
        name = m[4]
        if not block or not size or block & (block - 1):
            raise ValueError("Invalid geometry")
        if name != "rootfs" and size % block:
            raise ValueError("Unaligned partition")
        rows.append((name, size, block))
    if len(set(row[0] for row in rows)) != len(rows):
        raise ValueError("Duplicate partition")
    return rows


def region_name(name, active):
    return {"linux": active, "image0": "A", "image1": "B"}.get(name, name)


def classify(text):
    rows = parse(text)
    # Linux reports rootfs inside the running slot. It is not another allocation.
    # Names of the running slot and its sibling depend on which image booted.
    for slot in ("A", "B"):
        reference = parse((HERE / "fixtures" / ("issue72-" + slot + ".txt")).read_text())
        def signature(entries):
            return [(name, size if name != "rootfs" else None, block)
                    for name, size, block in entries]
        if signature(rows) != signature(reference):
            continue
        sizes = {name: size for name, size, _ in rows}
        if not 0 < sizes["rootfs"] < sizes["linux"]:
            raise ValueError("Root filesystem does not fit in its parent")
        regions = {}
        offset = 0
        for name, size, _ in rows:
            if name == "rootfs":
                continue
            regions[region_name(name, slot)] = Region(offset, size)
            offset += size
        return slot, regions
    raise ValueError("Unknown layout or different variant")


def saved_table(path):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 16384:
        raise ValueError("Supply a small, local, regular text file")
    return path.read_text(encoding="ascii")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 layout.py SAVED_TABLE.txt")
    try:
        active, sizes = classify(saved_table(Path(sys.argv[1])))
    except (ValueError, OSError) as error:
        sys.exit("Unverified. " + str(error))
    print("Matches issue 72, stock running from slot", active)
    print("Firmware slot size", sizes["A"].length / MIB, "MiB")
    print("This identifies the table format only. No installation is approved.")
