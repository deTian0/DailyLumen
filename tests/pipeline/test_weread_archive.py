"""pipeline.weread_archive 测试（全 mock，不触网，LP-N3）。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from review_tool.integrations.weread import CredError, WeReadError
from review_tool.pipeline.weread_archive import sync_path_weread

CURRICULUM = """---
path: demo
label: 演示
status: active
start: 2026-12-01
weekly_hours: 4
---

## M01 基础 ｜ 先修：无
- [ ] U01 甲 ｜ 1h ｜ 经济学原理
"""

MATERIAL = """# 选材表

| 模块 | 角色 | 材料 | 版本/译者或讲者 | 链接 | 核实日期 | 微信读书 | 替代方案 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| M01 | 主 | 经济学原理 | 曼昆 | | 2026-01-01 | | — |
| M02 | 主 | 失踪的书 | — | | 未核实 | 未查 | — |
"""


class _FakeClient:
    def __init__(self, *, fail: Exception | None = None):
        self.fail = fail
        self.bookmark_calls: list[str] = []

    def notebooks(self, count: int = 100, last_sort=None):
        if self.fail:
            raise self.fail
        return {
            "books": [
                {
                    "bookId": "bid-econ",
                    "book": {"title": "经济学原理", "bookId": "bid-econ"},
                    "noteCount": 2,
                    "sort": 100,
                }
            ],
            "hasMore": 0,
            "totalBookCount": 1,
            "totalNoteCount": 2,
        }

    def bookmarklist(self, book_id: str):
        self.bookmark_calls.append(book_id)
        return {
            "updated": [
                {
                    "bookmarkId": "bm-1",
                    "markText": "供给创造需求",
                    "chapterUid": 1,
                    "createTime": 1704067200,
                },
                {
                    "bookmarkId": "bm-2",
                    "markText": "机会成本",
                    "chapterUid": 2,
                    "createTime": 1704153600,
                },
            ],
            "chapters": [
                {"chapterUid": 1, "title": "导论"},
                {"chapterUid": 2, "title": "思维"},
            ],
        }


def _scaffold(root: str) -> str:
    d = Path(root) / "demo"
    d.mkdir(parents=True)
    (d / "02-课程体系.md").write_bytes(CURRICULUM.encode("utf-8"))
    (d / "选材表.md").write_bytes(MATERIAL.encode("utf-8"))
    (d / "笔记").mkdir()
    return str(d)


class TestSyncPathWeread(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path_dir = _scaffold(self.tmp)
        self.backup = tempfile.mkdtemp()

    def tearDown(self):
        for base, dirs, files in os.walk(self.tmp, topdown=False):
            for f in files:
                os.remove(os.path.join(base, f))
            for d in dirs:
                os.rmdir(os.path.join(base, d))
        os.rmdir(self.tmp)
        for base, dirs, files in os.walk(self.backup, topdown=False):
            for f in files:
                os.remove(os.path.join(base, f))
            for d in dirs:
                os.rmdir(os.path.join(base, d))
        os.rmdir(self.backup)

    def test_dry_run_no_write(self):
        client = _FakeClient()
        out = sync_path_weread(
            "demo", apply=False, root=self.tmp, client=client, backup_dir=self.backup
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["new_total"], 2)
        self.assertFalse(out["written"])
        notes = Path(self.path_dir) / "笔记"
        self.assertEqual(list(notes.glob("微信读书摘录-*.md")), [])

    def test_apply_idempotent_and_handwritten(self):
        client = _FakeClient()
        # seed handwritten archive file without markers
        dest = Path(self.path_dir) / "笔记" / "微信读书摘录-经济学原理.md"
        handwritten = "# 微信读书摘录 · 经济学原理\n\n我的手写心得：不要删我。\n\n"
        dest.write_bytes(handwritten.encode("utf-8"))

        out1 = sync_path_weread(
            "demo", apply=True, root=self.tmp, client=client, backup_dir=self.backup
        )
        self.assertEqual(out1["new_total"], 2)
        self.assertTrue(out1["written"])
        text = dest.read_text(encoding="utf-8")
        self.assertIn("我的手写心得：不要删我。", text)
        self.assertIn("<!-- weread:bm-1 -->", text)

        out2 = sync_path_weread(
            "demo", apply=True, root=self.tmp, client=client, backup_dir=self.backup
        )
        self.assertEqual(out2["new_total"], 0)
        self.assertFalse(out2["written"])
        text2 = dest.read_text(encoding="utf-8")
        self.assertEqual(text2, text)

    def test_soft_fail_cred(self):
        client = _FakeClient(fail=CredError("no key"))
        out = sync_path_weread(
            "demo", apply=True, root=self.tmp, client=client, backup_dir=self.backup
        )
        self.assertTrue(out["soft_fail"])
        self.assertTrue(out["ok"])
        self.assertIn("soft-fail", out["message"])

    def test_soft_fail_network(self):
        client = _FakeClient(fail=WeReadError("down"))
        out = sync_path_weread(
            "demo", apply=False, root=self.tmp, client=client, backup_dir=self.backup
        )
        self.assertTrue(out["soft_fail"])

    def test_missing_path(self):
        out = sync_path_weread("nope", root=self.tmp, client=_FakeClient())
        self.assertFalse(out["ok"])
        self.assertFalse(out["soft_fail"])


if __name__ == "__main__":
    unittest.main()
