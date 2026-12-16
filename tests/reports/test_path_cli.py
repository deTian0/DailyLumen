"""reports.path CLI 测试（LP-C7）。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from review_tool import __main__ as cli
from review_tool.reports import path as path_mod

CURRICULUM = """---
path: demo
label: 演示
aliases: [demo-alias]
status: active
start: 2026-12-01
weekly_hours: 4
---

## M01 基础 ｜ 先修：无
- [x] U01 甲 ｜ 1h ｜ x
- [ ] U02 乙 ｜ 1h ｜ x ⟲
## M02 进阶 ｜ 先修：M01
- [ ] U01 丙 ｜ 2h ｜ x
"""


def _write_curriculum(root: str, text: str = CURRICULUM, dirname: str = "demo") -> str:
    d = Path(root) / dirname
    d.mkdir(parents=True, exist_ok=True)
    p = d / "02-课程体系.md"
    p.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
    return str(d)


class TestPathCli(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        _write_curriculum(self.root)

    def tearDown(self):
        for base, dirs, files in os.walk(self.root, topdown=False):
            for f in files:
                os.remove(os.path.join(base, f))
            for d in dirs:
                os.rmdir(os.path.join(base, d))
        os.rmdir(self.root)

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = path_mod.main(["--root", self.root, "--as-of", "2026-12-15", *argv])
        return rc, out.getvalue(), err.getvalue()

    def test_list_and_show_json(self):
        rc, out, _ = self._run(["list", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["paths"][0]["key"], "demo")
        rc, out, _ = self._run(["show", "demo", "--json"])
        self.assertEqual(rc, 0)
        show = json.loads(out)
        self.assertEqual(show["progress"]["units_done"], 1)
        self.assertTrue(show["next_units"][0]["redo"])

    def test_next_and_check(self):
        rc, out, _ = self._run(["next", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["paths"][0]["units"][0]["id"], "U02")
        rc, out, _ = self._run(["check", "--json"])
        self.assertEqual(rc, 0)
        chk = json.loads(out)
        self.assertTrue(chk["ok"])

    def test_check_errors_exit_1(self):
        bad = CURRICULUM.replace("先修：无", "先修：M99")
        _write_curriculum(self.root, bad, dirname="bad")
        # also keep demo; check all
        rc, out, _ = self._run(["check", "bad", "--json"])
        self.assertEqual(rc, 1)
        data = json.loads(out)
        self.assertFalse(data["ok"])

    def test_new_and_refuse_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = path_mod.main(["--root", td, "new", "宏观", "--key", "econ", "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["ok"])
            self.assertTrue(os.path.isdir(payload["path"]))
            out2, err2 = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
                rc2 = path_mod.main(["--root", td, "new", "宏观", "--key", "econ", "--json"])
            self.assertEqual(rc2, 1)

    def test_route_registered(self):
        self.assertIn("path", cli.ROUTES)
        self.assertTrue(cli.ROUTES["path"][1].startswith("path "))
        text = cli.usage()
        self.assertIn("path ", text)
        self.assertIn("sync-weread", cli.ROUTES["path"][1])
        self.assertIn("quiz", cli.ROUTES["path"][1])
        self.assertIn("review-draft", cli.ROUTES["path"][1])
        self.assertIn("stats", cli.ROUTES["path"][1])

    def test_sync_weread_soft_fail_rc0(self):
        # 选材表 + mock soft-fail
        mat = (
            "| 模块 | 角色 | 材料 | 版本/译者或讲者 | 链接 | 核实日期 | 微信读书 | 替代方案 |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
            "| M01 | 主 | 某书 | | | 未核实 | 未查 | |\n"
        )
        Path(self.root, "demo", "选材表.md").write_bytes(mat.encode("utf-8"))

        class _Boom:
            def notebooks(self, *a, **k):
                from review_tool.integrations.weread import CredError

                raise CredError("missing")

            def bookmarklist(self, *a, **k):
                raise AssertionError("should not call")

        from review_tool.pipeline import weread_archive as wa

        orig = wa.client_from_settings
        wa.client_from_settings = lambda **kw: _Boom()  # type: ignore[assignment]
        try:
            rc, out, _ = self._run(["sync-weread", "demo", "--json"])
        finally:
            wa.client_from_settings = orig  # type: ignore[assignment]
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertTrue(data.get("soft_fail"))

    def test_stats_coefficient(self):
        from review_tool.storage.db import init_db, upsert_learning_log

        db_path = os.path.join(self.root, "stats.db")
        conn = init_db(db_path)
        try:
            upsert_learning_log(conn, {
                "date": "2026-12-10",
                "topic_key": "demo",
                "topic": "演示",
                "minutes": 90,
                "src": "self",
                "artifact": None,
            })
            # alias key also counted
            upsert_learning_log(conn, {
                "date": "2026-12-11",
                "topic_key": "demo-alias",
                "topic": "演示别名",
                "minutes": 30,
                "src": "self",
                "artifact": None,
            })
            conn.commit()
            data = path_mod.collect_stats("demo", conn, root=self.root)
        finally:
            conn.close()
        self.assertIsNotNone(data)
        self.assertEqual(data["planned_h"], 1.0)  # one done unit @ 1h
        self.assertEqual(data["actual_h"], 2.0)  # 120 min
        self.assertEqual(data["coefficient"], 2.0)
        text = path_mod.render_stats(data)
        self.assertIn("估算系数", text)
        self.assertNotIn("落后", text)

        # CLI with patched init_db
        from review_tool.storage import db as db_mod

        orig = db_mod.init_db
        db_mod.init_db = lambda path=None, **kw: orig(db_path)  # type: ignore[assignment]
        try:
            rc, out, err = self._run(["stats", "demo", "--json"])
        finally:
            db_mod.init_db = orig  # type: ignore[assignment]
        self.assertEqual(rc, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["coefficient"], 2.0)


if __name__ == "__main__":
    unittest.main()
