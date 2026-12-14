"""B5: 多线程与多进程并发写 SQLite 保护测试（不丢数据、不死锁）。"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

from review_tool.storage.db import (
    count,
    init_db,
    open_db,
    run_with_retry,
    upsert,
    verify_integrity,
    write_transaction,
)


class TestConcurrentWrites(unittest.TestCase):
    def test_run_with_retry_recovers_from_transient_busy(self):
        attempts = {"n": 0}

        def flaky():
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise sqlite3.OperationalError("database is locked")
            return "ok"

        self.assertEqual(run_with_retry(flaky, retries=4, base_delay_s=0.001), "ok")
        self.assertEqual(attempts["n"], 3)

    def test_multithreaded_writes_no_data_loss_no_deadlock(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "mt.db")
            init_db(db).close()
            errors: list[Exception] = []

            def worker(tid: int) -> None:
                try:
                    with open_db(db) as conn:
                        for j in range(10):
                            day = f"2026-{tid + 1:02d}-{j + 1:02d}"
                            write_transaction(
                                conn,
                                lambda c, d=day: upsert(c, {"date": d, "sleep_h": 7.5}),
                            )
                except Exception as e:
                    errors.append(e)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)

            self.assertEqual(errors, [])
            with open_db(db) as conn:
                self.assertEqual(count(conn), 60)
            ok, detail = verify_integrity(db)
            self.assertTrue(ok, detail)

    def test_multiprocess_writes_no_data_loss_no_deadlock(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "mp.db")
            init_db(db).close()

            script = (
                "import sys; "
                "from review_tool.storage.db import open_db, upsert, write_transaction; "
                "db, pid = sys.argv[1], int(sys.argv[2]); "
                "conn_cm = open_db(db); "
                "conn = conn_cm.__enter__(); "
                "[write_transaction(conn, lambda c, j=j: upsert(c, {'date': f'2026-{pid:02d}-{j+1:02d}', 'sleep_h': 7.0})) for j in range(8)]; "
                "conn_cm.__exit__(None, None, None)"
            )
            procs = [
                subprocess.Popen([sys.executable, "-c", script, db, str(p)])
                for p in range(1, 5)
            ]
            for proc in procs:
                rc = proc.wait(timeout=30)
                self.assertEqual(rc, 0)

            with open_db(db) as conn:
                self.assertEqual(count(conn), 32)
            ok, detail = verify_integrity(db)
            self.assertTrue(ok, detail)


if __name__ == "__main__":
    unittest.main()
