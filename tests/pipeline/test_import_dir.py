"""P4.4: import_dir 扫描 / 去重 / failed 搬运。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from review_tool.pipeline import import_dir as idir
from review_tool.storage import source_repo as sr
from review_tool.storage.db import init_db


class TestImportDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "import"
        idir.ensure_import_tree(self.root)
        self.db = os.path.join(self.tmp.name, "t.db")
        self.conn = init_db(self.db)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _put(self, name: str, data: bytes | str):
        p = self.root / name
        if isinstance(data, str):
            p.write_text(data, encoding="utf-8")
        else:
            p.write_bytes(data)
        return p

    def test_unrecognized_moves_to_failed(self):
        p = self._put("notes.txt", "hello")
        res = idir.scan_import_dir(self.root, conn=self.conn, check_stable=False)
        self.assertEqual(res.candidates, [])
        self.assertEqual(len(res.failed), 1)
        self.assertFalse(p.exists())
        dest = Path(res.failed[0]["dest"])
        self.assertTrue(dest.exists())
        self.assertTrue(Path(str(dest) + ".error.txt").exists())
        self.assertIn("无法识别", Path(str(dest) + ".error.txt").read_text(encoding="utf-8"))

    def test_json_candidate_and_duplicate_skip(self):
        body = '{"date":"2099-01-06","sleep_h":7}'
        self._put("day.json", body)
        res = idir.scan_import_dir(self.root, conn=self.conn, check_stable=False)
        self.assertEqual(len(res.candidates), 1)
        self.assertEqual(res.candidates[0].importer.name, "generic_json")
        digest = res.candidates[0].file_hash
        # 模拟已成功导入
        sr.log_import(
            self.conn, file_hash=digest, file_name="day.json",
            importer="generic_json", status="ok", record_count=1,
        )
        self.conn.commit()
        # 再放同内容另一文件名
        p2 = self._put("day_copy.json", body)
        res2 = idir.scan_import_dir(self.root, conn=self.conn, check_stable=False)
        self.assertTrue(any(s["reason"] == "duplicate_hash" for s in res2.skipped))
        self.assertTrue(p2.exists())  # skip 不搬

    def test_size_changing_deferred(self):
        p = self._put("growing.json", "{")

        def unstable(path, **kw):
            return False

        with mock.patch.object(idir, "_is_stable", side_effect=unstable):
            res = idir.scan_import_dir(self.root, conn=self.conn, check_stable=True)
        self.assertEqual(len(res.deferred), 1)
        self.assertEqual(res.deferred[0]["reason"], "size_changing")
        self.assertTrue(p.exists())

    def test_permission_error_no_crash(self):
        self._put("x.json", '{"date":"2099-01-01","sleep_h":1}')
        with mock.patch.object(idir, "file_sha256", side_effect=OSError("denied")):
            res = idir.scan_import_dir(self.root, conn=self.conn, check_stable=False)
        self.assertTrue(any(f["code"] == "os_error" for f in res.failed))

    def test_watch_stops(self):
        calls = {"n": 0}

        def once(result):
            calls["n"] += 1

        def stop():
            return calls["n"] >= 2

        idir.watch_import_dir(
            self.root, interval_s=0.05, once=once, should_stop=stop,
            conn=self.conn, check_stable=False,
        )
        self.assertGreaterEqual(calls["n"], 2)


if __name__ == "__main__":
    unittest.main()
