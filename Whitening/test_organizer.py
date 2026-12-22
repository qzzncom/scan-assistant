from pathlib import Path
import tempfile
import unittest

import cv2 as cv
import numpy as np

from organize_core import (
    chapters,
    folio,
    quality,
    sequence,
    wrong_regions,
    save,
    identity,
)
from organize_export import tables, math_safe
from organizer import run


def line(t, x, y, width=100):
    return dict(t=t, x=x, y=y, r=x + width, b=y + 32, c=0.99)


class Organization(unittest.TestCase):
    def test_page_gaps_and_repeats(self):
        pages = [dict(number=n, issues=[]) for n in (14, 16, 16, 12, None, 14)]
        sequence(pages)
        self.assertIn("漏页 15", pages[1]["issues"][0])
        self.assertIn("重复", pages[2]["issues"][0])
        self.assertIn("倒置", pages[3]["issues"][0])
        self.assertNotIn("漏页", "".join(pages[5]["issues"]))

    def test_toc_uses_printed_numbers_and_preserves_frontmatter(self):
        data = [
            {
                "number": None,
                "h": 1000,
                "lines": [
                    line("目录", 40, 60),
                    line("绪论......12", 40, 150),
                    line("第二章......17", 40, 210),
                ],
            },
            {"number": 12, "h": 1000, "lines": []},
            {"number": 17, "h": 1000, "lines": []},
        ]
        self.assertEqual(chapters(data), [(0, "前置页"), (1, "绪论"), (2, "第二章")])
        self.assertEqual(
            folio([line("32", 60, 450), line("第12页共30页", 60, 945)], 800, 1000), 12
        )

    def test_marked_and_manual(self):
        sheet = np.full((1300, 900, 3), 255, np.uint8)
        cv.line(sheet, (610, 370), (684, 432), (0, 0, 255), 9)
        cv.line(sheet, (610, 432), (684, 370), (0, 0, 255), 9)
        cv.line(sheet, (620, 860), (650, 900), (0, 0, 255), 9)
        cv.line(sheet, (650, 900), (710, 810), (0, 0, 255), 9)
        lines = [line("1.计算相邻的角", 50, 220), line("2.解方程", 50, 720)]
        self.assertEqual([r["question"] for r in wrong_regions(sheet, lines)], [1])
        gray = cv.cvtColor(cv.cvtColor(sheet, cv.COLOR_BGR2GRAY), cv.COLOR_GRAY2BGR)
        self.assertEqual([r["question"] for r in wrong_regions(gray, lines)], [1])
        self.assertEqual(
            [r["topic"] for r in wrong_regions(sheet, lines, 2)],
            ["角与几何", "方程与不等式"],
        )

    def test_no_student_guess(self):
        self.assertEqual(
            identity([line("班级:六年级一班 姓名: 科目:数学", 0, 60)], 1400)["name"], ""
        )
        self.assertEqual(
            identity([line("班级:六年级一班 姓名:王明 科目:数学", 0, 60)], 1400)[
                "name"
            ],
            "王明",
        )

    def test_quality(self):
        page = np.full((1200, 850, 3), 255, np.uint8)
        issues = quality(page, [])["issues"]
        self.assertTrue(any("过曝" in f for f in issues))
        for i in range(12):
            cv.putText(
                page,
                "Sample scan testing",
                (110, 100 + i * 78),
                cv.FONT_HERSHEY_SIMPLEX,
                1.4,
                (0, 0, 0),
                3,
            )
        blur = cv.GaussianBlur(page, (33, 33), 6)
        self.assertIn("疑似模糊", quality(blur, [])["issues"])
        page[420:640, :165] = [88, 134, 195]
        flags = " ".join(quality(page, [line("正文", 1, 40)])["issues"])
        self.assertIn("遮挡", flags)
        self.assertIn("裁切", flags)

    def test_untrusted_text(self):
        self.assertFalse(math_safe(r"\input{file}"))
        self.assertTrue(math_safe(r"\frac{a}{b}"))

    def test_cells(self):
        sheet = np.full((600, 800, 3), 255, np.uint8)
        for x in (100, 300, 500):
            cv.line(sheet, (x, 100), (x, 400), (0, 0, 0), 3)
        for y in (100, 250, 400):
            cv.line(sheet, (100, y), (500, y), (0, 0, 0), 3)
        grids = tables(sheet, [line("a", 130, 150), line("b", 325, 320)])
        self.assertEqual(grids, [[["a", ""], ["", "b"]]])

    def test_archive_preserves_png_bytes_and_type(self):
        from organize_export import archive

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "001.png"
            save(src, np.full((120, 120, 3), 215, np.uint8))
            archive(root, [dict(file=str(src), name="", group="", subject="")])
            copies = list((root / "试卷归档").rglob("*.png"))
            self.assertEqual(len(copies), 1)
            self.assertEqual(copies[0].read_bytes(), src.read_bytes())

    def test_tune_never_replaces_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "page.jpg"
            save(path, np.full((500, 400, 3), 221, np.uint8))
            raw = path.read_bytes()
            job = {"task": "tune", "files": [str(path)]}
            out = run(job)
            self.assertEqual(
                len(list(Path(out["report"]).parent.glob("净白对比/*.jpg"))), 9
            )
            self.assertNotEqual(run(job)["report"], out["report"])
            self.assertEqual(raw, path.read_bytes())
