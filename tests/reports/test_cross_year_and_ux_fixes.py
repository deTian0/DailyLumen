"""跨年 ISO 周（2026-W53 → 2027-W01）、day-help 训练日读取与 steward long_run 回归测试。"""
from __future__ import annotations

import datetime
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from review_tool.reports import analyze, day_help, steward, week_done
from review_tool.storage.db import init_db, upsert


class TestCrossYearIsoWeek(unittest.TestCase):
    def test_prev_data_week_and_ordering_across_2026_to_2027(self):
        conn = init_db(":memory:")
        try:
            # 2026-12-31 属 2026-W53；2027-01-05 属 2027-W01
            upsert(conn, {
                "date": "2026-12-31", "iso_week": 53, "month": 202612,
                "health_score": 7, "work_score": 7, "learn_score": 6, "life_score": 7,
                "system_score": 6.75,
            })
            upsert(conn, {
                "date": "2027-01-05", "iso_week": 1, "month": 202701,
                "health_score": 8, "work_score": 7, "learn_score": 7, "life_score": 8,
                "system_score": 7.50,
            })
            conn.commit()
            # 2027-W01 的上一有数据周必须是 53，而不是 None
            self.assertEqual(analyze._prev_data_week(conn, 1), 53)
            hl = analyze.week_highlights(conn, 1)
            self.assertEqual(hl["prev_week"], 53)
            # report_week 应按时间顺序：W53 在 W1 之前
            weeks = analyze.report_week(conn, as_json=True)
            titles = [w["title"] for w in weeks]
            self.assertEqual(titles, ["ISO 周 53", "ISO 周 1"])
        finally:
            conn.close()

    def test_week_done_bounds_rolls_back_year_in_january(self):
        # 2027-01-05 查 W52 应落 2026-W52，而不是未来 2027-W52
        start, end = week_done._iso_week_bounds(52, today=datetime.date(2027, 1, 5))
        self.assertEqual(start, "2026-12-21")
        self.assertEqual(end, "2026-12-27")
        # 2027-01-05 查 W53（2027 年本身只有 52 周）应落 2026-W53
        s53, e53 = week_done._iso_week_bounds(53, today=datetime.date(2027, 1, 5))
        self.assertEqual(s53, "2026-12-28")
        self.assertEqual(e53, "2027-01-03")


class TestDayHelpReadsTrainingMd(unittest.TestCase):
    def test_training_day_md_triggers_keepstrong_hint(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, "复盘", "2026-12")
            os.makedirs(sub)
            with open(os.path.join(sub, "2026-12-14.md"), "w", encoding="utf-8") as f:
                f.write("```data\n日期: 2026-12-14\n训练日: 是\n```\n")
            buf = io.StringIO()
            with mock.patch.object(day_help, "INPUT_DIR", d), redirect_stdout(buf):
                rc = day_help.main(["2026-12-14", "--mode", "workbuddy"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("keepstrong --date 2026-12-14 --write", out)


class TestStewardMorningLongRun(unittest.TestCase):
    def test_collect_morning_preserves_long_run_flag(self):
        conn = init_db(":memory:")
        try:
            fake_fuse = {
                "as_of": "2026-12-14",
                "absolute": [{"label": "学习", "run": 16, "since": "2026-11-28", "long_run": True}],
                "relative": [],
            }
            with mock.patch.object(steward.fuse, "find_fuses", return_value=fake_fuse):
                data = steward.collect_morning(conn, as_of="2026-12-14")
            self.assertTrue(data["fuse"]["absolute"][0]["long_run"])
            rendered = steward.render_morning(data)
            self.assertIn("长期低位", rendered)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
