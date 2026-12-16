"""LP-N2：卡片 due 只读 API + review 写 API。"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest

from review_tool.pipeline.cards_sync import sync_path_cards
from review_tool.storage.db import init_db
from tests.api.test_life_api import BASE, HAVE_WEB

if HAVE_WEB:
    from fastapi.testclient import TestClient

    from review_tool.api.app import create_app
    from review_tool.api.routers import default_routers

CURRICULUM = """---
path: demo
label: 演示
status: active
start: 2026-12-01
weekly_hours: 4
---

## M01 基础 ｜ 先修：无
- [x] U01 甲 ｜ 1h ｜ 书
"""

NOTE = """## 卡片

### 卡片 1

- **问**：GDP 是什么？
- **答**：国内生产总值。
"""


@unittest.skipUnless(HAVE_WEB, "fastapi 未安装")
class TestCardsApi(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        d = os.path.join(self.root, "demo")
        notes = os.path.join(d, "笔记")
        os.makedirs(notes)
        with open(os.path.join(d, "02-课程体系.md"), "w", encoding="utf-8") as f:
            f.write(CURRICULUM)
        with open(os.path.join(notes, "M01-U01.md"), "w", encoding="utf-8") as f:
            f.write(NOTE)
        self.db = os.path.join(self.root, "t.db")
        conn = init_db(self.db)
        sync_path_cards(conn, "demo", root=self.root, as_of="2026-12-16")
        conn.close()

    def _ro_client(self):
        app = create_app(
            dist_dir=self.root,
            write_enabled=False,
            extra_routers=default_routers(
                db_path=self.db, write_enabled=False, paths_dir=self.root
            ),
        )
        return TestClient(app, base_url=BASE)

    def _rw_client(self):
        app = create_app(
            dist_dir=self.root,
            write_enabled=True,
            extra_routers=default_routers(
                db_path=self.db, write_enabled=True, paths_dir=self.root
            ),
        )
        return TestClient(app, base_url=BASE)

    def test_due_readonly(self):
        c = self._ro_client()
        r = c.get("/api/paths/demo/cards/due", params={"date": "2026-12-16"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["data"]["count"], 1)
        self.assertEqual(body["data"]["cards"][0]["question"], "GDP 是什么？")
        miss = c.get("/api/paths/nope/cards/due")
        self.assertEqual(miss.status_code, 404)

    def test_review_requires_write(self):
        c = self._ro_client()
        due = c.get("/api/paths/demo/cards/due", params={"date": "2026-12-16"}).json()
        key = due["data"]["cards"][0]["card_key"]
        r = c.post(f"/api/cards/{key}/review", json={"rating": "会"})
        self.assertEqual(r.status_code, 404)  # 路由未挂载

    def test_review_write(self):
        c = self._rw_client()
        due = c.get("/api/paths/demo/cards/due", params={"date": "2026-12-16"}).json()
        key = due["data"]["cards"][0]["card_key"]
        r = c.post(
            f"/api/cards/{key}/review",
            json={"rating": "会", "reviewed_on": "2026-12-16"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["rating"], "会")
        self.assertEqual(body["next_stage"], 1)
        self.assertEqual(body["card"]["due_date"], "2026-12-19")
        # 已不再到期
        due2 = c.get("/api/paths/demo/cards/due", params={"date": "2026-12-16"}).json()
        self.assertEqual(due2["data"]["count"], 0)
        bad = c.post(f"/api/cards/{key}/review", json={"rating": "maybe"})
        self.assertEqual(bad.status_code, 400)


if __name__ == "__main__":
    unittest.main()
