# SPDX-License-Identifier: GPL-2.0-only
"""Read flash addresses out of a saved stock backup, offline.

The stock 3.18 kernel has no sysfs offsets. Two other sources state them:
the partition table compiled into the stock kernel, and the addresses the
bootloader (bootbase in mtd0, bootram at the end of each slot) hard-codes.
"""
from dataclasses import dataclass
from pathlib import Path
import lzma
import re
import struct
import sys
import zlib

from layout import classify, parse, region_name, saved_table
from slot_b import check_offsets, flash_constants, model_b

ENTRY = struct.Struct("<I4xQQII")   # 3.18 struct mtd_partition on 32-bit MIPS
APPEND = (1 << 64) - 1              # MTDPART_OFS_APPEND
UNPACK_MAX = 32 << 20
LZMA_STOCK = 0x5D


@dataclass(frozen=True)
class Image:
    version: str
    rootfs_at: int
    kernel: bytes
    bootram: bytes


def unpack(blob):
    """Unpack one .lzma stream with a bounded output. Trailing bytes are ignored."""
    try:
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE, memlimit=64 << 20)
        data = decoder.decompress(blob, max_length=UNPACK_MAX)
    except lzma.LZMAError as error:
        raise ValueError(f"LZMA data does not unpack ({error})") from error
    if not decoder.eof:
        raise ValueError("LZMA data is truncated or too large")
    return data


def read_image(slot):
    """Check the HDR2 header and CRC of a saved slot, then unpack its parts."""
    c = flash_constants()
    head = c["HDR2_LEN"]
    if len(slot) < head or slot[:4] != b"HDR2":
        raise ValueError("No HDR2 image")
    length, total, crc = struct.unpack_from("<III", slot, 4)
    kernel, rootfs = struct.unpack_from("<II", slot, 0x50)
    load, = struct.unpack_from("<I", slot, 0x7C)
    trailer, = struct.unpack_from("<I", slot, 0x9C)
    if length != head or load != c["HDR2_LOAD_ADDR"]:
        raise ValueError("Unexpected HDR2 header")
    at = head + kernel + rootfs
    if not kernel or not rootfs or not trailer or not at + trailer <= total <= len(slot):
        raise ValueError("HDR2 lengths do not fit the slot")
    if ~zlib.crc32(slot[head:total]) & 0xFFFFFFFF != crc:
        raise ValueError("CRC mismatch")
    version = slot[0x10:0x20].split(b"\0")[0].decode("ascii", "replace")
    return Image(version, head + kernel, unpack(slot[head:head + kernel]),
                 unpack(slot[at:at + trailer]))


def kernel_tables(kernel):
    """Find every mtd_partition array in the unpacked kernel that starts at the bootloader."""
    base = flash_constants()["HDR2_LOAD_ADDR"]

    def name_at(pointer):
        raw = kernel[pointer - base:pointer - base + 32] if pointer >= base else b""
        m = re.match(rb"([\w-]+)\0", raw)
        return m and m[1].decode()

    tables = []
    # The linker may store the name as the tail of a longer string.
    for text in re.finditer(rb"bootloader\0", kernel):
        pointer = struct.pack("<I", base + text.start())
        at = kernel.find(pointer)
        while at >= 0:
            rows, seen, cursor = [], set(), 0
            for pos in range(at, len(kernel) - ENTRY.size + 1, ENTRY.size):
                ref, size, offset, _, _ = ENTRY.unpack_from(kernel, pos)
                name = name_at(ref)
                if not name or name in seen or not 0 < size < 1 << 32:
                    break
                if offset == APPEND:
                    offset = cursor
                elif offset >= 1 << 32:
                    break
                seen.add(name)
                rows.append((name, size, offset))
                cursor = offset + size
            if at % 8 == 0 and len(rows) > 1 and rows[0][2] == 0:
                tables.append(rows)
            at = kernel.find(pointer, at + 4)
    return tables


def kernel_offsets(table, kernel):
    """Return the offsets of the one compiled table that agrees with /proc/mtd."""
    wanted = [(name, size) for name, size, _ in parse(table) if name != "rootfs"]
    tables = kernel_tables(kernel)
    found = {tuple(offset for _, _, offset in rows) for rows in tables
             if [(name, size) for name, size, _ in rows] == wanted}
    if len(found) != 1:
        raise ValueError(f"{len(tables)} partition tables in the kernel, "
                         f"{len(found)} distinct maps agree with /proc/mtd")
    return dict(zip((name for name, _ in wanted), found.pop()))


