"""B4: 复盘 Markdown ↔ 数据库差异检测（只读，不自动覆盖）测试。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.pipeline.ingest import ingest_path
from review_tool.reports.doctor import diagnose
from review_tool.reports.doctor_render import render, summarize
from review_tool.reports.md_drift import detect_md_db_drift
from review_tool.storage.db import init_db

_SAMPLE_MD = """# 每日复盘 · 2026-10-10

```data
日期: 2026-10-10
星期: 星期六
训练日: 否
睡眠时长_h: 7.5
睡眠质量: 85
入睡时间: 23:10
运动时长_min: 30
饮食热量_kcal: 1650
手机屏幕_h: 4.5
深度工作_h: 3.0
学习投入_h: 1.5
生活投入_h: 2.0
```
"""


class TestMdDbDrift(unittest.TestCase):
    def test_no_drift_after_ingest_and_detects_manual_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "r.db")
            md_dir = os.path.join(tmp, "复盘", "2026-10")
            os.makedirs(md_dir)
            md_path = os.path.join(md_dir, "2026-10-10.md")
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(_SAMPLE_MD)

            conn = init_db(db)
            try:
                ingest_path(conn, md_path)
                self.assertEqual(detect_md_db_drift(conn, tmp), [])

                # 手改 md 的睡眠时长，但不重新 ingest
                with open(md_path, "w", encoding="utf-8") as f:
                    f.write(_SAMPLE_MD.replace("睡眠时长_h: 7.5", "睡眠时长_h: 6.0"))

                drifts = detect_md_db_drift(conn, tmp)
                self.assertEqual(len(drifts), 1)
                self.assertEqual(drifts[0]["date"], "2026-10-10")
                self.assertEqual(drifts[0]["diffs"][0]["field"], "sleep_h")
                self.assertEqual(drifts[0]["diffs"][0]["md"], 6.0)
                self.assertEqual(drifts[0]["diffs"][0]["db"], 7.5)
                self.assertIn("--overwrite", drifts[0]["fix_cmd"])

                # doctor diagnose + render + summarize 均可见，且不自动修改库值
                res = diagnose(db_path=db, input_dir=tmp, today="2026-10-10")
                self.assertEqual(len(res["md_db_drift"]), 1)
                txt = render(res)
                self.assertIn("Markdown ↔ 数据库不一致", txt)
                card = summarize(res)
                ids = {it["id"]: it for it in card["items"]}
                self.assertIn("md_db_drift", ids)
                self.assertEqual(ids["md_db_drift"]["title"], "md 与库不一致")
                self.assertEqual(ids["md_db_drift"]["status"], "warn")

                # 确认只读：库里值未被覆盖
                val = conn.execute(
                    "SELECT sleep_h FROM daily_reviews WHERE date='2026-10-10'"
                ).fetchone()[0]
                self.assertEqual(val, 7.5)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
