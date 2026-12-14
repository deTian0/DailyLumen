"""B3: doctor 数据一致性检查与 --fix 安全自动修复测试。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.reports.doctor import diagnose
from review_tool.reports.doctor_consistency import (
    apply_safe_fixes,
    check_consistency,
    find_duplicate_keys,
    find_orphan_records,
)
from review_tool.storage.db import init_db, open_db, upsert


class TestDoctorConsistency(unittest.TestCase):
    def test_detects_orphans_duplicates_gaps_and_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "t.db")
            bdir = os.path.join(tmp, "backups")
            conn = init_db(db)
            try:
                upsert(conn, {"date": "2026-10-01", "sleep_h": 7.5, "health_score": 9})
                upsert(conn, {"date": "2026-10-05", "sleep_h": 7.5, "health_score": 9})
                # 插入一条孤儿打卡（2026-10-99 不在 daily_reviews 中；关闭 FK 模拟历史脏数据）
                conn.execute("PRAGMA foreign_keys = OFF")
                conn.execute(
                    "INSERT INTO personal_tracks(date, track_key, category, item_key, item, done) "
                    "VALUES ('2026-10-99', 'coq10', '服药', 'coq10', 'CoQ10', 1)"
                )
                # 同日重复键：裸键 movefree 与带时段键 movefree@evening 并存
                conn.execute(
                    "INSERT INTO personal_tracks(date, track_key, category, item_key, item, done) "
                    "VALUES ('2026-10-01', 'movefree', '服药', 'movefree', 'Move Free', 1)"
                )
                conn.execute(
                    "INSERT INTO personal_tracks(date, track_key, category, item_key, item, done) "
                    "VALUES ('2026-10-01', 'movefree@evening', '服药', 'movefree', 'Move Free', 1)"
                )
                conn.commit()
                conn.execute("PRAGMA foreign_keys = ON")

                orphans = find_orphan_records(conn)
                self.assertEqual(len(orphans), 1)
                self.assertEqual(orphans[0]["table"], "personal_tracks")
                self.assertEqual(orphans[0]["date"], "2026-10-99")

                dups = find_duplicate_keys(conn)
                self.assertEqual(len(dups), 1)
                self.assertEqual(dups[0]["key"], "movefree")

                findings = check_consistency(
                    conn,
                    history_gaps=[("2026-10-02", "2026-10-04", 3)],
                    score_drift_items=[{"date": "2026-10-01", "diffs": []}],
                )
                by_code = {f["code"]: f for f in findings}
                self.assertEqual(set(by_code), {"orphan_records", "duplicate_keys", "date_gaps", "score_drift"})
                self.assertTrue(by_code["orphan_records"]["auto_fixable"])
                self.assertFalse(by_code["duplicate_keys"]["auto_fixable"])
                self.assertIn("--fix", by_code["orphan_records"]["fix_cmd"])
                self.assertIn("recompute-scores", by_code["score_drift"]["fix_cmd"])

                # 安全自动修复：只删孤儿记录，且生成备份；不删重复键
                res = apply_safe_fixes(conn, db_path=db, backup_dir=bdir)
                self.assertEqual(res["total_deleted"], 1)
                self.assertIsNotNone(res["backup_path"])
                self.assertTrue(os.path.isfile(str(res["backup_path"])))
                self.assertEqual(find_orphan_records(conn), [])
                self.assertEqual(len(find_duplicate_keys(conn)), 1)
            finally:
                conn.close()

    def test_diagnose_includes_consistency_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "t.db")
            with open_db(db, init=True) as conn:
                upsert(conn, {"date": "2026-10-01", "sleep_h": 7.5})
                conn.commit()
            res = diagnose(db_path=db, input_dir=tmp, today="2026-10-01")
            self.assertIn("consistency", res)
            self.assertIsInstance(res["consistency"], list)


if __name__ == "__main__":
    unittest.main()
