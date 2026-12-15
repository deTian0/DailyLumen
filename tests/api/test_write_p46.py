"""Web 看板 P4.6：import_files 写操作。

锁死：
1. plan 扫描预览，不写 md / 不搬文件。
2. confirm 按 token 内候选写入；冲突字段按优先级保留。
3. 动作名 import_files；路由 POST /api/write/import-files/plan。
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from review_tool.api import write_ops as wo
from review_tool.api.writes.base import TokenStore, registered_actions
from review_tool.pipeline import import_dir as idir
from review_tool.storage.db import init_db
from tests.api.test_life_api import BASE, HAVE_WEB, _sha

if HAVE_WEB:
    from fastapi.testclient import TestClient

    from review_tool.api.app import create_app
    from review_tool.api.routes_write import build_router

SAMPLE_MD = """# 每日复盘 · 2099-01-06（星期二）

## 附录 · 系统数据

```data
日期: 2099-01-06
星期: 星期二
睡眠时长_h: 6.5
饮食热量_kcal:
手机屏幕_h:
```
"""


class TestImportFilesWrite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "import"
        idir.ensure_import_tree(self.root)
        self.md_dir = Path(self.tmp.name) / "md"
        self.md_dir.mkdir()
        self.md = self.md_dir / "2099-01-06.md"
        self.md.write_text(SAMPLE_MD, encoding="utf-8", newline="\n")
        self.db = os.path.join(self.tmp.name, "t.db")
        conn = init_db(self.db)
        conn.close()
        (self.root / "day.json").write_text(
            '{"date":"2099-01-06","sleep_h":8.0,"diet_kcal":1700}',
            encoding="utf-8",
        )
        self.tokens = TokenStore()

    def tearDown(self):
        self.tmp.cleanup()

    def test_registered(self):
        self.assertIn("import_files", registered_actions())

    def test_plan_preview_no_side_effects(self):
        md0, db0 = _sha(str(self.md)), _sha(self.db)
        with mock.patch(
            "review_tool.pipeline.import_apply.review_md_path",
            lambda _d: str(self.md),
        ):
            plan = wo.plan_import_files(
                self.tokens, import_dir=str(self.root), db_path=self.db,
            )
        self.assertEqual(plan["action"], "import_files")
        self.assertIn("--yes", plan["cli"])
        items = plan["preview"]["items"]
        self.assertEqual(len(items), 1)
        self.assertTrue(any(
            c["field"] == "sleep_h" for c in items[0].get("conflicts") or []
        ))
        self.assertEqual((_sha(str(self.md)), _sha(self.db)), (md0, db0))
        self.assertTrue((self.root / "day.json").is_file())

    def test_confirm_writes_respecting_priority(self):
        with mock.patch(
            "review_tool.pipeline.import_apply.review_md_path",
            lambda _d: str(self.md),
        ):
            plan = wo.plan_import_files(
                self.tokens, import_dir=str(self.root), db_path=self.db,
            )
            out = wo.confirm(self.tokens, plan["token"], db_path=self.db)
        self.assertEqual(out["action"], "import_files")
        self.assertEqual(out["result"]["written"], 1)
        text = self.md.read_text(encoding="utf-8")
        self.assertIn("饮食热量_kcal: 1700", text)
        self.assertIn("睡眠时长_h: 6.5", text)


@unittest.skipUnless(HAVE_WEB, "未安装 web extra")
class TestImportFilesRoute(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "import"
        idir.ensure_import_tree(self.root)
        self.md_dir = Path(self.tmp.name) / "md"
        self.md_dir.mkdir()
        self.md = self.md_dir / "2099-01-06.md"
        self.md.write_text(SAMPLE_MD, encoding="utf-8", newline="\n")
        self.db = os.path.join(self.tmp.name, "t.db")
        conn = init_db(self.db)
        conn.close()
        (self.root / "day.json").write_text(
            '{"date":"2099-01-06","sleep_h":8.0,"diet_kcal":1700}',
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_route(self):
        key = "p46-test-key"
        tokens = TokenStore()
        client = TestClient(
            create_app(
                dist_dir=".",
                write_enabled=True,
                web_key=key,
                extra_routers=[build_router(tokens=tokens, db_path=self.db)],
            ),
            base_url=BASE,
        )
        with mock.patch(
            "review_tool.pipeline.import_apply.review_md_path",
            lambda _d: str(self.md),
        ):
            r = client.post(
                "/api/write/import-files/plan",
                json={"import_dir": str(self.root)},
                headers={"X-DailyLumen-Key": key},
            )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["action"], "import_files")
        self.assertEqual(len(body["preview"]["items"]), 1)


if __name__ == "__main__":
    unittest.main()
