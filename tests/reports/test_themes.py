"""P8.3: themes keyword/bucket frequency."""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.integrations.llm.base import LLMRequest, LLMResponse
from review_tool.integrations.llm.stub import StubLLMProvider
from review_tool.reports.themes import collect_themes, polish_themes_with_llm
from review_tool.storage.db import init_db


class TestThemes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        self.conn = init_db(self.db)
        rows = [
            ("2099-01-01", "今晚早睡，放下手机，屏幕太久。"),
            ("2099-01-02", "深度工作两小时，手机又刷短视频。"),
            ("2099-01-03", "训练跑步，脂肪偏高，饮食要注意。"),
            ("2099-01-04", "微信读书一章，学习积极心理学。"),
        ]
        for d, s in rows:
            self.conn.execute(
                "INSERT INTO daily_reviews(date, summary) VALUES (?, ?)",
                (d, s),
            )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_collect_buckets_and_keywords(self):
        data = collect_themes(self.conn, days=10, end="2099-01-04", top_n=5)
        self.assertEqual(data["end"], "2099-01-04")
        self.assertEqual(data["docs"], 4)
        keys = {b["key"] for b in data["buckets"]}
        self.assertTrue({"phone", "sleep", "work", "diet", "learn", "exercise"} & keys)
        self.assertTrue(data["keywords"])
        self.assertIn("相关≠因果", data["note"])

    def test_window_math(self):
        data = collect_themes(self.conn, days=4, end="2099-01-04")
        self.assertEqual(data["start"], "2099-01-01")
        self.assertEqual(data["days"], 4)

    def test_polish_optional(self):
        data = collect_themes(self.conn, days=4, end="2099-01-04")
        self.assertIsNone(polish_themes_with_llm(data, provider=None))

        stub = StubLLMProvider(text="卡点：手机与睡眠。")
        text = polish_themes_with_llm(data, provider=stub)
        self.assertEqual(text, "卡点：手机与睡眠。")
        self.assertEqual(stub.calls, ["complete"])

    def test_polish_tolerates_provider_error(self):
        data = collect_themes(self.conn, days=4, end="2099-01-04")

        def boom(req: LLMRequest, *, redact: bool) -> LLMResponse:
            raise RuntimeError("offline")

        stub = StubLLMProvider(complete_fn=boom)
        self.assertIsNone(polish_themes_with_llm(data, provider=stub))


if __name__ == "__main__":
    unittest.main()
