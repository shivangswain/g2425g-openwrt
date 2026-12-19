# SPDX-License-Identifier: GPL-2.0-only
"""Host-only slot B model. This module does not open flash or build images."""
import argparse
from pathlib import Path
import re

from layout import HERE, Region, classify, parse, region_name, saved_table


def flash_constants():
    header = (HERE.parents[1] / "flash/common.h").read_text()
    values = dict(re.findall(r"^#define\s+(UBI_OFF|ERASE_BLK|SLOT_SIZE)\s+(0x[\da-fA-F]+)u$",
                             header, re.M))
    return {key: int(values[key], 16) for key in ("UBI_OFF", "ERASE_BLK", "SLOT_SIZE")}


def check_bounds(stock, regions, erase):
    """Require a gapless, erase-aligned subdivision of B, disjoint from all other areas."""
    cursor = stock["B"].start
    for label in ("kernel", "wifi-cal", "ubi"):
        part = regions[label]
        if part.start != cursor or part.start % erase or part.length <= 0 or part.length % erase:
            raise ValueError(f"Invalid boundary for {label}")
        for name, area in stock.items():
            if name != "B" and area.overlap(part):
                raise ValueError(f"{label} overlaps {name}")
        cursor = part.end
    if cursor != stock["B"].end:
        raise ValueError("Wrong end of slot B")


def model_b(stock):
    """Move the port's kernel and calibration relative to B. Model the rest as UBI."""
    constants = flash_constants()
    prefix, block = constants["UBI_OFF"], constants["ERASE_BLK"]
    b = stock["B"]
    regions = {
        "kernel": Region(b.start, prefix - block),
        "wifi-cal": Region(b.start + prefix - block, block),
        "ubi": Region(b.start + prefix, b.length - prefix),
    }
    check_bounds(stock, regions, block)
    return regions


def check_offsets(table, report):
    """Compare every saved sysfs row with the table and its inferred logical offset."""
    active, stock = classify(table)
    rows = parse(table)
    lines = report.splitlines()
    if len(lines) != len(rows):
        raise ValueError("Incomplete or extra sysfs rows")
    page_size = None
    for i, ((name, size, erase), line) in enumerate(zip(rows, lines)):
        fields = line.split()
        if len(fields) != 5 or fields[0] != f"mtd{i}" or not all(
                re.fullmatch(r"[0-9]+", v) for v in fields[1:]):
            raise ValueError(f"Malformed sysfs row for mtd{i}")
        offset, length, block, page = map(int, fields[1:])
        if (length, block) != (size, erase) or not page or block % page or page & (page - 1):
            raise ValueError(f"Geometry mismatch for {name}")
        if page_size is not None and page_size != page:
            raise ValueError("Inconsistent page size")
        page_size = page
        if name == "rootfs":
            parent = stock[active]
            if not (parent.start < offset and offset + size <= parent.end):
                raise ValueError("rootfs outside running slot")
        elif stock[region_name(name, active)].start != offset:
            raise ValueError(f"Offset mismatch for {name}")
    if active != "A":
        raise ValueError("Slot B is running. It cannot be the trial target")
    if rows[0][2] != flash_constants()["ERASE_BLK"]:
        raise ValueError("Erase size differs from port")
    return stock, page_size


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", type=Path, help="Saved stock /proc/mtd")
    parser.add_argument("offsets", type=Path, help="Saved output of offsets.sh")
    args = parser.parse_args()
    try:
        stock, page = check_offsets(saved_table(args.table), saved_table(args.offsets))
        regions = model_b(stock)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Unverified. {error}\n")
    print(f"Saved logical offsets match the model. Stock A active. Page size {page} bytes.")
    for name, part in regions.items():
        print(f"Modelled {name}: [{part.start:#x}, {part.end:#x})")
    print("No bootloader, remapping or recovery check. Installation remains unsupported.")
