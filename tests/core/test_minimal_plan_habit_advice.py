"""P7.4: minimal_plan + habit_advice 纯函数。"""
from __future__ import annotations

import unittest

from review_tool.core.habit_advice import advise_habits
from review_tool.core.minimal_plan import build_minimal_goals


class TestMinimalPlan(unittest.TestCase):
    def test_triggered_on_low_sleep(self):
        out = build_minimal_goals({"sleep_h": 5.0, "system_score": 8})
        self.assertTrue(out["triggered"])
        ids = [g["id"] for g in out["goals"]]
        self.assertIn("sleep_recover", ids)

    def test_quiet_when_ok(self):
        out = build_minimal_goals({"sleep_h": 7.5, "system_score": 7})
        self.assertFalse(out["triggered"])
        self.assertEqual(out["goals"], [])


class TestHabitAdvice(unittest.TestCase):
    def test_streak_gate(self):
        out = advise_habits([
            {"bucket": "phone", "label": "手机", "streak": 2},
            {"bucket": "sleep", "label": "睡眠", "streak": 4},
        ])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["habit_key"], "sleep")
        self.assertIn("放宽", out[0]["advice"])


if __name__ == "__main__":
    unittest.main()
