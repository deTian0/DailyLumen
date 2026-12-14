"""D2: 一句话快速录入解析与预览确认测试（含歧义与缺字段）。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.core.quick_entry import parse_quick_entry
from review_tool.pipeline.quick_entry import apply_quick_entry, preview_quick_entry


class TestQuickEntry(unittest.TestCase):
    def test_parses_standard_sentence_and_estimates_run(self):
        r = parse_quick_entry("今天跑了5公里，睡了7.5小时，屏幕4小时，吃了1620大卡，23:15入睡")
        f = r["fields"]
        self.assertEqual(f["睡眠时长_h"], 7.5)
        self.assertEqual(f["手机屏幕_h"], 4.0)
        self.assertEqual(f["饮食热量_kcal"], 1620)
        self.assertEqual(f["入睡时间"], "23:15")
        self.assertEqual(f["运动时长_min"], 32)
        self.assertEqual(f["训练日"], "是")
        self.assertTrue(r["ambiguous"])

    def test_ambiguous_multiple_numbers_and_missing_fields(self):
        r_empty = parse_quick_entry("今天心情不错")
        self.assertEqual(r_empty["fields"], {})
        self.assertTrue(any("未能识别" in w for w in r_empty["warnings"]))

        r_dup = parse_quick_entry("睡眠6.5小时，实际睡了7.5小时")
        self.assertTrue(r_dup["ambiguous"])
        self.assertTrue(any("多处数值" in w for w in r_dup["warnings"]))

    def test_preview_does_not_write_until_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = os.path.join(tmp, "2026-12-14.md")
            with open(md, "w", encoding="utf-8") as f:
                f.write("# 每日复盘 · 2026-12-14\n\n```data\n睡眠时长_h:\n```\n")

            prev = preview_quick_entry("睡了7.5小时", "2026-12-14", md_path=md)
            self.assertTrue(prev["changed"])
            self.assertEqual(prev["fields"]["睡眠时长_h"], 7.5)
            # 预览后文件未修改
            with open(md, encoding="utf-8") as f:
                self.assertNotIn("7.5", f.read())

            # 确认后才写入
            res = apply_quick_entry("睡了7.5小时", "2026-12-14", md_path=md)
            self.assertTrue(res["written"])
            with open(md, encoding="utf-8") as f:
                self.assertIn("7.5", f.read())


if __name__ == "__main__":
    unittest.main()
