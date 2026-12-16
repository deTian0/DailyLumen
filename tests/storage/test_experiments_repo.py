"""P7.2: experiments 迁移 017 + repo。"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import unittest

from review_tool.core.experiments import EXPERIMENT_MAX_ACTIVE
from review_tool.storage.db import SCHEMA_VERSION, init_db, migrate
from review_tool.storage.experiments_repo import (
    confirm_activate,
    finalize_result,
    insert_proposed,
    list_active,
    list_experiments,
)
from review_tool.storage.migrations import MIGRATIONS


class TestMigration017(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "t.db")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_registry_and_fresh(self):
        self.assertGreaterEqual(SCHEMA_VERSION, 17)
        self.assertIn("017_experiments", {m.name for m in MIGRATIONS})
        conn = init_db(self.path)
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        self.assertIn("experiments", tables)
        self.assertEqual(
            conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION
        )
        conn.close()

    def test_migrate_from_v16(self):
        conn = sqlite3.connect(self.path)
        conn.executescript(
            "CREATE TABLE daily_reviews (date TEXT PRIMARY KEY);"
            "PRAGMA user_version = 16;"
        )
        conn.commit()
        summary = migrate(conn)
        self.assertEqual(summary["version_after"], SCHEMA_VERSION)
        self.assertTrue(summary["experiments_created"])
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        # idempotent
        s2 = migrate(conn)
        self.assertFalse(s2["experiments_created"])
        conn.close()


class TestExperimentsRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        self.conn = init_db(self.db)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _prop(self, metric="sleep_h", **kw):
        base = {
            "title": f"试一试 {metric}",
            "metric": metric,
            "target": 7.0,
            "direction": "up",
            "start_date": "2099-01-01",
            "end_date": "2099-01-21",
        }
        base.update(kw)
        return insert_proposed(self.conn, base)

    def test_confirm_and_cap(self):
        ids = [self._prop(metric=f"m{i}") for i in range(EXPERIMENT_MAX_ACTIVE + 1)]
        for i in range(EXPERIMENT_MAX_ACTIVE):
            confirm_activate(self.conn, ids[i])
        self.assertEqual(len(list_active(self.conn)), EXPERIMENT_MAX_ACTIVE)
        with self.assertRaises(ValueError):
            confirm_activate(self.conn, ids[-1])
        self.conn.commit()

    def test_finalize(self):
        eid = self._prop()
        confirm_activate(self.conn, eid)
        out = finalize_result(self.conn, eid, {"outcome": "有效", "delta": 0.5})
        self.assertEqual(out["status"], "done")
        rows = list_experiments(self.conn, status="done")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["result"]["outcome"], "有效")
        self.assertEqual(len(list_active(self.conn)), 0)


if __name__ == "__main__":
    unittest.main()
