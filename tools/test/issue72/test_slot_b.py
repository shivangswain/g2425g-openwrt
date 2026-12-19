# SPDX-License-Identifier: GPL-2.0-only
import unittest

from layout import HERE, Region, classify, parse
from slot_b import check_bounds, check_offsets, flash_constants, model_b


class SlotTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = ((HERE / "fixtures" / ("issue72-" + s + ".txt")).read_text()
                          for s in ("A", "B"))
        self.stock = classify(self.a)[1]
        self.block = flash_constants()["ERASE_BLK"]

    def test_b_only(self):
        parts = model_b(self.stock)
        self.assertEqual(parts, model_b(classify(self.b)[1]))
        self.assertEqual(parts["kernel"].start, self.stock["A"].end)
        self.assertEqual(parts["wifi-cal"].length, self.block)
        self.assertEqual(parts["ubi"].end, self.stock["config"].start)
        self.assertEqual(sum(p.length for p in parts.values()), self.stock["B"].length)
        for p in parts.values():
            self.assertEqual(p.overlap(self.stock["B"]), p.length)

    def test_old_base_overlap_and_out_of_bounds(self):
        parts = model_b(self.stock)
        start = self.stock["A"].start + flash_constants()["SLOT_SIZE"]
        shifted = dict(self.stock, B=Region(start, self.stock["B"].length))
        with self.assertRaisesRegex(ValueError, "overlaps A"):
            model_b(shifted)
        for delta in (-self.block, 1, self.block):
            ubi = parts["ubi"]
            edited = dict(parts, ubi=Region(ubi.start, ubi.length + delta))
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                check_bounds(self.stock, edited, self.block)

    def report(self, table):
        out, cursor = [], 0
        for i, (name, size, erase) in enumerate(parse(table)):
            # A synthetic nested filesystem ending exactly at the parent boundary.
            start = cursor - size if name == "rootfs" else cursor
            out.append(f"mtd{i} {start} {size} {erase} {erase // 64}")
            cursor = start + size
        return "\n".join(out)

    def test_metadata_from_stock_a(self):
        self.assertEqual(check_offsets(self.a, self.report(self.a)),
                         (self.stock, self.block // 64))

    def test_running_b_is_not_a_target(self):
        with self.assertRaisesRegex(ValueError, "Slot B is running"):
            check_offsets(self.b, self.report(self.b))

    def test_reject_bad_reports(self):
        report = self.report(self.a)
        rows = report.splitlines()
        for bad in (report + "\n" + rows[-1], "\n".join(rows[1:]), report.replace("mtd3", "mtd2")):
            with self.assertRaises(ValueError):
                check_offsets(self.a, bad)
        # Test every reported offset (including rootfs) and geometry field independently.
        for i, row in enumerate(rows):
            for j in range(1, 5):
                fields = row.split()
                fields[j] = str(int(fields[j]) + 1)
                with self.subTest(row=i, field=j), self.assertRaises(ValueError):
                    check_offsets(self.a, report.replace(row, " ".join(fields)))
