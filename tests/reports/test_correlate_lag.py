"""C3: 滞后相关（lag 0–3 天）、样本门槛 (<21 天数据不足) 与置信度提示测试。"""
from __future__ import annotations

import datetime
import unittest

from review_tool.reports import correlate
from review_tool.storage.db import init_db, upsert


class TestCorrelateLag(unittest.TestCase):
    def _seed_days(self, conn, n_days: int) -> None:
        base = datetime.date(2026, 9, 1)
        for i in range(n_days):
            d = (base + datetime.timedelta(days=i)).isoformat()
            # 让 sleep_h(d) 与 learn_h(d+1) 呈强正相关
            sleep_h = 6.0 + (i % 5) * 0.5
            prev_sleep = 6.0 + ((i - 1) % 5) * 0.5
            learn_h = round(prev_sleep * 0.4, 2)
            upsert(conn, {
                "date": d,
                "sleep_h": sleep_h,
                "learn_h": learn_h,
                "exercise_min": 30 if i % 2 == 0 else 10,
            })
        conn.commit()

    def test_lag_insufficient_when_below_21_days(self):
        conn = init_db(":memory:")
        try:
            self._seed_days(conn, 15)
            res = correlate.collect(conn, max_lag=3)
            self.assertEqual(res["max_lag"], 3)
            self.assertEqual(res["lag_min_samples"], 21)
            self.assertIn("相关≠因果", res["disclaimer"])
            p = next(x for x in res["pairs"] if x["left"] == "sleep_h" and x["right"] == "learn_h")
            self.assertEqual(len(p["lags"]), 4)
            for lg in p["lags"]:
                self.assertFalse(lg["sufficient"])
                self.assertIsNone(lg["r"])
                self.assertEqual(lg["status"], "数据不足")
                self.assertEqual(lg["confidence"], "数据不足")
            txt = correlate.render(res)
            self.assertIn("数据不足", txt)
            self.assertIn("滞后相关(0–3天)", txt)
        finally:
            conn.close()

    def test_lag_1_captures_next_day_relationship_with_30_days(self):
        conn = init_db(":memory:")
        try:
            self._seed_days(conn, 30)
            res = correlate.collect(conn, max_lag=3)
            p = next(x for x in res["pairs"] if x["left"] == "sleep_h" and x["right"] == "learn_h")
            lag1 = next(lg for lg in p["lags"] if lg["lag"] == 1)
            self.assertTrue(lag1["sufficient"])
            self.assertEqual(lag1["n"], 29)
            self.assertIsNotNone(lag1["r"])
            self.assertGreater(lag1["r"], 0.95)
            self.assertNotEqual(lag1["confidence"], "数据不足")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
