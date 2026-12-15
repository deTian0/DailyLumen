"""P8.1: missing_fields 纯函数。"""
from __future__ import annotations

import unittest

from review_tool.core.missing_fields import build_missing_prompts


class TestMissingFields(unittest.TestCase):
    def test_today_priority(self):
        comp = {
            "end": "2099-01-14",
            "cta": "#/reports?tab=ctx",
            "metrics": [
                {"field": "sleep_h", "label": "睡眠", "missing_days": ["2099-01-01"], "missing_count": 1},
                {"field": "phone_h", "label": "屏幕", "missing_days": ["2099-01-14", "2099-01-13"], "missing_count": 2},
            ],
        }
        out = build_missing_prompts(comp, focus_day="2099-01-14")
        self.assertEqual(out[0]["field"], "phone_h")
        self.assertTrue(out[0]["today_missing"])
        self.assertIn("今天还缺", out[0]["prompt"])

    def test_empty_when_covered(self):
        self.assertEqual(build_missing_prompts({"metrics": [{"field": "sleep_h", "missing_days": []}]}), [])


if __name__ == "__main__":
    unittest.main()
