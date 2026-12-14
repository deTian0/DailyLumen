"""P1.3: app_usage_repo replace / partial 不覆盖完整 / 聚合。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.storage.app_usage_repo import load_app_usage, range_summary, replace_app_usage
from review_tool.storage.db import init_db


class TestAppUsageRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        self.conn = init_db(self.db)

    def tearDown(self):
        self.conn.close()

    def test_replace_and_load(self):
        res = replace_app_usage(
            self.conn,
            "2026-12-11",
            [
                {"app_name": "微信", "minutes": 173, "category": "社交"},
                {"app_name": "王者荣耀", "minutes": 120, "category": "游戏"},
            ],
            "screenshot",
        )
        self.conn.commit()
        self.assertEqual(res["inserted"], 2)
        rows = load_app_usage(self.conn, date="2026-12-11")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["app_name"], "微信")

    def test_partial_does_not_overwrite_complete(self):
        replace_app_usage(
            self.conn,
            "2026-12-11",
            [{"app_name": "微信", "minutes": 173, "category": "社交", "is_partial": False}],
            "screenshot",
        )
        self.conn.commit()
        res = replace_app_usage(
            self.conn,
            "2026-12-11",
            [{"app_name": "微信", "minutes": 10, "is_partial": True}],
            "screenshot",
        )
        self.conn.commit()
        self.assertEqual(res["skipped"], 1)
        self.assertEqual(res["inserted"], 0)
        rows = load_app_usage(self.conn, date="2026-12-11")
        self.assertEqual(rows[0]["minutes"], 173)

    def test_complete_can_overwrite_partial(self):
        replace_app_usage(
            self.conn,
            "2026-12-11",
            [{"app_name": "微信", "minutes": 10, "is_partial": True}],
            "screenshot",
        )
        replace_app_usage(
            self.conn,
            "2026-12-11",
            [{"app_name": "微信", "minutes": 100, "is_partial": False}],
            "screenshot",
        )
        self.conn.commit()
        rows = load_app_usage(self.conn, date="2026-12-11")
        self.assertEqual(rows[0]["minutes"], 100)
        self.assertEqual(rows[0]["is_partial"], 0)

    def test_range_summary_by_category(self):
        replace_app_usage(
            self.conn,
            "2026-12-10",
            [{"app_name": "微信", "minutes": 60, "category": "社交"}],
            "manual",
        )
        replace_app_usage(
            self.conn,
            "2026-12-11",
            [
                {"app_name": "微信", "minutes": 40, "category": "社交"},
                {"app_name": "B站", "minutes": 90, "category": "视频"},
            ],
            "manual",
        )
        self.conn.commit()
        summary = range_summary(self.conn, "2026-12-10", "2026-12-11", by="category")
        by = {r["key"]: r["minutes"] for r in summary}
        self.assertEqual(by["社交"], 100)
        self.assertEqual(by["视频"], 90)


if __name__ == "__main__":
    unittest.main()