def bootbase(mtd0):
    """Unpack the second-stage loader. Its position in mtd0 can differ per build."""
    for m in re.finditer(re.escape(bytes([LZMA_STOCK])) + rb"\0\0..", mtd0, re.S):
        try:
            data = unpack(mtd0[m.start():])
        except ValueError:
            continue
        banner = re.search(rb"Bootbase[\x20-\x7e]{4,60}", data)
        if banner:
            return banner[0].decode(), data
    raise ValueError("No Bootbase stage found in the bootloader backup")


def upper_loads(code, address):
    """Count MIPS 'lui reg, address >> 16' instructions."""
    if address & 0xFFFF:
        raise ValueError("Address needs more than a lui")
    want = 0x3C000000 | address >> 16
    return sum(word & 0xFFE0FFFF == want
               for word, in struct.iter_unpack("<I", code[:len(code) & ~3]))


def check_loader(label, code, stock, needed):
    """Require the modelled addresses, and none of the standard layout's slot B."""
    old = stock["A"].start + flash_constants()["SLOT_SIZE"]
    if upper_loads(code, old):
        raise ValueError(f"{label} refers to the standard slot B at {old:#x}")
    counts = {name: upper_loads(code, stock[name].start) for name in needed}
    missing = [name for name, n in counts.items() if not n]
    if missing:
        raise ValueError(f"{label} never loads the modelled address of {', '.join(missing)}")
    return counts


def offset_report(table, offsets, geometry, rootfs_at):
    """Build the rows slot_b.check_offsets() takes: offset, size, erase size, page size."""
    rows = parse(table)
    lines = geometry.split("\n")[:-1]
    if len(lines) != len(rows):
        raise ValueError("Incomplete geometry")
    out = []
    for (name, _, _), line in zip(rows, lines):
        fields = line.split()
        if len(fields) != 4:
            raise ValueError("Malformed geometry row")
        at = offsets["linux"] + rootfs_at if name == "rootfs" else offsets[name]
        out.append(" ".join([fields[0], str(at)] + fields[1:]))
    return "\n".join(out)


def load(folder, rows, name):
    index = next(i for i, row in enumerate(rows) if row[0] == name)
    path = folder / f"mtd{index}.bin"
    if path.is_symlink() or not path.is_file() or path.stat().st_size != rows[index][1]:
        raise ValueError(f"{path.name} ({name}) is missing or has the wrong size")
    return path.read_bytes()


def examine(folder):
    """Check a directory written by collect.sh. Yields one line per finding."""
    table = saved_table(folder / "proc_mtd.txt")
    active, stock = classify(table)
    rows = parse(table)
    sizes = {name: size for name, size, _ in rows}
    yield f"Layout matches issue 72. Stock runs from slot {active}."

    image = read_image(load(folder, rows, "linux"))
    if sizes["linux"] - image.rootfs_at != sizes["rootfs"]:
        raise ValueError("The running kernel's rootfs does not match the saved slot")
    yield f"Running image {image.version}: header, CRC and unpacking are good."

    offsets = kernel_offsets(table, image.kernel)
    for name, at in offsets.items():
        if stock[region_name(name, active)].start != at:
            raise ValueError(f"The kernel puts {name} at {at:#x}, not where the model does")
    yield f"The kernel's own partition table gives the modelled offset for all {len(offsets)} areas."

    banner, code = bootbase(load(folder, rows, "bootloader"))
    counts = check_loader("The bootbase", code, stock, ("B", "flag", "flagback"))
    yield (f"{banner} loads slot B {stock['B'].start:#x} ({counts['B']}x), flag "
           f"{stock['flag'].start:#x} and flagback {stock['flagback'].start:#x}.")
    check_loader("The running slot's bootram", image.bootram, stock, ("B",))
    yield "The running slot's bootram uses the same slot B address."

    report = offset_report(table, offsets, saved_table(folder / "geometry.txt"), image.rootfs_at)
    _, page = check_offsets(table, report)
    yield f"Geometry agrees. Page size {page} bytes."
    for name, part in model_b(stock).items():
        yield f"Modelled {name}: [{part.start:#x}, {part.end:#x})"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 stock_map.py COLLECTED_DIRECTORY")
    try:
        for finding in examine(Path(sys.argv[1])):
            print(finding)
    except (ValueError, OSError) as error:
        sys.exit(f"Unverified. {error}")
    print("Bad-block remapping, the fail counter and recovery are not checked. "
          "Installation remains unsupported.")
