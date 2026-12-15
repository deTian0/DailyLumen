"""P8.2: FTS search side DB."""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.storage.db import open_search_db
from review_tool.storage import search_index as si


class TestSearchIndex(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "search.db")
        self.conn = open_search_db(self.path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_upsert_and_search(self):
        si.upsert_docs(self.conn, [
            {
                "date": "2099-09-01",
                "path": "x.md",
                "title": "复盘",
                "body": "今天深度工作两小时，手机屏幕偏高。",
            },
        ])
        self.conn.commit()
        hits = si.search(self.conn, "深度工作")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["date"], "2099-09-01")

    def test_date_filter(self):
        si.upsert_docs(self.conn, [
            {"date": "2099-01-01", "path": "a", "title": "a", "body": "alpha token"},
            {"date": "2099-02-01", "path": "b", "title": "b", "body": "alpha token"},
        ])
        self.conn.commit()
        hits = si.search(self.conn, "alpha", date_from="2099-02-01", date_to="2099-02-28")
        self.assertEqual([h["date"] for h in hits], ["2099-02-01"])


if __name__ == "__main__":
    unittest.main()
