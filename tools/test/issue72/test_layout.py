# SPDX-License-Identifier: GPL-2.0-only
import re
import unittest
from layout import HERE, Region, classify, parse
from slot_b import flash_constants


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = ((HERE / "fixtures" / ("issue72-" + s + ".txt")).read_text()
                          for s in ("A", "B"))

    def test_both_active_slots_give_identical_map(self):
        a, first = classify(self.a)
        b, second = classify(self.b)
        self.assertEqual((a, b), ("A", "B"))
        self.assertEqual(first, second)
        self.assertNotIn("rootfs", first)
        self.assertEqual(first["A"].length, first["B"].length)
        self.assertEqual(first["A"].end, first["B"].start)
        self.assertEqual(first["B"].end, first["config"].start)
        self.assertEqual(first["A"].overlap(first["B"]), 0)

    def test_published_slot_size(self):
        self.assertEqual(classify(self.a)[1]["A"].length, flash_constants()["SLOT_SIZE_415M"])

    def test_nested_rootfs_size_can_vary(self):
        for s in (self.a, self.b):
            edit = re.sub(r'[a-f0-9]{8}(?= \w+ "rootfs")', "01000001", s)
            self.assertNotEqual(s, edit)
            self.assertEqual(classify(edit), classify(s))

    def test_same_count_is_insufficient(self):
        # Issue 67 has image_oflt but no data. It also has 14 entries.
        # Use the project's stock table when this test lives in the port tree.
        script = HERE.parents[2] / "installer/install.sh"
        if not script.is_file():
            self.skipTest("requires the port checkout")
        stock = script.read_text().split("EXPECT='", 1)[1].split("'", 1)[0]
        stock = stock.replace("ROOTFS", "01000000")
        lines = [self.a.splitlines()[0]] + stock.splitlines()
        self.assertEqual(len(lines[:-1]), len(self.a.splitlines()))
        for table in (lines, lines[:-1]):
            sample = "\n".join(table)
            self.assertTrue(parse(sample))
            with self.assertRaises(ValueError):
                classify(sample)

    def test_installer_knows_the_same_table(self):
        script = (HERE.parents[2] / "installer/install.sh").read_text()
        table = script.split("EXPECT72='", 1)[1].split("'", 1)[0].replace("ROOTFS", "01000000")
        self.assertEqual(classify(self.a.splitlines()[0] + "\n" + table), classify(self.a))

    def test_invalid_tables(self):
        root_size = next(n for name, n, _ in parse(self.a) if name == "rootfs")
        for text in ("", self.a.replace("mtd1:", "mtd2:"), self.a + "junk",
                     self.a.replace("bootloader", "romfile"), self.a.replace("bosa", "boot"),
                     self.b.replace("image0", "image1"), self.b.replace("00020000", "00040000"),
                     self.a.replace("02980000", "02200000"), self.a.replace("02980000", "02980001"),
                     self.a.replace("%08x" % root_size, "00000000"),
                     self.a.replace("%08x" % root_size, "04000000"),
                     "\n".join(self.a.splitlines()[:-1])):
            with self.subTest(text=text[:50]), self.assertRaises(ValueError):
                classify(text)

    def test_intersection(self):
        self.assertEqual(Region(1, 8).overlap(Region(2, 2)), 2)
        self.assertEqual(Region(5, 2).overlap(Region(4, 2)), 1)
        self.assertEqual(Region(0, 2).overlap(Region(2, 3)), 0)
        self.assertEqual(Region(8, 2).overlap(Region(2, 3)), 0)
