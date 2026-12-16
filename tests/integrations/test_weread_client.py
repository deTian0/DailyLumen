"""微信读书薄客户端单测（全 mock，不触网）。"""
from __future__ import annotations

import json
import unittest

from review_tool.integrations.weread import Client, CredError, WeReadError, load_api_key


class _Resp:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestWeReadClient(unittest.TestCase):
    def test_load_api_key_missing(self):
        with self.assertRaises(CredError):
            load_api_key(env={}, settings=type("S", (), {"weread_api_key": ""})())

    def test_call_flat_body_and_skill_version(self):
        seen = {}

        def opener(req, timeout=0):
            seen["url"] = req.full_url
            seen["body"] = json.loads(req.data.decode("utf-8"))
            return _Resp({"errcode": 0, "books": []})

        c = Client("wrk-test", opener=opener, skill_version="1.0.6")
        out = c.shelf_sync()
        self.assertEqual(out.get("books"), [])
        self.assertEqual(seen["body"]["api_name"], "/shelf/sync")
        self.assertEqual(seen["body"]["skill_version"], "1.0.6")
        self.assertNotIn("params", seen["body"])

    def test_errcode_raises(self):
        def opener(req, timeout=0):
            return _Resp({"errcode": 1001, "errmsg": "bad"})

        c = Client("wrk-test", opener=opener)
        with self.assertRaises(WeReadError):
            c.readdata_detail(mode="weekly")

    def test_notebooks_and_bookmarklist(self):
        seen = []

        def opener(req, timeout=0):
            body = json.loads(req.data.decode("utf-8"))
            seen.append(body)
            if body["api_name"] == "/user/notebooks":
                return _Resp(
                    {"errcode": 0, "books": [], "hasMore": 0, "lastSort": body.get("lastSort")}
                )
            if body["api_name"] == "/book/bookmarklist":
                return _Resp({"errcode": 0, "updated": [{"bookmarkId": "x"}]})
            return _Resp({"errcode": 0})

        c = Client("wrk-test", opener=opener)
        nb = c.notebooks(count=50, last_sort=99)
        self.assertEqual(nb.get("books"), [])
        self.assertEqual(seen[0]["api_name"], "/user/notebooks")
        self.assertEqual(seen[0]["count"], 50)
        self.assertEqual(seen[0]["lastSort"], 99)
        self.assertNotIn("params", seen[0])

        bl = c.bookmarklist("book-1")
        self.assertEqual(bl["updated"][0]["bookmarkId"], "x")
        self.assertEqual(seen[1]["bookId"], "book-1")


if __name__ == "__main__":
    unittest.main()
