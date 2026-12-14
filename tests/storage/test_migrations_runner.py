"""B2 有序迁移、schema_version 审计、dry-run 与示例库升级测试。"""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import tempfile
import unittest

from review_tool.config import PACKAGE_DIR
from review_tool.pipeline import migrate_cli
from review_tool.storage.db import SCHEMA_VERSION, open_db, open_readonly_db
from review_tool.storage.migrations import MIGRATIONS, applied_versions, run_migrations


class TestMigrationRunner(unittest.TestCase):
    def test_migrations_registry_covers_all_versions_in_order(self):
        versions = [m.version for m in MIGRATIONS]
        self.assertEqual(versions, list(range(1, SCHEMA_VERSION + 1)))

    def test_upgrade_from_old_version_creates_backup_and_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "old.db")
            bdir = os.path.join(tmp, "backups")
            # 构造一个最小 v4 风格旧库
            with open_db(db, init=False) as conn:
                conn.execute(
                    "CREATE TABLE daily_reviews (date TEXT PRIMARY KEY, sleep_h REAL)"
                )
                conn.execute(
                    "INSERT INTO daily_reviews(date, sleep_h) VALUES ('2026-08-01', 7.5)"
                )
                conn.execute("PRAGMA user_version = 4")
                conn.commit()

            # dry-run 不改库、不写备份
            dry = run_migrations(db, dry_run=True, backup_dir=bdir)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["current_version"], 4)
            self.assertEqual(dry["target_version"], SCHEMA_VERSION)
            self.assertEqual(len(dry["pending"]), SCHEMA_VERSION - 4)
            self.assertTrue(dry["would_backup"])
            self.assertFalse(os.path.isdir(bdir))

            # 实际迁移
            res = run_migrations(db, dry_run=False, backup_dir=bdir)
            self.assertEqual(res["version_before"], 4)
            self.assertEqual(res["version_after"], SCHEMA_VERSION)
            self.assertIsNotNone(res["backup_path"])
            self.assertTrue(os.path.isfile(str(res["backup_path"])))
            self.assertEqual(res["integrity_check"], "ok")
            self.assertEqual(res["foreign_key_issues"], [])
            self.assertEqual(res["recorded_count"], SCHEMA_VERSION)

            # 旧数据完好 + schema_version 落表
            with open_readonly_db(db) as rconn:
                row = rconn.execute(
                    "SELECT sleep_h FROM daily_reviews WHERE date='2026-08-01'"
                ).fetchone()
                self.assertEqual(row["sleep_h"], 7.5)
                vers = applied_versions(rconn)
                self.assertEqual(len(vers), SCHEMA_VERSION)

    def test_example_db_upgrade_and_idempotency(self):
        example = os.path.join(PACKAGE_DIR, "reviews.example.db")
        self.assertTrue(os.path.isfile(example))
        with tempfile.TemporaryDirectory() as tmp:
            copy_db = os.path.join(tmp, "example_copy.db")
            bdir = os.path.join(tmp, "backups")
            shutil.copy2(example, copy_db)
            # 模拟从 v10 升级到当前 v12
            with open_db(copy_db, init=False) as conn:
                conn.execute("PRAGMA user_version = 10")
                conn.commit()

            res = run_migrations(copy_db, backup_dir=bdir)
            self.assertEqual(res["version_before"], 10)
            self.assertEqual(res["version_after"], SCHEMA_VERSION)
            self.assertEqual(res["integrity_check"], "ok")
            self.assertEqual(res["foreign_key_issues"], [])
            self.assertIsNotNone(res["backup_path"])

            # 幂等再跑一次：无需新建备份
            res2 = run_migrations(copy_db, backup_dir=bdir)
            self.assertIsNone(res2["backup_path"])
            self.assertEqual(res2["applied"], [])

    def test_cli_migrate_dry_run_and_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "cli.db")
            bdir = os.path.join(tmp, "backups")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = migrate_cli.main(["--dry-run", "--db", db, "--backup-dir", bdir])
            self.assertEqual(rc, 0)
            self.assertIn("[dry-run]", buf.getvalue())

            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = migrate_cli.main(["--db", db, "--backup-dir", bdir])
            self.assertEqual(rc2, 0)
            self.assertIn("迁移完成", buf2.getvalue())


if __name__ == "__main__":
    unittest.main()
