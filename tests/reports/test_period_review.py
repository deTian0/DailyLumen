"""C5: 季度/年度离线静态 HTML 回顾快照测试（单文件、无外链）。"""
from __future__ import annotations

import datetime
import unittest

from review_tool.reports.period_review import (
    _quarter_months,
    collect_period,
    render_offline_html,
)
from review_tool.storage.db import init_db, upsert


class TestPeriodReview(unittest.TestCase):
    def test_quarter_months_and_offline_html_no_external_links(self):
        self.assertEqual(_quarter_months("2026Q4"), (2026, 4, (202610, 202611, 202612)))

        conn = init_db(":memory:")
        try:
            base = datetime.date(2026, 10, 1)
            for i in range(10):
                dt = base + datetime.timedelta(days=i)
                learn = 5 if i < 5 else 8
                upsert(conn, {
                    "date": dt.isoformat(),
                    "iso_week": dt.isocalendar()[1],
                    "month": 202610,
                    "health_score": 7,
                    "work_score": 7,
                    "learn_score": learn,
                    "life_score": 7,
                    "system_score": round((21 + learn) / 4, 2),
                })
            conn.commit()

            data = collect_period(conn, title="2026 Q4 季度回顾", where="month IN (?,?,?)", params=(202610, 202611, 202612))
            self.assertIsNotNone(data)
            assert data is not None
            self.assertEqual(data["longest_streak"], 10)
            self.assertEqual(data["top_improvement"]["label"], "学习")
            self.assertGreater(data["top_improvement"]["delta"], 0)

            page = render_offline_html(data)
            self.assertIn("<!doctype html>", page)
            self.assertIn("2026 Q4 季度回顾", page)
            self.assertIn("10 天", page)
            # 严禁任何外链
            self.assertNotIn("http://", page)
            self.assertNotIn("https://", page)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
