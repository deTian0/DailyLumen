"""A5: reports/day_close.py 的 I/O 装配与红绿灯建议分支测试。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.reports import day_close
from review_tool.storage.db import init_db, upsert


class TestDayCloseIO(unittest.TestCase):
    def test_parse_data_filled_and_inbox_pending(self):
        self.assertEqual(day_close._parse_data_filled(""), [])
        md = "```data\n# comment\n睡眠时长_h: 7.5\n饮食热量_kcal：1600\n空字段:\n```\n"
        self.assertEqual(day_close._parse_data_filled(md), ["睡眠时长_h", "饮食热量_kcal"])

        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(day_close._inbox_pending_for_day("2026-12-31", input_dir=tmp))
            inbox = os.path.join(tmp, "收件箱")
            os.makedirs(os.path.join(inbox, "已处理"))
            with open(os.path.join(inbox, "README.md"), "w", encoding="utf-8") as f:
                f.write("readme")
            with open(os.path.join(inbox, ".hidden-2026-12-31.png"), "w", encoding="utf-8") as f:
                f.write("x")
            self.assertFalse(day_close._inbox_pending_for_day("2026-12-31", input_dir=tmp))
            with open(os.path.join(inbox, "饮食-2026-12-31.png"), "w", encoding="utf-8") as f:
                f.write("x")
            self.assertTrue(day_close._inbox_pending_for_day("2026-12-31", input_dir=tmp))

    def test_assess_day_ready_all_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "r.db")
            conn = init_db(db)
            try:
                md_path = os.path.join(tmp, "2026-12-31.md")
                st0 = day_close.assess_day_ready(
                    "2026-12-31", md_path=md_path, input_dir=tmp, conn=conn
                )
                self.assertFalse(st0["md_exists"])
                self.assertFalse(st0["ingested"])

                with open(md_path, "w", encoding="utf-8") as f:
                    f.write("```data\n睡眠时长_h: 7.5\n饮食热量_kcal: 1600\n手机屏幕_h: 4.0\n```\n")
                upsert(conn, {"date": "2026-12-31", "sleep_h": 7.5})
                conn.commit()
                st1 = day_close.assess_day_ready(
                    "2026-12-31", md_path=md_path, input_dir=tmp, conn=conn
                )
                self.assertTrue(st1["md_exists"])
                self.assertTrue(st1["ingested"])
                self.assertIn("睡眠时长_h", st1["filled"])
            finally:
                conn.close()

    def test_suggest_next_command_all_branches(self):
        c1 = day_close.suggest_next_command({"day": "2026-12-31", "md_exists": False, "training_day": False})
        self.assertIn("2026-12-31", c1)

        c2 = day_close.suggest_next_command({"day": "2026-12-31", "md_exists": True, "pending_draft": True})
        self.assertIn("llm-finalize 2026-12-31 --write", c2)

        c3 = day_close.suggest_next_command(
            {"day": "2026-12-31", "md_exists": True, "missing_focus": ["睡眠时长_h"]},
            mode="deepseek",
        )
        self.assertIn("llm-vision", c3)

        c4 = day_close.suggest_next_command(
            {"day": "2026-12-31", "md_exists": True, "missing_focus": ["睡眠时长_h"]},
            mode="workbuddy",
        )
        self.assertIn("宿主补关注字段", c4)

        c5 = day_close.suggest_next_command(
            {"day": "2026-12-31", "md_exists": True, "ingested": False, "md_path": "/tmp/2026-12-31.md"}
        )
        self.assertIn("ingest /tmp/2026-12-31.md", c5)

        c6 = day_close.suggest_next_command(
            {"day": "2026-12-31", "md_exists": True, "ingested": True, "inbox_pending": True}
        )
        self.assertIn("inbox-archive", c6)

        c7 = day_close.suggest_next_command(
            {"day": "2026-12-31", "md_exists": True, "ingested": True, "inbox_pending": False}
        )
        self.assertIn("一日三步已齐", c7)

    def test_close_summaries(self):
        s1 = day_close.close_summary_for_llm_day({
            "day": "2026-12-31",
            "written": False,
            "vision": {
                "images": ["a.png"],
                "classification": {"filled": ["睡眠时长_h"], "optional_missing": ["体脂率"]},
            },
        })
        self.assertIn("睡眠时长_h", s1)
        self.assertIn("体脂率（可选）", s1)
        self.assertIn("llm-day", s1)

        s2 = day_close.close_summary_for_llm_day({
            "day": "2026-12-31",
            "written": True,
            "review": {"written": True},
            "vision": {"classification": {"filled": [], "missing": ["饮食热量_kcal"]}},
        })
        self.assertIn("llm-finalize 2026-12-31 --write", s2)

        summary, ready_line = day_close.close_summary_for_doctor({
            "rows": 10,
            "latest_date": "2026-12-31",
            "llm": {"mode": "workbuddy"},
            "not_ingested": ["2026-12-31.md"],
            "inbox_pending": ["a.png"],
            "day_ready": {
                "day": "2026-12-31",
                "level": "yellow",
                "label": "待收工",
                "md_exists": True,
                "pending_draft": True,
                "missing_focus": ["睡眠时长_h"],
                "ingested": False,
                "inbox_pending": True,
            },
        })
        self.assertIn("未入库 1 天", summary)
        self.assertIn("今日未定稿", summary)
        self.assertTrue(len(ready_line) > 0)


if __name__ == "__main__":
    unittest.main()
