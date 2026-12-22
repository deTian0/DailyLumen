"""P4.8: data_completeness 近 14 天来源 / 缺失日。"""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, timedelta

from review_tool.core.records import Record, SourceKind
from review_tool.reports.data_completeness import (
    assess_data_completeness,
    window_days,
)
from review_tool.reports.doctor import diagnose
from review_tool.reports.doctor import main as doctor_main
from review_tool.reports.doctor_render import render, summarize
from review_tool.storage.db import init_db
from review_tool.storage.source_repo import get_sources_range, upsert_sources


class TestWindow(unittest.TestCase):
    def test_window_inclusive(self):
        days = window_days("2026-12-14", days=14)
        self.assertEqual(len(days), 14)
        self.assertEqual(days[0], "2026-12-01")
        self.assertEqual(days[-1], "2026-12-14")


class TestDataCompleteness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        self.conn = init_db(self.db)
        self.end = "2099-01-14"
        self.start = "2099-01-01"

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _ins_review(self, day: str, **cols):
        cols_s = ", ".join(["date", *cols])
        placeholders = ", ".join("?" * (1 + len(cols)))
        self.conn.execute(
            f"INSERT INTO daily_reviews({cols_s}) VALUES ({placeholders})",
            (day, *cols.values()),
        )

    def test_missing_and_sources(self):
        # 窗口内只填两天睡眠；一天带来源
        self._ins_review("2099-01-10", sleep_h=7.0, phone_h=3.0)
        self._ins_review("2099-01-11", sleep_h=6.5)
        upsert_sources(
            self.conn,
            [
                Record(
                    date="2099-01-10",
                    field="sleep_h",
                    value=7.0,
                    unit="h",
                    source_kind=SourceKind.EXPORT_FILE,
                    source_name="hc",
                    confidence=0.9,
                ),
            ],
        )
        self.conn.commit()

        out = assess_data_completeness(self.conn, today=self.end, days=14)
        self.assertEqual(out["start"], self.start)
        self.assertEqual(out["end"], self.end)
        by = {m["field"]: m for m in out["metrics"]}
        self.assertIn("sleep_h", by)
        self.assertEqual(by["sleep_h"]["covered"], 2)
        self.assertEqual(by["sleep_h"]["missing_count"], 12)
        kinds = {
            p["date"]: p["source_kind"] for p in by["sleep_h"]["present_days"]
        }
        self.assertEqual(kinds["2099-01-10"], "export_file")
        self.assertIn("缺", out["brief_line"])

        rows = get_sources_range(
            self.conn, self.start, self.end, fields=("sleep_h",),
        )
        self.assertEqual(len(rows), 1)

    def test_full_cover_brief(self):
        for i in range(14):
            d = (date(2099, 1, 1) + timedelta(days=i)).isoformat()
            self._ins_review(d, sleep_h=7, phone_h=2, diet_kcal=1800, steps=8000)
        self.conn.commit()
        out = assess_data_completeness(self.conn, today=self.end, days=14)
        self.assertEqual(out["total_missing"], 0)
        self.assertIn("均已覆盖", out["brief_line"])

    def test_diagnose_and_summarize(self):
        self._ins_review("2099-01-10", sleep_h=7.0)
        self.conn.commit()
        # diagnose 会自己开库；给它同一路径
        result = diagnose(db_path=self.db, today=self.end)
        self.assertIn("data_completeness", result)
        self.assertIn("brief_line", result["data_completeness"])
        card = summarize(result)
        ids = [it["id"] for it in card["items"]]
        self.assertIn("data_completeness", ids)
        item = next(it for it in card["items"] if it["id"] == "data_completeness")
        self.assertFalse(item["affects_health"])

    def test_brief_cli_prints_line(self):
        self._ins_review("2099-01-10", sleep_h=7.0)
        self.conn.commit()
        import io
        import sys

        buf = io.StringIO()
        old = sys.stdout
        sys.stdout = buf
        try:
            # monkeypatch diagnose via today + db is hard; call assess path through main
            # Use env-less: patch diagnose in module
            from unittest import mock

            fake = diagnose(db_path=self.db, today=self.end)
            with mock.patch(
                "review_tool.reports.doctor.diagnose", return_value=fake,
            ):
                rc = doctor_main(["--brief"])
        finally:
            sys.stdout = old
        text = buf.getvalue()
        self.assertIn("数据完整性", text)
        self.assertIn(rc, (0, 1))

    def test_render_with_data_completeness_and_fuse_drift(self):
        """回归：data_completeness 循环变量不覆盖 marks 字典，fuse 相对基线漂移可正常渲染。"""
        self._ins_review("2099-01-10", sleep_h=7.0)
        self.conn.commit()
        result = diagnose(db_path=self.db, today=self.end)
        result["fuse"] = {
            "as_of": self.end,
            "threshold": 60,
            "absolute": [],
            "drift": [
                {
                    "label": "健康",
                    "baseline": 80.0,
                    "recent": 65.0,
                    "delta": -15.0,
                    "moved": True,
                },
                {
                    "label": "学习",
                    "baseline": 60.0,
                    "recent": 75.0,
                    "delta": 15.0,
                    "moved": True,
                },
            ],
        }
        rendered = render(result, encoding="utf-8")
        self.assertIn("[近14天客观指标来源]", rendered)
        self.assertIn("[相对基线]", rendered)
        self.assertIn("▼ -15.00", rendered)
        self.assertIn("▲ +15.00", rendered)


if __name__ == "__main__":
    unittest.main()
