"""P1.2: source_repo upsert / import_log 去重与事务回滚。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.core.records import Record, SourceKind
from review_tool.storage.db import init_db, write_transaction
from review_tool.storage.source_repo import (
    get_sources,
    is_file_imported,
    log_import,
    upsert_sources,
)


def _rec(**kwargs) -> Record:
    base = {
        "date": "2026-12-02",
        "field": "sleep_h",
        "value": 6.07,
        "unit": "h",
        "source_kind": SourceKind.SCREENSHOT,
        "source_name": "Xiaomi Watch 5",
        "confidence": 0.9,
    }
    base.update(kwargs)
    return Record(**base)


class TestSourceRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        self.conn = init_db(self.db)

    def tearDown(self):
        self.conn.close()

    def test_upsert_and_get(self):
        n = upsert_sources(
            self.conn,
            [
                _rec(),
                _rec(field="bedtime", value="01:22", unit=None),
            ],
            raw_hash="abc",
        )
        self.conn.commit()
        self.assertEqual(n, 2)
        rows = get_sources(self.conn, "2026-12-02")
        self.assertEqual(len(rows), 2)
        sleep = get_sources(self.conn, "2026-12-02", field="sleep_h")[0]
        self.assertEqual(sleep["source_kind"], "screenshot")
        self.assertEqual(sleep["raw_hash"], "abc")

    def test_same_source_overwrite(self):
        upsert_sources(self.conn, [_rec(confidence=0.5)], raw_hash="h1")
        upsert_sources(self.conn, [_rec(confidence=0.95)], raw_hash="h2")
        self.conn.commit()
        rows = get_sources(self.conn, "2026-12-02", field="sleep_h")
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["confidence"], 0.95)
        self.assertEqual(rows[0]["raw_hash"], "h2")

    def test_multi_source_coexist(self):
        upsert_sources(self.conn, [_rec()])
        upsert_sources(
            self.conn,
            [_rec(source_kind=SourceKind.MANUAL, source_name="hand", confidence=1.0)],
        )
        self.conn.commit()
        rows = get_sources(self.conn, "2026-12-02", field="sleep_h")
        kinds = {r["source_kind"] for r in rows}
        self.assertEqual(kinds, {"screenshot", "manual"})

    def test_import_log_dedupe(self):
        self.assertFalse(is_file_imported(self.conn, "hash1"))
        log_import(
            self.conn,
            file_hash="hash1",
            file_name="a.csv",
            importer="health_connect_csv",
            status="ok",
            record_count=3,
        )
        self.conn.commit()
        self.assertTrue(is_file_imported(self.conn, "hash1"))
        log_import(
            self.conn,
            file_hash="hash1",
            file_name="a.csv",
            importer="health_connect_csv",
            status="failed",
            error="boom",
        )
        self.conn.commit()
        # failed 覆盖后不算已成功导入
        self.assertFalse(is_file_imported(self.conn, "hash1"))

    def test_write_transaction_rollback(self):
        def boom(conn):
            upsert_sources(conn, [_rec()])
            raise RuntimeError("fail")

        with self.assertRaises(RuntimeError):
            write_transaction(self.conn, boom)
        self.assertEqual(get_sources(self.conn, "2026-12-02"), [])


if __name__ == "__main__":
    unittest.main()
