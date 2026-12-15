"""P7.4: experiment_adopt / minimal_plan_adopt 写操作。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.api.writes.base import TokenStore, confirm
from review_tool.api.writes.experiments import (
    plan_experiment_adopt,
    plan_minimal_plan_adopt,
)
from review_tool.storage.db import init_db
from review_tool.storage.experiments_repo import list_experiments


class TestExperimentWrites(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        init_db(self.db).close()
        self.tokens = TokenStore()

    def tearDown(self):
        self.tmp.cleanup()

    def test_adopt_and_activate(self):
        plan = plan_experiment_adopt(
            self.tokens,
            {"title": "少刷手机", "metric": "phone_h", "direction": "down", "target": 3},
            activate=True,
            day="2099-07-01",
        )
        out = confirm(self.tokens, plan["token"], db_path=self.db)
        self.assertEqual(out["result"]["status"], "active")
        from review_tool.storage.db import get_conn

        conn = get_conn(self.db)
        try:
            rows = list_experiments(conn, status="active")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["metric"], "phone_h")
        finally:
            conn.close()

    def test_minimal_plan(self):
        plan = plan_minimal_plan_adopt(
            self.tokens,
            [{"id": "sleep_recover", "title": "早睡", "why": "x"}],
            day="2099-07-02",
            reasons=["睡眠低"],
        )
        out = confirm(self.tokens, plan["token"])
        self.assertTrue(out["result"]["adopted"])


if __name__ == "__main__":
    unittest.main()
