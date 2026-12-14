"""D3: 每日复盘提醒 CLI 与条件闸门测试。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.pipeline.remind import run_remind
from review_tool.storage.db import init_db, upsert


class TestRemind(unittest.TestCase):
    def test_skips_when_already_submitted_or_before_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "r.db")
            init_db(db).close()

            # 未到点不提醒
            r0 = run_remind(day="2026-12-14", now_hhmm="20:00", db_path=db, rules={"enabled": True, "time": "21:30"})
            self.assertEqual(r0["status"], "before_time")
            self.assertFalse(r0["notified"])

            # 到点且未提交 → 调用 notifier
            sent = []
            r1 = run_remind(
                day="2026-12-14", now_hhmm="21:35", db_path=db,
                rules={"enabled": True, "time": "21:30"},
                notifier=lambda t, m: (sent.append((t, m)), True)[1],
            )
            self.assertEqual(r1["status"], "notified")
            self.assertTrue(r1["notified"])
            self.assertEqual(len(sent), 1)

            # 已提交 → 跳过提醒
            conn = init_db(db)
            try:
                upsert(conn, {"date": "2026-12-14", "sleep_h": 7.5})
                conn.commit()
            finally:
                conn.close()
            r2 = run_remind(day="2026-12-14", now_hhmm="22:00", db_path=db, force=True)
            self.assertEqual(r2["status"], "already_submitted")
            self.assertFalse(r2["notified"])


if __name__ == "__main__":
    unittest.main()
