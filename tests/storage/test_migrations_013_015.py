"""schema v12 → v15：data_sources / import_log / app_usage（P1.1）。

计划附录编号 004/005/006 与仓库已有 001–012 冲突，落地为 013/014/015。
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import unittest

from review_tool.config import PACKAGE_DIR
from review_tool.storage.db import SCHEMA_VERSION, init_db, migrate
from review_tool.storage.migrations import MIGRATIONS, run_migrations


def _make_v12_db(path: str) -> None:
    """最小 v12 库：有 daily_reviews + clickup_done，无三张新表。"""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE daily_reviews (
            date TEXT PRIMARY KEY,
            sleep_h REAL,
            phone_h REAL,
            nap_min INTEGER,
            deep_sleep_pct INTEGER,
            awake_count INTEGER
        );
        CREATE TABLE clickup_done (
            date TEXT NOT NULL,
            task_id TEXT NOT NULL,
            list_id TEXT NOT NULL,
            name TEXT NOT NULL,
            owner TEXT,
            minutes REAL,
            subject TEXT,
            is_self INTEGER CHECK (is_self IN (0, 1)),
            status TEXT,
            PRIMARY KEY (date, task_id)
        );
        PRAGMA user_version = 12;
    """)
    conn.execute(
        "INSERT INTO daily_reviews (date, sleep_h, phone_h) VALUES ('2026-12-02', 6.07, 9.5)"
    )
    conn.commit()
    conn.close()


class TestMigrationV13ToV15(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "v12.db")
        _make_v12_db(self.path)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def test_registry_covers_013_015(self):
        versions = [m.version for m in MIGRATIONS]
        self.assertEqual(versions, list(range(1, SCHEMA_VERSION + 1)))
        self.assertGreaterEqual(SCHEMA_VERSION, 15)
        names = {m.name for m in MIGRATIONS}
        self.assertIn("013_data_sources", names)
        self.assertIn("014_import_log", names)
        self.assertIn("015_app_usage", names)

    def test_migrate_creates_three_tables_and_bumps(self):
        conn = self._conn()
        summary = migrate(conn)
        self.assertGreaterEqual(summary["version_after"], 15)
        self.assertTrue(summary["data_sources_created"])
        self.assertTrue(summary["import_log_created"])
        self.assertTrue(summary["app_usage_created"])
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        self.assertIn("data_sources", tables)
        self.assertIn("import_log", tables)
        self.assertIn("app_usage", tables)
        self.assertGreaterEqual(conn.execute("PRAGMA user_version").fetchone()[0], 15)
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        # 旧数据完好
        row = conn.execute(
            "SELECT sleep_h FROM daily_reviews WHERE date='2026-12-02'"
        ).fetchone()
        self.assertEqual(row["sleep_h"], 6.07)
        conn.close()

    def test_idempotent(self):
        conn = self._conn()
        migrate(conn)
        s2 = migrate(conn)
        self.assertFalse(s2["data_sources_created"])
        self.assertFalse(s2["import_log_created"])
        self.assertFalse(s2["app_usage_created"])
        self.assertGreaterEqual(s2["version_after"], 15)
        conn.close()

    def test_checks_reject_bad_source_kind(self):
        conn = self._conn()
        migrate(conn)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO data_sources("
                "date, field, source_kind, source_name, imported_at) "
                "VALUES ('2026-12-02', 'sleep_h', 'hack', 'x', '2026-12-14')"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO app_usage("
                "date, app_name, minutes, source_kind) "
                "VALUES ('2026-12-02', '微信', -1, 'manual')"
            )
        conn.close()

    def test_dry_run_does_not_change_db(self):
        bdir = os.path.join(self.tmp, "bak")
        dry = run_migrations(self.path, dry_run=True, backup_dir=bdir)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["current_version"], 12)
        self.assertEqual(dry["target_version"], SCHEMA_VERSION)
        self.assertEqual(len(dry["pending"]), SCHEMA_VERSION - 12)
        self.assertFalse(os.path.isdir(bdir))
        with self._conn() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 12)
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            self.assertNotIn("data_sources", tables)

    def test_example_db_upgrades(self):
        example = os.path.join(PACKAGE_DIR, "reviews.example.db")
        if not os.path.isfile(example):
            self.skipTest("reviews.example.db 不存在")
        copy_db = os.path.join(self.tmp, "ex.db")
        shutil.copy2(example, copy_db)
        # 强制从 v12 起升（若 example 已是 15，先降标记）
        with sqlite3.connect(copy_db) as c:
            c.execute("PRAGMA user_version = 12")
            c.commit()
        res = run_migrations(copy_db, backup_dir=os.path.join(self.tmp, "b"))
        self.assertEqual(res["version_after"], SCHEMA_VERSION)
        self.assertEqual(res["integrity_check"], "ok")

    def test_fresh_init_has_tables(self):
        fresh = os.path.join(self.tmp, "fresh.db")
        conn = init_db(fresh)
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        self.assertTrue({"data_sources", "import_log", "app_usage"} <= tables)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        conn.close()


if __name__ == "__main__":
    unittest.main()
