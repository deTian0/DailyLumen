"""B1 自动备份、保留清理与恢复测试。"""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import tempfile
import unittest

from review_tool.config import BASE_DIR
from review_tool.pipeline import backup_cli
from review_tool.storage.db import (
    fetch_by_date,
    init_db,
    list_backups,
    open_db,
    prune_backups,
    restore_database,
    snapshot_database,
    upsert,
    verify_integrity,
)


class TestBackupAndRestore(unittest.TestCase):
    def test_snapshot_skips_memory_and_missing(self):
        self.assertIsNone(snapshot_database(":memory:", source="test"))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(snapshot_database(os.path.join(tmp, "none.db"), backup_dir=tmp))

    def test_snapshot_creates_wal_safe_backup_and_restores(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "reviews.db")
            bdir = os.path.join(tmp, "backups")
            with open_db(db, init=True) as conn:
                upsert(conn, {"date": "2026-12-01", "sleep_h": 7.5, "summary": "初始状态"})
                conn.commit()

            bak = snapshot_database(db, source="ingest", backup_dir=bdir)
            self.assertIsNotNone(bak)
            assert bak is not None
            self.assertIn("-ingest.db", os.path.basename(bak))
            ok, detail = verify_integrity(bak)
            self.assertTrue(ok, detail)

            # 修改原库
            with open_db(db) as conn:
                upsert(conn, {"date": "2026-12-01", "sleep_h": 4.0, "summary": "被改坏"}, overwrite=True)
                upsert(conn, {"date": "2026-12-02", "sleep_h": 5.0})
                conn.commit()

            # 恢复
            res = restore_database(bak, db, backup_dir=bdir)
            self.assertEqual(res["integrity"], "ok")
            self.assertIsNotNone(res["pre_restore_backup"])
            self.assertIn("pre-restore", str(res["pre_restore_backup"]))

            with open_db(db) as conn:
                r1 = fetch_by_date(conn, "2026-12-01")
                self.assertIsNotNone(r1)
                self.assertEqual(r1["sleep_h"], 7.5)
                self.assertEqual(r1["summary"], "初始状态")
                self.assertIsNone(fetch_by_date(conn, "2026-12-02"))

    def test_retention_policy_recent_plus_weekly(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 构造 5 份：2 份在 W49（12-01/12-02），3 份在 W50（12-08/12-09/12-10）
            names = [
                "reviews-20261201-080000-write.db",
                "reviews-20261202-080000-write.db",
                "reviews-20261208-080000-write.db",
                "reviews-20261209-080000-write.db",
                "reviews-20261210-080000-write.db",
            ]
            for n in names:
                with open(os.path.join(tmp, n), "wb") as f:
                    f.write(b"x")

            # keep_recent=2（保留 12-10、12-09）+ 每周 1 份（保留 W50 的 12-08 与 W49 的 12-02）→ 删 12-01
            removed = prune_backups(tmp, keep_recent=2, keep_weekly=True)
            remaining = [it["name"] for it in list_backups(tmp)]
            self.assertEqual(len(removed), 1)
            self.assertIn("20261201", os.path.basename(removed[0]))
            self.assertEqual(len(remaining), 4)

    def test_cli_backup_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "reviews.db")
            bdir = os.path.join(tmp, "backups")
            init_db(db).close()

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = backup_cli.main_backup(["--db", db, "--out", bdir, "--source", "cli"])
            self.assertEqual(rc, 0)
            self.assertIn("已备份:", buf.getvalue())

            buf_list = io.StringIO()
            with contextlib.redirect_stdout(buf_list):
                rc_list = backup_cli.main_backup(["--out", bdir, "--list"])
            self.assertEqual(rc_list, 0)
            self.assertIn("备份列表", buf_list.getvalue())

            bak_path = str(list_backups(bdir)[0]["path"])
            # 无 --yes 拒绝恢复
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rc_no = backup_cli.main_restore([bak_path, "--db", db, "--backup-dir", bdir])
            self.assertEqual(rc_no, 2)
            self.assertIn("--yes", err.getvalue())

            # 带 --yes 成功恢复
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc_yes = backup_cli.main_restore([bak_path, "--db", db, "--backup-dir", bdir, "--yes"])
            self.assertEqual(rc_yes, 0)
            self.assertIn("已恢复:", out.getvalue())

    def test_backup_dir_ignored_by_git(self):
        r = subprocess.run(
            ["git", "check-ignore", "local/backups/reviews-20261214-120000-manual.db"],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(r.returncode, 0, "local/backups/ 必须被 .gitignore 覆盖")


if __name__ == "__main__":
    unittest.main()
