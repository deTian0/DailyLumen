"""P7.3: week_experiments 草稿段。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.reports.week_experiments import (
    collect_week_experiments,
    render_week_experiments_md,
)
from review_tool.storage.db import init_db
from review_tool.storage.experiments_repo import confirm_activate, insert_proposed


class TestWeekExperiments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        self.conn = init_db(self.db)
        # 前后窗口数据供 evaluate（1/1–2/13）
        from datetime import date, timedelta

        start = date(2099, 1, 1)
        for i in range(44):
            d = (start + timedelta(days=i)).isoformat()
            sleep = 6.0 if i < 21 else 7.2
            self.conn.execute(
                "INSERT INTO daily_reviews(date, sleep_h) VALUES (?, ?)",
                (d, sleep),
            )
        eid = insert_proposed(self.conn, {
            "title": "提高睡眠",
            "metric": "sleep_h",
            "target": 7.0,
            "direction": "up",
            "start_date": "2099-01-22",
            "end_date": "2099-02-11",
        })
        confirm_activate(self.conn, eid)
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_collect_and_render(self):
        data = collect_week_experiments(
            self.conn, week_start="2099-02-03", week_end="2099-02-09",
        )
        self.assertIn("proposals", data)
        self.assertTrue(data["evaluations"])
        self.assertIn(data["evaluations"][0]["evaluation"]["outcome"],
                      {"有效", "无明显变化", "数据不足"})
        md = "\n".join(render_week_experiments_md(data))
        self.assertIn("行为实验（待确认）", md)
        self.assertIn("不会自动生效", md)


if __name__ == "__main__":
    unittest.main()
