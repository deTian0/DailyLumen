"""C2: 承诺连续未兑现闭环提醒、目标缩小建议与忽略持久化测试。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.reports.doctor import diagnose
from review_tool.reports.doctor_render import render, summarize
from review_tool.reports.promise_alerts import (
    detect_promise_miss_streaks,
    dismiss_promise_alert,
    suggest_step_down,
)
from review_tool.storage.db import init_db, replace_promises, upsert


class TestPromiseAlerts(unittest.TestCase):
    def _seed_missed_learn(self, db: str, days: int) -> None:
        conn = init_db(db)
        try:
            # 构造 days 天写下「学习 60min」承诺，且次日 learn_h=0（未兑现）
            for i in range(1, days + 2):
                d = f"2026-10-{i:02d}"
                upsert(conn, {"date": d, "learn_h": 0.0, "sleep_h": 7.5})
            for i in range(1, days + 1):
                d = f"2026-10-{i:02d}"
                replace_promises(conn, d, {
                    "improvement": [{"text": "学习 60 分钟", "bucket": "learn"}],
                })
            conn.commit()
        finally:
            conn.close()

    def test_triggers_at_threshold_and_supports_dismiss(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "r.db")
            dis = os.path.join(tmp, "dismissed.json")
            self._seed_missed_learn(db, 3)

            conn = init_db(db)
            try:
                # 门槛 4 天时不触发
                self.assertEqual(detect_promise_miss_streaks(conn, threshold=4, dismiss_path=dis), [])

                # 门槛 3 天时触发并给出具体缩小方案
                alerts = detect_promise_miss_streaks(conn, threshold=3, dismiss_path=dis)
                self.assertEqual(len(alerts), 1)
                a = alerts[0]
                self.assertEqual(a["bucket"], "learn")
                self.assertEqual(a["streak"], 3)
                self.assertEqual(a["latest_missed"], "2026-10-03")
                self.assertIn("减半", a["suggestion"])

                # 忽略并记录后，不再弹出
                rec = dismiss_promise_alert("learn", last_missed_date="2026-10-03", reason="本周出差", path=dis)
                self.assertEqual(rec["bucket"], "learn")
                self.assertTrue(os.path.isfile(dis))
                self.assertEqual(detect_promise_miss_streaks(conn, threshold=3, dismiss_path=dis), [])

                # include_dismissed=True 仍可查询历史忽略项
                all_a = detect_promise_miss_streaks(conn, threshold=3, dismiss_path=dis, include_dismissed=True)
                self.assertEqual(len(all_a), 1)
                self.assertTrue(all_a[0]["dismissed"])
            finally:
                conn.close()

    def test_doctor_renders_and_summarizes_promise_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "r.db")
            self._seed_missed_learn(db, 3)
            res = diagnose(db_path=db, input_dir=tmp, today="2026-10-04")
            self.assertEqual(len(res["promise_miss_streaks"]), 1)
            txt = render(res)
            self.assertIn("承诺连续未兑现提醒", txt)
            self.assertIn("建议缩小目标", txt)
            card = summarize(res)
            ids = {it["id"]: it for it in card["items"]}
            self.assertIn("promise_miss_streaks", ids)
            self.assertEqual(ids["promise_miss_streaks"]["status"], "warn")

    def test_suggest_step_down_fallback(self):
        s = suggest_step_down("custom_bucket", "自定义")
        self.assertIn("自定义", s)
        self.assertIn("50%", s)


if __name__ == "__main__":
    unittest.main()
