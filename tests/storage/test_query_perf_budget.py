"""E3: 合成数据查询性能预算回归测试（防 N+1 与严重退化）。"""
from __future__ import annotations

import datetime
import os
import tempfile
import time
import unittest

from review_tool.reports import analyze, fuse, stats
from review_tool.storage.db import init_db, upsert


class TestQueryPerformanceBudget(unittest.TestCase):
    def test_one_year_queries_within_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "perf.db")
            conn = init_db(db)
            try:
                base = datetime.date(2026, 1, 1)
                for i in range(365):
                    dt = base + datetime.timedelta(days=i)
                    upsert(conn, {
                        "date": dt.isoformat(),
                        "iso_week": dt.isocalendar()[1],
                        "month": dt.year * 100 + dt.month,
                        "sleep_h": 7.5,
                        "health_score": 7,
                        "work_score": 7,
                        "learn_score": 6,
                        "life_score": 7,
                        "system_score": 6.75,
                    })
                conn.commit()

                t0 = time.perf_counter()
                analyze.collect(conn, "month=?", (202612,), "202612")
                fuse.find_fuses(conn)
                stats.collect(conn, tmp, db_path=db)
                elapsed_ms = (time.perf_counter() - t0) * 1000
                self.assertLess(elapsed_ms, 1500.0, f"365 天核心查询耗时异常过高: {elapsed_ms:.1f}ms")
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
