"""P7.1: experiments recommend / evaluate 纯函数。"""
from __future__ import annotations

import unittest

from review_tool.core.experiments import (
    EXPERIMENT_MAX_ACTIVE,
    evaluate,
    recommend,
)


class TestRecommend(unittest.TestCase):
    def test_cap_and_dedupe(self):
        signals = {
            "anomalies": [
                {"metric": "sleep_h", "direction": "low", "label": "睡眠", "z": -2.5, "mean": 6.0},
                {"metric": "phone_h", "direction": "high", "label": "屏幕", "z": 2.2, "mean": 5.0},
                {"metric": "deepwork_h", "direction": "low", "label": "深工", "z": -2.1, "mean": 1.0},
                {"metric": "learn_h", "direction": "low", "label": "学习", "z": -2.0, "mean": 0.5},
            ],
        }
        out = recommend(signals)
        self.assertLessEqual(len(out), EXPERIMENT_MAX_ACTIVE)
        self.assertEqual(len(out), 3)
        metrics = [p["metric"] for p in out]
        self.assertEqual(len(set(metrics)), 3)
        self.assertEqual(out[0]["direction"], "up")
        self.assertEqual(out[1]["direction"], "down")

    def test_history_skips_active_metric(self):
        signals = {
            "anomalies": [
                {"metric": "sleep_h", "direction": "low", "z": -2.5, "mean": 6.0},
                {"metric": "phone_h", "direction": "high", "z": 2.2, "mean": 5.0},
            ],
        }
        hist = [{"metric": "sleep_h", "status": "active"}]
        out = recommend(signals, hist)
        self.assertEqual([p["metric"] for p in out], ["phone_h"])

    def test_suppress_when_completeness_bad(self):
        signals = {
            "anomalies": [
                {"metric": "sleep_h", "direction": "low", "z": -3, "mean": 5},
            ],
            "data_completeness": {"total_missing": 40},
        }
        self.assertEqual(recommend(signals), [])

    def test_promise_miss_and_correlate(self):
        signals = {
            "promise_miss_streaks": [{"bucket": "sleep", "streak": 3}],
            "correlate": [
                {"left": "phone_h", "right": "sleep_h", "r": -0.4, "sufficient": True},
            ],
        }
        out = recommend(signals)
        sources = {p["source"] for p in out}
        self.assertIn("promise_miss", sources)
        self.assertIn("correlate", sources)


class TestEvaluate(unittest.TestCase):
    def test_insufficient_samples(self):
        before = [6.0] * 10
        after = [7.0] * 10
        r = evaluate(before, after, direction="up", min_days=21)
        self.assertEqual(r["outcome"], "数据不足")
        self.assertIsNone(r["delta"])

    def test_effective_up(self):
        before = [6.0] * 21
        after = [7.0] * 21
        r = evaluate(before, after, direction="up", min_days=21)
        self.assertEqual(r["outcome"], "有效")
        self.assertGreater(r["delta"], 0)

    def test_no_change_and_opposite(self):
        before = [7.0] * 21
        after_flat = [7.01] * 21
        r1 = evaluate(before, after_flat, direction="up", min_days=21)
        self.assertEqual(r1["outcome"], "无明显变化")
        after_down = [6.0] * 21
        r2 = evaluate(before, after_down, direction="up", min_days=21)
        self.assertEqual(r2["outcome"], "无明显变化")
        self.assertLess(r2["delta"], 0)

    def test_down_and_reach(self):
        before = [5.0] * 21
        after = [3.0] * 21
        r = evaluate(before, after, direction="down", min_days=21)
        self.assertEqual(r["outcome"], "有效")
        # reach：after 达到 target
        r2 = evaluate(before, [4.0] * 21, direction="reach", target=3.5, min_days=21)
        self.assertEqual(r2["outcome"], "有效")
        r3 = evaluate(before, after, direction="reach", target=3.5, min_days=21)
        self.assertEqual(r3["outcome"], "无明显变化")


if __name__ == "__main__":
    unittest.main()
