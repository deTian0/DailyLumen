"""P5.3: /api/phone-structure."""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.api import queries as q
from review_tool.storage.app_usage_repo import replace_app_usage
from review_tool.storage.db import init_db


class TestPhoneStructureApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        self.conn = init_db(self.db)
        replace_app_usage(
            self.conn, "2099-02-01",
            [{"app_name": "微信", "minutes": 20, "category": "社交"}],
            "screenshot",
        )
        self.conn.execute(
            "INSERT INTO daily_reviews(date, sleep_h) VALUES (?, ?)",
            ("2099-02-01", 7.0),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_query(self):
        out = q.phone_structure(self.conn, days=14, end="2099-02-01")
        self.assertEqual(out["end"], "2099-02-01")
        self.assertTrue(out["categories"])


if __name__ == "__main__":
    unittest.main()
