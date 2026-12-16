"""schema v18 → v19：learning_cards / card_reviews（LP-N2）。"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import unittest

from review_tool.config import PACKAGE_DIR
from review_tool.storage.db import SCHEMA_VERSION, init_db, migrate
from review_tool.storage.migrations import MIGRATIONS, run_migrations
from review_tool.storage.schema_defs import (
    CARD_REVIEWS_COLUMNS,
    LEARNING_CARDS_COLUMNS,
)


def _make_v18_db(path: str) -> None:
    """最小 v18 库：有 daily_reviews（含 sleep 两列）+ experiments，无卡片表。"""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE daily_reviews (
            date TEXT PRIMARY KEY,
            sleep_h REAL,
            sleep_efficiency_pct INTEGER,
            bedtime_dev_min INTEGER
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
        PRAGMA user_version = 18;
    """)
    conn.execute(
        "INSERT INTO daily_reviews (date, sleep_h) VALUES ('2026-12-15', 7.0)"
    )
    conn.commit()
    conn.close()


class TestMigration019LearningCards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "v18.db")
        _make_v18_db(self.path)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def test_registry_has_019(self):
        self.assertGreaterEqual(SCHEMA_VERSION, 19)
        names = {m.name for m in MIGRATIONS}
        self.assertIn("019_learning_cards", names)
        self.assertIn("018_sleep_efficiency_regularity", names)
        versions = [m.version for m in MIGRATIONS]
        self.assertEqual(versions, list(range(1, SCHEMA_VERSION + 1)))

    def test_migrate_creates_tables(self):
        conn = self._conn()
        before = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        self.assertNotIn("learning_cards", before)
        self.assertNotIn("card_reviews", before)
        summary = migrate(conn)
        self.assertEqual(summary["version_after"], SCHEMA_VERSION)
        self.assertTrue(summary.get("learning_cards_created"))
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        self.assertIn("learning_cards", tables)
        self.assertIn("card_reviews", tables)
        self.assertEqual(
            conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION
        )
        self.assertEqual(
            conn.execute("PRAGMA integrity_check").fetchone()[0], "ok"
        )
        # 旧数据仍在
        row = conn.execute(
            "SELECT sleep_h FROM daily_reviews WHERE date='2026-12-15'"
        ).fetchone()
        self.assertEqual(row["sleep_h"], 7.0)
        conn.close()

    def test_idempotent(self):
        conn = self._conn()
        migrate(conn)
        s2 = migrate(conn)
        self.assertEqual(s2["version_after"], SCHEMA_VERSION)
        self.assertFalse(s2.get("learning_cards_created"))
        conn.close()

    def test_dry_run_does_not_change_db(self):
        bdir = os.path.join(self.tmp, "bak")
        dry = run_migrations(self.path, dry_run=True, backup_dir=bdir)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["current_version"], 18)
        self.assertEqual(dry["target_version"], SCHEMA_VERSION)
        self.assertEqual(len(dry["pending"]), SCHEMA_VERSION - 18)
        self.assertEqual(dry["pending"][0]["name"], "019_learning_cards")
        self.assertFalse(os.path.isdir(bdir))
        with self._conn() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 18)
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            self.assertNotIn("learning_cards", tables)

    def test_example_db_upgrades(self):
        example = os.path.join(PACKAGE_DIR, "reviews.example.db")
        if not os.path.isfile(example):
            self.skipTest("reviews.example.db 不存在")
        copy_db = os.path.join(self.tmp, "ex.db")
        shutil.copy2(example, copy_db)
        # 若 example 已是 v19，pending 为空仍应成功
        res = run_migrations(copy_db, backup_dir=os.path.join(self.tmp, "b"))
        self.assertEqual(res["version_after"], SCHEMA_VERSION)
        self.assertEqual(res["integrity_check"], "ok")
        with sqlite3.connect(copy_db) as c:
            tables = {
                r[0]
                for r in c.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            self.assertIn("learning_cards", tables)
            self.assertIn("card_reviews", tables)

    def test_init_db_fresh_has_tables_and_checks(self):
        fresh = os.path.join(self.tmp, "fresh.db")
        conn = init_db(fresh)
        lc = [r[1] for r in conn.execute("PRAGMA table_info(learning_cards)")]
        self.assertEqual(lc, LEARNING_CARDS_COLUMNS)
        cr = [r[1] for r in conn.execute("PRAGMA table_info(card_reviews)")]
        self.assertEqual(cr, CARD_REVIEWS_COLUMNS)
        self.assertEqual(
            conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION
        )
        ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='card_reviews'"
        ).fetchone()[0]
        self.assertIn("'会'", ddl)
        self.assertIn("'模糊'", ddl)
        self.assertIn("'不会'", ddl)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO card_reviews"
                "(card_key, reviewed_at, rating, prev_stage, next_stage) "
                "VALUES ('k', '2026-12-16T00:00:00', 'maybe', 0, 0)"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO learning_cards"
                "(card_key, path_key, unit_id, question, answer, source_file, "
                "stage, due_date, streak, lapses, archived, updated_at) "
                "VALUES ('k', 'p', 'U01', 'q', 'a', 'f.md', 0, '2026-12-16', "
                "0, 0, 2, '2026-12-16T00:00:00')"
            )
        conn.close()


if __name__ == "__main__":
    unittest.main()
