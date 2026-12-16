"""LP-N1：学习路径单元勾选写操作。

锁死：
1. 只读启动不挂 /api/paths/{key}/toggle（404）。
2. dry_run=true 零写盘，返回行级 diff。
3. dry_run=false 写前备份 + 写后 parse_curriculum 回读；失败回滚。
4. 单行替换无副作用（其它行字节不变）。
5. WriteFlow path_toggle：sha 过期 → 409 stale_plan。
"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from review_tool.api import write_ops as wo
from review_tool.api.queries import QueryError
from review_tool.api.writes.base import TokenStore, registered_actions
from review_tool.core.curriculum import parse_curriculum
from tests.api.test_life_api import BASE, HAVE_WEB

if HAVE_WEB:
    from fastapi.testclient import TestClient

    from review_tool.api.app import create_app
    from review_tool.api.routers import default_routers
    from review_tool.api.routes_write import build_router

CURRICULUM = """---
path: demo
label: 演示
status: active
start: 2026-12-01
weekly_hours: 4
---

## M01 基础 ｜ 先修：无
- [x] U01 甲 ｜ 1h ｜ 书
- [ ] U02 乙 ｜ 1h ｜ 书 ⟲
- [ ] U03 丙 ｜ 1h ｜ 书

## M02 进阶 ｜ 先修：M01
- [ ] U01 丁 ｜ 2h ｜ 书
"""


def _scaffold(root: str, key: str = "demo") -> str:
    d = os.path.join(root, key)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "02-课程体系.md")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(CURRICULUM)
    return path


class PathsWriteCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.bak = tempfile.mkdtemp()
        self.cpath = _scaffold(self.root)
        self.tokens = TokenStore()
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(self.bak, ignore_errors=True))

    def _sha(self) -> str:
        return Path(self.cpath).read_bytes()


class TestTogglePathUnit(PathsWriteCase):
    def test_registered(self):
        self.assertIn("path_toggle", registered_actions())

    def test_dry_run_no_write(self):
        before = self._sha()
        out = wo.toggle_path_unit(
            "demo", "M01", "U03", done=True, dry_run=True, paths_dir=self.root
        )
        self.assertTrue(out["dry_run"])
        self.assertTrue(out["changed"])
        self.assertFalse(out["written"])
        self.assertEqual(out["diff"]["before"], "- [ ] U03 丙 ｜ 1h ｜ 书")
        self.assertIn("[x]", out["diff"]["after"])
        self.assertEqual(self._sha(), before)

    def test_apply_backup_and_reread(self):
        before_lines = Path(self.cpath).read_text(encoding="utf-8").splitlines()
        out = wo.toggle_path_unit(
            "demo",
            "M01",
            "U03",
            done=True,
            dry_run=False,
            paths_dir=self.root,
            backup_dir=self.bak,
        )
        self.assertTrue(out["written"])
        self.assertTrue(out["backup"])
        self.assertTrue(os.path.isfile(out["backup"]))
        text = Path(self.cpath).read_text(encoding="utf-8")
        cur = parse_curriculum(text)
        u03 = cur["modules"][0]["units"][2]
        self.assertTrue(u03["done"])
        # 单行无副作用
        after_lines = text.splitlines()
        for a, b in zip(before_lines, after_lines, strict=True):
            if "U03" in a:
                self.assertNotEqual(a, b)
            else:
                self.assertEqual(a, b)

    def test_rollback_on_readback_failure(self):
        original = Path(self.cpath).read_text(encoding="utf-8")

        def boom(_text):
            raise QueryError(500, "readback_failed", "forced")

        with mock.patch(
            "review_tool.core.curriculum.parse_curriculum", side_effect=boom
        ):
            with self.assertRaises(QueryError) as cm:
                wo.toggle_path_unit(
                    "demo",
                    "M01",
                    "U03",
                    done=True,
                    dry_run=False,
                    paths_dir=self.root,
                    backup_dir=self.bak,
                )
        self.assertEqual(cm.exception.code, "readback_failed")
        self.assertEqual(Path(self.cpath).read_text(encoding="utf-8"), original)

    def test_not_found(self):
        with self.assertRaises(QueryError) as cm:
            wo.toggle_path_unit(
                "nope", "M01", "U01", done=True, paths_dir=self.root
            )
        self.assertEqual(cm.exception.status, 404)

    def test_plan_confirm_and_stale(self):
        plan = wo.plan_path_toggle(
            self.tokens, "demo", "M01", "U02", redo=False, paths_dir=self.root
        )
        self.assertEqual(plan["action"], "path_toggle")
        self.assertTrue(plan["preview"]["changed"])
        # stale: mutate file before confirm
        Path(self.cpath).write_text(CURRICULUM + "\n", encoding="utf-8")
        with self.assertRaises(QueryError) as cm:
            wo.confirm(self.tokens, plan["token"], backup_dir=self.bak)
        self.assertEqual(cm.exception.code, "stale_plan")

        plan2 = wo.plan_path_toggle(
            self.tokens, "demo", "M01", "U02", redo=False, paths_dir=self.root
        )
        out = wo.confirm(self.tokens, plan2["token"], backup_dir=self.bak)
        self.assertTrue(out["result"]["written"])
        cur = parse_curriculum(Path(self.cpath).read_text(encoding="utf-8"))
        self.assertFalse(cur["modules"][0]["units"][1]["redo"])


@unittest.skipUnless(HAVE_WEB, "未安装 web extra")
class TestPathToggleRoutes(PathsWriteCase):
    def test_absent_when_readonly(self):
        dist = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(dist, ignore_errors=True))
        Path(os.path.join(dist, "index.html")).write_text("<html></html>", encoding="utf-8")
        app = create_app(
            dist_dir=dist,
            write_enabled=False,
            extra_routers=default_routers(write_enabled=False),
        )
        c = TestClient(app, base_url=BASE)
        r = c.post(
            "/api/paths/demo/toggle",
            json={"module_id": "M01", "unit_id": "U03", "done": True},
        )
        self.assertEqual(r.status_code, 404)

    def test_dry_run_and_apply_routes(self):
        dist = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(dist, ignore_errors=True))
        Path(os.path.join(dist, "index.html")).write_text("<html></html>", encoding="utf-8")
        router = build_router(backup_dir=self.bak, paths_dir=self.root)
        app = create_app(dist_dir=dist, write_enabled=True, extra_routers=[router])
        c = TestClient(app, base_url=BASE)
        before = self._sha()
        r = c.post(
            "/api/paths/demo/toggle",
            json={"module_id": "M01", "unit_id": "U03", "done": True, "dry_run": True},
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["dry_run"])
        self.assertEqual(self._sha(), before)

        r2 = c.post(
            "/api/paths/demo/toggle",
            json={"module_id": "M01", "unit_id": "U03", "done": True, "dry_run": False},
        )
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertTrue(r2.json()["written"])
        cur = parse_curriculum(Path(self.cpath).read_text(encoding="utf-8"))
        self.assertTrue(cur["modules"][0]["units"][2]["done"])

        plan = c.post(
            "/api/write/path-toggle/plan",
            json={"key": "demo", "module_id": "M01", "unit_id": "U02", "done": True},
        )
        self.assertEqual(plan.status_code, 200, plan.text)
        self.assertEqual(plan.json()["action"], "path_toggle")


if __name__ == "__main__":
    unittest.main()
