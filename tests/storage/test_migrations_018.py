"""schema v17 → v18：daily_reviews.sleep_efficiency_pct / bedtime_dev_min（R1.1）。"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import unittest

from review_tool.config import PACKAGE_DIR
from review_tool.storage.db import COLUMNS, SCHEMA_VERSION, init_db, migrate, upsert
from review_tool.storage.migrations import MIGRATIONS, run_migrations


def _make_v17_db(path: str) -> None:
    """最小 v17 库：有 daily_reviews（无两新列）+ experiments。"""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE daily_reviews (
            date TEXT PRIMARY KEY,
            sleep_h REAL,
            phone_h REAL,
            nap_min INTEGER,
            deep_sleep_pct INTEGER,
            awake_count INTEGER,
            steps INTEGER
        );
        CREATE TABLE experiments (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            metric TEXT,
            direction TEXT,
            start_date TEXT,
            end_date TEXT,
            status TEXT
        );
        PRAGMA user_version = 17;
    """)
    conn.execute(
        "INSERT INTO daily_reviews (date, sleep_h, phone_h) VALUES ('2026-12-14', 7.2, 4.0)"
    )
    conn.commit()
    conn.close()


class TestMigration018SleepEfficiency(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "v17.db")
        _make_v17_db(self.path)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def test_registry_has_018(self):
        self.assertGreaterEqual(SCHEMA_VERSION, 18)
        names = {m.name for m in MIGRATIONS}
        self.assertIn("018_sleep_efficiency_regularity", names)
        self.assertIn("sleep_efficiency_pct", COLUMNS)
        self.assertIn("bedtime_dev_min", COLUMNS)
        versions = [m.version for m in MIGRATIONS]
        self.assertEqual(versions, list(range(1, SCHEMA_VERSION + 1)))

    def test_migrate_adds_columns(self):
        conn = self._conn()
        before_cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_reviews)")}
        self.assertNotIn("sleep_efficiency_pct", before_cols)
        self.assertNotIn("bedtime_dev_min", before_cols)
        summary = migrate(conn)
        self.assertGreaterEqual(summary["version_after"], 18)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_reviews)")}
        self.assertIn("sleep_efficiency_pct", cols)
        self.assertIn("bedtime_dev_min", cols)
        self.assertGreaterEqual(conn.execute("PRAGMA user_version").fetchone()[0], 18)
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        row = conn.execute(
            "SELECT sleep_h, sleep_efficiency_pct, bedtime_dev_min "
            "FROM daily_reviews WHERE date='2026-12-14'"
        ).fetchone()
        self.assertEqual(row["sleep_h"], 7.2)
        self.assertIsNone(row["sleep_efficiency_pct"])
        self.assertIsNone(row["bedtime_dev_min"])
        conn.close()

    def test_idempotent_and_upsert(self):
        conn = self._conn()
        migrate(conn)
        s2 = migrate(conn)
        self.assertGreaterEqual(s2["version_after"], 18)
        upsert(conn, {
            "date": "2026-12-14",
            "sleep_h": 7.2,
            "sleep_efficiency_pct": 89,
            "bedtime_dev_min": 15,
        })
        row = conn.execute(
            "SELECT sleep_efficiency_pct, bedtime_dev_min "
            "FROM daily_reviews WHERE date='2026-12-14'"
        ).fetchone()
        self.assertEqual(row["sleep_efficiency_pct"], 89)
        self.assertEqual(row["bedtime_dev_min"], 15)
        # 有符号：早 = 负
        upsert(conn, {
            "date": "2026-12-15",
            "sleep_efficiency_pct": 72,
            "bedtime_dev_min": -41,
        })
        row2 = conn.execute(
            "SELECT bedtime_dev_min FROM daily_reviews WHERE date='2026-12-15'"
        ).fetchone()
        self.assertEqual(row2["bedtime_dev_min"], -41)
        conn.close()

    def test_dry_run_does_not_change_db(self):
        bdir = os.path.join(self.tmp, "bak")
        dry = run_migrations(self.path, dry_run=True, backup_dir=bdir)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["current_version"], 17)
        self.assertEqual(dry["target_version"], SCHEMA_VERSION)
        self.assertEqual(len(dry["pending"]), SCHEMA_VERSION - 17)
        self.assertFalse(os.path.isdir(bdir))
        with self._conn() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 17)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_reviews)")}
            self.assertNotIn("sleep_efficiency_pct", cols)

    def test_example_db_upgrades(self):
        example = os.path.join(PACKAGE_DIR, "reviews.example.db")
        if not os.path.isfile(example):
            self.skipTest("reviews.example.db 不存在")
        copy_db = os.path.join(self.tmp, "ex.db")
        shutil.copy2(example, copy_db)
        res = run_migrations(copy_db, backup_dir=os.path.join(self.tmp, "b"))
        self.assertEqual(res["version_after"], SCHEMA_VERSION)
        self.assertEqual(res["integrity_check"], "ok")
        with sqlite3.connect(copy_db) as c:
            cols = {r[1] for r in c.execute("PRAGMA table_info(daily_reviews)")}
            self.assertIn("sleep_efficiency_pct", cols)
            self.assertIn("bedtime_dev_min", cols)

    def test_init_db_fresh_has_columns_and_check(self):
        fresh = os.path.join(self.tmp, "fresh.db")
        conn = init_db(fresh)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_reviews)")}
        self.assertIn("sleep_efficiency_pct", cols)
        self.assertIn("bedtime_dev_min", cols)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        # 新库 schema.sql 带 CHECK：越界应失败
        ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='daily_reviews'"
        ).fetchone()[0]
        self.assertIn("sleep_efficiency_pct", ddl)
        self.assertIn("BETWEEN 0 AND 100", ddl)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO daily_reviews (date, sleep_efficiency_pct) VALUES ('2026-01-01', 120)"
            )
        conn.close()


if __name__ == "__main__":
    unittest.main()
