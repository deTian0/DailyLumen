"""P3.2: vision_classify 用桩 provider。"""
from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError

from review_tool.integrations.llm.stub import StubLLMProvider
from review_tool.pipeline.vision_classify import ClassifyResult, classify_page


class TestVisionClassify(unittest.TestCase):
    def test_day_page(self):
        stub = StubLLMProvider(structured={"page_kind": "mi_sleep_day", "confidence": 0.92})
        r = classify_page(stub, ["img"])
        self.assertEqual(r.page_kind, "mi_sleep_day")
        self.assertTrue(r.is_day_page)
        self.assertFalse(r.should_reject)
        self.assertAlmostEqual(r.confidence, 0.92)

    def test_week_rejects(self):
        stub = StubLLMProvider(structured={"page_kind": "mi_sleep_week", "confidence": 0.8})
        r = classify_page(stub, [])
        self.assertTrue(r.should_reject)

    def test_unknown_and_alias(self):
        stub = StubLLMProvider(structured={"page_kind": "nope", "confidence": 1})
        r = classify_page(stub, [])
        self.assertEqual(r.page_kind, "unknown")
        self.assertTrue(r.should_reject)

        stub2 = StubLLMProvider(structured={"kind": "screen-apps", "confidence": "0.5"})
        r2 = classify_page(stub2, [])
        self.assertEqual(r2.page_kind, "screen_apps")
        self.assertTrue(r2.is_day_page)

    def test_result_frozen(self):
        r = ClassifyResult(page_kind="diet", confidence=1.0)
        with self.assertRaises(FrozenInstanceError):
            r.page_kind = "x"  # type: ignore[misc]


if __name__ == "__main__":
    unittest.main()
