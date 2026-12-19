#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Compile both device trees on the host and compare the logical regions."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from layout import HERE, MIB, Region, classify
from slot_b import check_bounds, flash_constants, model_b

BOARD = "en7528_nokia_g-2425g"
NAND = "/spi@1fa10000/nand@0/partitions"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def compile_dts(source, dts, include, out):
    pp = subprocess.check_output([
        "cc", "-E", "-x", "assembler-with-cpp", "-nostdinc", "-undef", "-D__DTS__",
        "-I", dts, "-I", include, source,
    ])
    subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", out, "-"],
                   input=pp, check=True)


def get(blob, *args):
    return subprocess.check_output(["fdtget", blob, *args], text=True).strip()


def reg(blob, path):
    return Region(*(int(v, 16) for v in get(blob, "-tx", path, "reg").split()))


def check_ram(blob):
    text = subprocess.check_output(["dtc", "-I", "dtb", "-O", "dts", blob],
                                   text=True).lower()
    for word in ("spi@", "nand", "partitions", "econet,bmt", "ubi", "root=",
                 "mtd", "wifi@", "pcie@", "ethernet@", "ethernet-switch@",
                 "pon-phy@", "gpon-", "optical-frontend@", "usb@"):
        require(word not in text, f"Unexpected device or argument in RAM tree: {word}")
    require(get(blob, "/aliases", "serial0") == "/serial@1fbf0000", "UART missing")
    require(get(blob, "/chosen", "stdout-path") == "serial0:115200n8", "Console mismatch")
    pin = "/system-controller@1fbf0200/pinctrl/opt-txdis-hog"
    require({"gpio-hog", "output-high"} <= set(get(blob, "-p", pin).split()),
            "TX disable request missing")
    require(get(blob, "-tu", pin, "gpios") == "21 0", "TX disable pin mismatch")
    print("RAM tree checked. UART present. No flash, network or optical controller nodes.")


def partitions(blob, node=NAND, readonly=False):
    parts = {}
    for child in get(blob, "-l", node).splitlines():
        path = node + "/" + child
        if readonly:
            require("read-only" in get(blob, "-p", path).split(), f"Missing read-only on {path}")
        label = get(blob, path, "label")
        require(label not in parts, "Duplicate partition in project tree")
        parts[label] = reg(blob, path)
    return parts


def compare(parts, name):
    active, model = classify((HERE / "fixtures" / name).read_text())
    # The tables have sizes, not offsets. Assume contiguous partitions starting at zero,
    # treating rootfs as an alias inside the active firmware slot.
    for key in model.keys() - {"A", "B"}:
        require(model[key] == parts[key], f"Common region differs: {key}")
    require(parts["linux"].start == model["A"].start, "Unexpected slot A base")
    require(parts["image1"].end == parts["image_oflt"].start, "Check default image map")
    require(parts["image_oflt"].end == model["B"].end, "Check end of firmware area")
    print(f"{name} (running {active}). Model assumes contiguous BMT-logical regions.")
    print(f"  Modelled slot B base {model['B'].start:#x}. Project base {parts['image1'].start:#x}.")
    for part in ("image1", "wifi-cal", "ubi"):
        overlap = parts[part].overlap(model["A"])
        require(overlap > 0, "Geometry changed. Review the hazard before updating tests.")
        print(f"  Project {part} intersects modelled stock A by {overlap / MIB:g} MiB.")
    return model


def check_variant(parts, stock, tmp):
    """Round-trip a partition table alone. No flash controller or bootable board."""
    constants = flash_constants()
    block = constants["ERASE_BLK"]
    original = parts["image1"]
    require(original.length == constants["SLOT_SIZE"], "Project slot size changed")
    reference = model_b({"B": original})
    for label in ("ubi", "wifi-cal"):
        require(reference[label] == parts[label], f"Project {label} layout changed")

    # Flatten the proposed slot into three distinct ranges so no mapping overlaps.
    ranges = model_b(stock)
    expected = {key: value for key, value in stock.items() if key != "B"}
    expected.update(ranges)
    source = ["/dts-v1/;", "/ { partitions {", 'compatible = "fixed-partitions";',
              "#address-cells = <1>;", "#size-cells = <1>;"]
    for name, part in expected.items():
        source.append(f'partition@{part.start:x} {{ label = "{name}"; '
                      f'reg = <{part.start:#x} {part.length:#x}>; read-only; }};')
    source.append("}; };")
    blob = Path(tmp) / "partition-test.dtb"
    subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", blob, "-"],
                   input="\n".join(source), text=True, check=True)
    result = partitions(blob, "/partitions", readonly=True)
    require(result == expected, "Compiled variant map differs from model")
    check_bounds(stock, result, block)
    for label in ranges:
        r = result[label]
        print(f"  Variant {label} [{r.start:#x}, {r.end:#x}) within modelled B.")
    print("Read-only partition test passed. Stock A and shared areas unchanged in the model.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dts", type=Path, help="Port-patched target/linux/econet/dts")
    parser.add_argument("include", type=Path, help="Patched Linux include directory")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        normal, ram = Path(tmp) / "project.dtb", Path(tmp) / "ram.dtb"
        compile_dts(args.dts / (BOARD + ".dts"), args.dts, args.include, normal)
        compile_dts(HERE / (BOARD + "-3tn00562dbaa-ram.dts"), args.dts, args.include, ram)
        check_ram(ram)
        require(reg(normal, "/memory@0") == reg(ram, "/memory@0"), "Memory bounds differ")
        parts = partitions(normal)
        a = compare(parts, "issue72-A.txt")
        b = compare(parts, "issue72-B.txt")
        require(a == b, "The stock A/B reports disagree")
        check_variant(parts, a, tmp)
        print("Host tests only. No board was booted.")


if __name__ == "__main__":
    main()
