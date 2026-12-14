"""C4: 28 天个人滚动基线异常检测与误报抑制测试。"""
from __future__ import annotations

import datetime
import unittest

from review_tool.core.anomaly import detect_anomalies
from review_tool.reports.analyze import render_week_md
from review_tool.reports.anomalies import collect_anomalies
from review_tool.reports.doctor import diagnose
from review_tool.reports.doctor_render import summarize
from review_tool.storage.db import init_db, upsert


class TestAnomalyDetection(unittest.TestCase):
    def test_false_positive_suppression_when_few_points_or_flat(self):
        # 少于 min_points=10，即便剧烈突变也不误报
        short = [(f"2026-10-{i:02d}", 30.0) for i in range(1, 8)] + [("2026-10-08", 200.0)]
        self.assertEqual(detect_anomalies(short, metric="exercise_min", label="训练量"), [])

        # 常数基线（std=0）不除零、不误报
        flat = [(f"2026-10-{i:02d}", 30.0) for i in range(1, 15)] + [("2026-10-15", 90.0)]
        self.assertEqual(detect_anomalies(flat, metric="exercise_min", label="训练量"), [])

    def test_detects_real_spike_and_surfaces_in_doctor_and_week_md(self):
        conn = init_db(":memory:")
        try:
            base = datetime.date(2026, 9, 1)
            for i in range(20):
                d = (base + datetime.timedelta(days=i)).isoformat()
                iso_wk = (base + datetime.timedelta(days=i)).isocalendar()[1]
                # 正常波动 25~35 min
                val = 25 + (i % 3) * 5
                upsert(conn, {
                    "date": d,
                    "iso_week": iso_wk,
                    "month": 202609,
                    "exercise_min": val,
                    "health_score": 7,
                    "work_score": 7,
                    "learn_score": 6,
                    "life_score": 7,
                    "system_score": 6.75,
                })
            # 第 21 天极端飙升到 120 min
            spike_d = (base + datetime.timedelta(days=20)).isoformat()
            spike_wk = (base + datetime.timedelta(days=20)).isocalendar()[1]
            upsert(conn, {
                "date": spike_d,
                "iso_week": spike_wk,
                "month": 202609,
                "exercise_min": 120,
                "health_score": 8,
                "work_score": 7,
                "learn_score": 6,
                "life_score": 7,
                "system_score": 7.0,
            })
            conn.commit()

            res = collect_anomalies(conn, as_of=spike_d, lookback_days=7)
            self.assertEqual(len(res["anomalies"]), 1)
            a = res["anomalies"][0]
            self.assertEqual(a["date"], spike_d)
            self.assertEqual(a["metric"], "exercise_min")
            self.assertEqual(a["direction"], "high")
            self.assertGreater(a["z"], 2.0)

            # 周报渲染包含滚动基线异常点
            md = render_week_md(conn, spike_wk)
            self.assertIsNotNone(md)
            assert md is not None
            self.assertIn("滚动基线异常点", md)
            self.assertIn("120.0min", md)

            # doctor summarize 包含 anomalies 卡片
            doc = diagnose(conn=conn, today=spike_d)
            card = summarize(doc)
            ids = {it["id"]: it for it in card["items"]}
            self.assertIn("anomalies", ids)
            self.assertEqual(ids["anomalies"]["status"], "warn")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
