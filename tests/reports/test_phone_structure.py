"""P5.2: phone_structure 类别占比 / Top N / 相关门槛。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.reports.correlate import MIN_SAMPLES
from review_tool.reports.phone_structure import (
    collect_phone_structure,
    render_phone_structure_md,
)
from review_tool.storage.app_usage_repo import replace_app_usage
from review_tool.storage.db import init_db


class TestPhoneStructure(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        self.conn = init_db(self.db)
        # 两天数据
        replace_app_usage(
            self.conn, "2099-01-01",
            [
                {"app_name": "微信", "minutes": 60, "category": "社交", "is_partial": False},
                {"app_name": "抖音", "minutes": 40, "category": "视频", "is_partial": False},
            ],
            "screenshot",
        )
        replace_app_usage(
            self.conn, "2099-01-02",
            [
                {"app_name": "微信", "minutes": 30, "category": "社交", "is_partial": False},
                {"app_name": "微信读书", "minutes": 50, "category": "阅读", "is_partial": False},
            ],
            "screenshot",
        )
        self.conn.execute(
            "INSERT INTO daily_reviews(date, sleep_h, learn_h) VALUES (?, ?, ?), (?, ?, ?)",
            ("2099-01-01", 7.0, 1.5, "2099-01-02", 6.5, 0.5),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_share_and_top(self):
        data = collect_phone_structure(
            self.conn, "2099-01-01", "2099-01-02", top_n=3,
        )
        self.assertEqual(data["total_minutes"], 180.0)
        cats = {c["category"]: c for c in data["categories"]}
        self.assertAlmostEqual(cats["社交"]["minutes"], 90.0)
        self.assertAlmostEqual(cats["社交"]["share_pct"], 50.0)
        self.assertEqual(data["top_apps"][0]["app_name"], "微信")
        # n=2 < MIN_SAMPLES → 不足
        self.assertFalse(data["correlate_sleep"]["sufficient"])
        self.assertEqual(data["correlate_sleep"]["min_samples"], MIN_SAMPLES)
        md = "\n".join(render_phone_structure_md(data))
        self.assertIn("类别占比", md)
        self.assertIn("样本不足", md)
        # P5.4：阅读类对照 learn_h，不改评分
        rv = data["reading_vs_learn"]
        self.assertEqual(rv["reading_category_minutes"], 50.0)
        self.assertEqual(rv["learn_h_sum"], 2.0)
        self.assertIsNone(rv["weread_daily_minutes"])
        self.assertIn("不改评分", rv["note"])
        self.assertIn("阅读类 vs 学习投入", md)
        self.assertFalse(data["is_partial"])
        self.assertIsNone(data["caveat"])

    def test_partial_no_share_pct(self):
        """partial 明细只出相对排序与趋势，不出总屏占比。"""
        replace_app_usage(
            self.conn, "2099-01-03",
            [
                {"app_name": "抖音", "minutes": 297, "category": "视频", "is_partial": True},
                {"app_name": "微信", "minutes": 134, "category": "社交", "is_partial": True},
            ],
            "screenshot",
        )
        self.conn.commit()
        data = collect_phone_structure(self.conn, "2099-01-01", "2099-01-03", top_n=5)
        self.assertTrue(data["is_partial"])
        self.assertIn("相对排序", data["caveat"])
        self.assertIn("相对趋势", data["correlate_sleep"]["disclaimer"])
        md = "\n".join(render_phone_structure_md(data))
        self.assertIn("类别相对排序（非总屏占比）", md)
        self.assertNotIn("类别占比", md)
        self.assertNotIn("%", md)
        self.assertIn("不代表当日屏幕总量拆分", md)


if __name__ == "__main__":
    unittest.main()
