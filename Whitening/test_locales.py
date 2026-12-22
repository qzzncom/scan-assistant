"""Check all templates used by Rust, Swift, the bundle and the image workers."""

import json
import re
import unittest
from pathlib import Path
from string import Formatter

ROOT = Path(__file__).resolve().parents[1]


class LocalizationTests(unittest.TestCase):
    def test_template_coverage(self):
        keys = {
            "高拍扫描助手",
            "需要使用高拍仪或摄像头拍摄文件。",
            "分章",
            "错题集",
            "试卷归档",
            "可编辑文档",
            "净白对比",
            "识别明细.json",
        }
        for pattern in [
            "src/**/*.rs",
            "Sources/*.swift",
            "desktop/*.rs",
            "Whitening/*.py",
        ]:
            for file in ROOT.glob(pattern):
                if file.name.startswith("test"):
                    continue
                text = file.read_text(encoding="utf8")
                keys.update(
                    re.findall(r"""\b(?:L|tr|trf!)\(\s*["']([^"'\n]+)["']""", text)
                )

        def fields(template):
            return sorted(
                field
                for _, field, _, _ in Formatter().parse(template)
                if field is not None
            )

        for language in ("en", "zh-Hant", "ja", "ko", "fr", "es", "de"):
            data = json.loads(
                (ROOT / "Locales" / f"{language}.json").read_text(encoding="utf8")
            )
            self.assertEqual(keys, set(data), language)
            for key, text in data.items():
                self.assertTrue(text.strip(), (language, key))
                self.assertEqual(fields(key), fields(text), (language, key))
                for token in (
                    "include_image",
                    "scan_status",
                    "scan_status.organizer",
                    "scan_pause",
                    "task=mistakes",
                    "accepted",
                ):
                    if token in key:
                        self.assertIn(token, text, (language, key))
