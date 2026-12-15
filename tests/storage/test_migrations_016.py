"""schema v15 → v16：daily_reviews.steps（P1.4）。"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import unittest

from review_tool.storage.db import SCHEMA_VERSION, COLUMNS, init_db, migrate, upsert
from review_tool.storage.migrations import MIGRATIONS


def _make_v15_db(path: str) -> None:
    """最小 v15 库：有 daily_reviews（无 steps）+ app_usage。"""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE daily_reviews (
            date TEXT PRIMARY KEY,
            sleep_h REAL,
            phone_h REAL,
            diet_kcal INTEGER
        );
        CREATE TABLE app_usage (
            date TEXT NOT NULL,
            app_name TEXT NOT NULL,
            minutes INTEGER NOT NULL,
            category TEXT,
            source TEXT,
            partial INTEGER DEFAULT 0,
            PRIMARY KEY (date, app_name)
        );
        PRAGMA user_version = 15;
    """)
    conn.execute(
        "INSERT INTO daily_reviews (date, sleep_h, phone_h) VALUES ('2026-12-10', 7.0, 4.5)"
    )
    conn.commit()
    conn.close()


class TestMigration016Steps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "v15.db")
        _make_v15_db(self.path)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def test_registry_has_016(self):
        self.assertGreaterEqual(SCHEMA_VERSION, 16)
        names = {m.name for m in MIGRATIONS}
        self.assertIn("016_steps", names)
        self.assertIn("steps", COLUMNS)

    def test_migrate_adds_steps_column(self):
        conn = self._conn()
        before_cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_reviews)")}
        self.assertNotIn("steps", before_cols)
        summary = migrate(conn)
        self.assertGreaterEqual(summary["version_after"], 16)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_reviews)")}
        self.assertIn("steps", cols)
        self.assertGreaterEqual(conn.execute("PRAGMA user_version").fetchone()[0], 16)
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        row = conn.execute(
            "SELECT sleep_h, steps FROM daily_reviews WHERE date='2026-12-10'"
        ).fetchone()
        self.assertEqual(row["sleep_h"], 7.0)
        self.assertIsNone(row["steps"])
        conn.close()

    def test_idempotent_and_upsert_steps(self):
        conn = self._conn()
        migrate(conn)
        s2 = migrate(conn)
        self.assertGreaterEqual(s2["version_after"], 16)
        upsert(conn, {
            "date": "2026-12-10",
            "steps": 12345,
            "sleep_h": 7.0,
        })
        row = conn.execute(
            "SELECT steps FROM daily_reviews WHERE date='2026-12-10'"
        ).fetchone()
        self.assertEqual(row["steps"], 12345)
        conn.close()

    def test_init_db_fresh_has_steps(self):
        fresh = os.path.join(self.tmp, "fresh.db")
        conn = init_db(fresh)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_reviews)")}
        self.assertIn("steps", cols)
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        conn.close()


if __name__ == "__main__":
    unittest.main()
