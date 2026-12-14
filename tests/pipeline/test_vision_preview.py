"""P3.3: vision_preview 令牌 / 校验 / 冲突。"""
from __future__ import annotations

import time
import unittest

from review_tool.integrations.llm.stub import StubLLMProvider
from review_tool.pipeline import vision_preview as vp


class TestVisionPreview(unittest.TestCase):
    def setUp(self):
        vp.clear_preview_store()

    def tearDown(self):
        vp.clear_preview_store()

    def test_structured_sleep_ok(self):
        stub = StubLLMProvider()
        preview = vp.build_preview(
            stub,
            [],
            day="2026-12-02",
            kind="mi-sleep",
            structured={
                "日期": "2026年12月2日",
                "睡眠时长_h": "6小时4分钟",
                "入睡时间": "01:22",
                "深睡占比": "20%",
                "清醒次数": 2,
                "睡眠质量": 61,
            },
            total_sleep_alt=6.0667,
            legend_has_awake=True,
        )
        self.assertEqual(preview["page_kind"], "mi_sleep_day")
        self.assertEqual(preview["level"], "ok")
        self.assertTrue(preview["can_confirm"])
        token = preview["preview_token"]
        self.assertIsNotNone(vp.peek_preview(token))
        consumed = vp.consume_preview(token)
        self.assertIsNotNone(consumed)
        self.assertIsNone(vp.peek_preview(token))

    def test_week_page_reject(self):
        stub = StubLLMProvider(
            structured={"page_kind": "mi_sleep_week", "confidence": 0.9}
        )
        preview = vp.build_preview(stub, ["img"], day="2026-12-02")
        self.assertEqual(preview["level"], "reject")
        self.assertFalse(preview["can_confirm"])

    def test_conflict_keeps_existing_default(self):
        stub = StubLLMProvider()
        preview = vp.build_preview(
            stub,
            [],
            day="2026-12-11",
            kind="screen-day",
            structured={"date": "2026-12-11", "phone_h": 9.0},
            existing={"phone_h": 8.0},
            shot_hour=22,
        )
        self.assertTrue(preview["conflicts"])
        self.assertEqual(preview["conflicts"][0]["default"], "keep_existing")
        self.assertEqual(preview["conflicts"][0]["chosen_source"], "manual")

    def test_token_expiry(self):
        stub = StubLLMProvider()
        preview = vp.build_preview(
            stub,
            [],
            day="2026-12-02",
            kind="mi-sleep",
            structured={
                "日期": "2026-12-02",
                "睡眠时长_h": 6.5,
                "入睡时间": "23:00",
            },
            ttl_s=0.01,
        )
        token = preview["preview_token"]
        time.sleep(0.02)
        self.assertIsNone(vp.peek_preview(token))


if __name__ == "__main__":
    unittest.main()
