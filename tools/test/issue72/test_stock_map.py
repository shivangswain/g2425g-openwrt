# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic firmware only. The compiled table and loader code are built here."""
from pathlib import Path
import os
import random
import re
import struct
import subprocess
import sys
import tempfile
import unittest

from layout import HERE, classify, parse
from slot_b import flash_constants
import stock_map

sys.path.insert(0, str(HERE.parents[1] / "flash"))
from mkfixture import hdr2, lzma_alone, text_like  # noqa: E402

LOAD = flash_constants()["HDR2_LOAD_ADDR"]
APPEND = stock_map.APPEND


def pack(data):
    return lzma_alone(data, 3, 0, 2)


def lui(address, reg=2):
    return struct.pack("<I", 0x3C000000 | reg << 16 | address >> 16)


def kernel_with(*tables):
    """Two tables back to back, like the stock kernel."""
    blob = bytearray(text_like(random.Random(7), 0x8000)) + b"my-"
    names = {}
    for name, _, _ in sum(tables, []):
        if name not in names:
            names[name] = LOAD + len(blob)
            blob += name.encode() + b"\0"
    blob += bytes(-len(blob) % 8)
    for name, size, offset in sum(tables, []):
        blob += stock_map.ENTRY.pack(names[name], size, offset, 0, 0)
    return bytes(blob + bytes(64))


class Unit:
    """A saved backup of one imaginary stock unit."""

    def __init__(self, active="A", **edit):
        self.active = active
        self.slot_b = edit.get("slot_b")
        self.kernel_shift = edit.get("kernel_shift", 0)
        self.append = edit.get("append", False)
        table = (HERE / "fixtures" / f"issue72-{active}.txt").read_text()
        self.stock = classify(table)[1]
        kernel = pack(kernel_with(self.rows("B"), self.rows("A")))
        root = random.Random(3).randbytes(0x3000)
        target = self.slot_b or self.stock["B"].start
        boot = pack(text_like(random.Random(5), 0x2000) + lui(target))
        payload = kernel + root + boot
        image = hdr2(payload, len(kernel), len(root), len(boot), "SYNTHETIC")
        self.slot = bytes(image) + payload
        rootfs = self.stock["A"].length - len(image) - len(kernel)
        self.table = re.sub(r'[\da-f]{8}(?= \w+ "rootfs")', f"{rootfs:08x}", table)
        code = text_like(random.Random(9), 0x2000) + b"Bootbase1.1-Test-Build\0\0"
        code += bytes(-len(code) % 4) + lui(target) + lui(target, 5)
        code += lui(self.stock["flag"].start) + lui(self.stock["flagback"].start)
        self.mtd0 = bytes(0x20000) + pack(code)

    def rows(self, active):
        other = {"A": ("linux", "image1"), "B": ("image0", "linux")}[active]
        names = dict(zip("AB", other))
        out = []
        for name, part in self.stock.items():
            start = part.start + (self.kernel_shift if name == "config" else 0)
            out.append((names.get(name, name), part.length, APPEND if self.append else start))
        return out

    def save(self, folder):
        (folder / "proc_mtd.txt").write_text(self.table)
        geometry = ""
        for i, (name, size, erase) in enumerate(parse(self.table)):
            geometry += f"mtd{i} {size} {erase} 2048\n"
            blob = {"bootloader": self.mtd0, "linux": self.slot}.get(name)
            if blob:
                (folder / f"mtd{i}.bin").write_bytes(blob.ljust(size, b"\xff"))
        (folder / "geometry.txt").write_text(geometry)


class StockMapTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_unit(self, unit):
        unit.save(self.dir)
        return list(stock_map.examine(self.dir))

    def test_good_backup(self):
        for append in (False, True):
            with self.subTest(append=append):
                out = "\n".join(self.run_unit(Unit(append=append)))
                self.assertIn("all 13 areas", out)
                self.assertIn("slot B 0x2a00000 (2x)", out)
                self.assertIn("Modelled ubi: [0x3100000, 0x5380000)", out)

    def test_running_b_is_refused_last(self):
        with self.assertRaisesRegex(ValueError, "Slot B is running"):
            self.run_unit(Unit("B"))

    def test_kernel_map_differs(self):
        with self.assertRaisesRegex(ValueError, "The kernel puts config at"):
            self.run_unit(Unit(kernel_shift=0x20000))

    def test_loader_uses_standard_slot_b(self):
        with self.assertRaisesRegex(ValueError, "bootbase refers to the standard slot B"):
            self.run_unit(Unit(slot_b=0x2280000))

    def test_loader_uses_unknown_slot_b(self):
        with self.assertRaisesRegex(ValueError, "never loads the modelled address of B"):
            self.run_unit(Unit(slot_b=0x1980000))

    def test_damaged_files(self):
        unit = Unit()
        unit.save(self.dir)
        slot = self.dir / "mtd2.bin"
        good = slot.read_bytes()
        flipped = bytearray(good)
        flipped[0x4000] ^= 1
        for blob, why in ((bytes(flipped), "CRC"), (good[:-1], "wrong size"),
                          (b"\xff" * len(good), "No HDR2")):
            slot.write_bytes(blob)
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                list(stock_map.examine(self.dir))
        slot.write_bytes(good)
        (self.dir / "mtd0.bin").write_bytes(bytes(0x40000))
        with self.assertRaisesRegex(ValueError, "No Bootbase"):
            list(stock_map.examine(self.dir))

    def test_table_from_another_layout(self):
        rows = [(n, s - 0x20000 if n == "log" else s, o) for n, s, o in Unit().rows("A")]
        with self.assertRaisesRegex(ValueError, "0 distinct maps agree"):
            stock_map.kernel_offsets(Unit().table, kernel_with(rows))

    def test_published_header_agrees_with_published_table(self):
        # Issue 72, slot B report: mtd2 header words 0x50 and 0x54, and /proc/mtd.
        kernel = 0x003A14C5
        sizes = {n: s for n, s, _ in parse((HERE / "fixtures/issue72-B.txt").read_text())}
        self.assertEqual(sizes["linux"] - flash_constants()["HDR2_LEN"] - kernel, sizes["rootfs"])


FAKE_SSH = """#!/bin/sh
# Stand-in for ssh: no network. The last argument is the remote command.
for last; do :; done
case "$last" in
*@*) exit 0 ;;
esac
echo "$last" >> "$FAKE/log"
case "$last" in
"cat /proc/mtd") cat "$FAKE/proc_mtd" ;;
*class/mtd*) echo "mtd0 1 1 1" ;;
"cat /dev/mtd"*) echo "data ${last##*/}" ;;
"sha256sum /dev/mtd"*)
    if [ "${last##*/}" = "${FLAKY:-}" ]; then echo "0  x"; else
    echo "data ${last##*/}" | python3 -c 'import hashlib,sys;print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest()," x")'; fi ;;
*) echo none ;;
esac
"""


class CollectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        (self.tmp / "bin").mkdir()
        ssh = self.tmp / "bin/ssh"
        ssh.write_text(FAKE_SSH)
        ssh.chmod(0o755)
        (self.tmp / "proc_mtd").write_text((HERE / "fixtures/issue72-A.txt").read_text())
        self.out = self.tmp / "saved"

    def run_it(self, *args, **env):
        path = f"{self.tmp / 'bin'}:{os.environ['PATH']}"
        return subprocess.run(["sh", HERE / "collect.sh", *args], capture_output=True, text=True,
                              env={**os.environ, "PATH": path, "FAKE": str(self.tmp), **env})

    def files(self):
        return sorted((p.name for p in self.out.glob("mtd*.bin")), key=lambda n: int(n[3:-4]))

    def test_default_set(self):
        result = self.run_it(self.out, "root@192.0.2.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.files(), [f"mtd{n}.bin" for n in (0, 2, 4, 9, 10)])
        self.assertEqual(self.out.stat().st_mode & 0o077, 0)
        self.assertEqual((self.out / "mtd0.bin").stat().st_mode & 0o077, 0)

    def test_all_skips_only_rootfs(self):
        self.assertEqual(self.run_it("--all", self.out, "root@192.0.2.1", FLAKY="mtd5").returncode, 0)
        self.assertEqual(self.files(), [f"mtd{n}.bin" for n in range(14) if n != 3])

    def test_router_commands_only_read(self):
        self.run_it("--all", self.out, "root@192.0.2.1")
        for line in (self.tmp / "log").read_text().splitlines():
            self.assertNotRegex(line, r">|\b(dd|mtd |tee|rm|mv|cp|flash\w*|nandwrite|reboot)\b")
            self.assertRegex(line, r"^(cat|dmesg|grep|sha256sum|i=0|echo mtd)\b")

    def test_refusals(self):
        self.assertNotEqual(self.run_it(self.out, "root@192.0.2.1", FLAKY="mtd2").returncode, 0)
        self.assertIn("exists", self.run_it(self.out, "root@192.0.2.1").stderr)
        subprocess.run(["git", "init", "-q", self.tmp / "repo"], check=True)
        inside = self.tmp / "repo/saved"
        self.assertIn("Git checkout", self.run_it(inside, "root@192.0.2.1").stderr)
        self.assertFalse(inside.exists())
        for args in ((), ("x",), ("x", "host"), ("x", "-oProxyCommand=x@y")):
            self.assertEqual(self.run_it(*args).returncode, 2)

    def test_restricted_login(self):
        (self.tmp / "proc_mtd").write_text("Unknown command\n")
        self.assertIn("Linux shell", self.run_it(self.out, "root@192.0.2.1").stderr)


if __name__ == "__main__":
    unittest.main()
