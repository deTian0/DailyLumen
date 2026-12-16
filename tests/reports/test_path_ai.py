"""path_ai：月考 / 周检草稿（LP-N4）。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from review_tool.integrations.llm.base import LLMRequest, LLMResponse
from review_tool.integrations.llm.stub import StubLLMProvider
from review_tool.reports import path as path_mod
from review_tool.reports import path_ai

CURRICULUM = """---
path: demo
label: 演示
status: active
start: 2026-12-01
weekly_hours: 4
---

## M01 基础 ｜ 先修：无
- [x] U01 甲 ｜ 1h ｜ x
- [x] U02 乙 ｜ 1h ｜ x
- [ ] U03 丙 ｜ 1h ｜ x
"""

NOTE_U01 = """---
date: 2026-12-05
---

# M01-U01 甲

联系人邮箱 secret@example.com 手机 13812345678

## 输入笔记

- 供给与需求

## 没搞懂的

- 弹性怎么算
"""

NOTE_U02 = """---
date: 2026-12-10
---

# M01-U02 乙

## 输入笔记

- 机会成本

## 没搞懂的

- 沉没成本边界
"""


def _scaffold(root: str) -> str:
    d = Path(root) / "demo"
    d.mkdir(parents=True, exist_ok=True)
    (d / "02-课程体系.md").write_bytes(CURRICULUM.replace("\r\n", "\n").encode("utf-8"))
    notes = d / "笔记"
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "M01-U01.md").write_bytes(NOTE_U01.replace("\r\n", "\n").encode("utf-8"))
    (notes / "M01-U02.md").write_bytes(NOTE_U02.replace("\r\n", "\n").encode("utf-8"))
    (d / "周检.md").write_bytes("# 周检\n\n> 只增不改\n\n".encode())
    (d / "检验").mkdir(parents=True, exist_ok=True)
    return str(d)


class TestPathAiHelpers(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.path_dir = _scaffold(self.root)

    def tearDown(self):
        for base, dirs, files in os.walk(self.root, topdown=False):
            for f in files:
                os.remove(os.path.join(base, f))
            for d in dirs:
                os.rmdir(os.path.join(base, d))
        os.rmdir(self.root)

    def test_collect_month_notes_and_confused(self):
        from review_tool.pipeline.paths import load_path

        item = load_path("demo", root=self.root)
        assert item is not None
        notes = path_ai.collect_month_notes(
            item["dir"], item["curriculum"], "2026-12"
        )
        self.assertEqual(len(notes), 2)
        ids = {tuple(n["unit_ids"]) for n in notes}
        self.assertTrue(any("U01" in t for t in ids))

        confused = path_ai.collect_week_confused(
            item["dir"],
            week_start=__import__("datetime").date(2026, 12, 8),
            week_end=__import__("datetime").date(2026, 12, 14),
        )
        # U02 date 12-10 in week; U01 12-05 may be prior week
        names = {c["name"] for c in confused}
        self.assertIn("M01-U02.md", names)

    def test_redact_regression_phone_email_not_in_outbound(self):
        pack = path_ai.build_quiz_material_pack(
            key="demo",
            label="演示",
            month="2026-12",
            done_units=[{"module_id": "M01", "id": "U01", "name": "甲"}],
            notes=[
                {
                    "name": "M01-U01.md",
                    "unit_ids": ["U01"],
                    "date": "2026-12-05",
                    "excerpt": NOTE_U01,
                    "confused": "弹性怎么算",
                }
            ],
        )
        redacted = path_ai.redact_preview_text(pack)
        self.assertNotIn("13812345678", redacted)
        self.assertNotIn("secret@example.com", redacted)
        self.assertIn("[PHONE]", redacted)
        self.assertIn("[EMAIL]", redacted)

    def test_preview_zero_disk_write(self):
        exam_dir = Path(self.path_dir) / "检验"
        before = set(exam_dir.iterdir()) if exam_dir.is_dir() else set()
        weekly_before = (Path(self.path_dir) / "周检.md").read_bytes()

        q = path_ai.run_quiz(
            "demo",
            month="2026-12",
            preview=True,
            apply=False,
            mode="workbuddy",
            root=self.root,
        )
        self.assertTrue(q["ok"])
        self.assertTrue(q["preview"])
        self.assertFalse(q["written"])
        after = set(exam_dir.iterdir()) if exam_dir.is_dir() else set()
        self.assertEqual(before, after)

        r = path_ai.run_review_draft(
            "demo",
            preview=True,
            apply=False,
            mode="workbuddy",
            root=self.root,
            as_of="2026-12-15",
        )
        self.assertTrue(r["ok"])
        self.assertFalse(r["written"])
        self.assertEqual(weekly_before, (Path(self.path_dir) / "周检.md").read_bytes())

    def test_workbuddy_apply_writes_quiz_and_refuses_overwrite(self):
        q = path_ai.run_quiz(
            "demo",
            month="2026-12",
            preview=False,
            apply=True,
            mode="workbuddy",
            root=self.root,
        )
        self.assertTrue(q["ok"])
        self.assertTrue(q["written"])
        dest = Path(q["dest"])
        self.assertTrue(dest.is_file())
        text = dest.read_text(encoding="utf-8")
        self.assertIn("待人审", text)
        self.assertIn("dailylumen:llm-pending-review", text)
        self.assertIn("概念辨析", text)

        q2 = path_ai.run_quiz(
            "demo",
            month="2026-12",
            preview=False,
            apply=True,
            mode="workbuddy",
            root=self.root,
        )
        self.assertFalse(q2["ok"])
        self.assertEqual(q2.get("error"), "exists")

    def test_review_apply_appends(self):
        r = path_ai.run_review_draft(
            "demo",
            preview=False,
            apply=True,
            mode="workbuddy",
            root=self.root,
            as_of="2026-12-15",
        )
        self.assertTrue(r["ok"])
        self.assertTrue(r["written"])
        text = Path(r["dest"]).read_text(encoding="utf-8")
        self.assertIn("## 2026-12-15 周检", text)

        r2 = path_ai.run_review_draft(
            "demo",
            preview=False,
            apply=True,
            mode="workbuddy",
            root=self.root,
            as_of="2026-12-15",
        )
        self.assertFalse(r2["ok"])
        self.assertEqual(r2.get("error"), "exists")

    def test_deepseek_apply_requires_yes_send(self):
        calls: list[str] = []

        def complete_fn(req: LLMRequest, *, redact: bool) -> LLMResponse:
            calls.append("complete")
            return LLMResponse(text="# 2026-12 月考\n\n## 题目与作答\n\n1. x\n", provider="stub", model="s")

        stub = StubLLMProvider(complete_fn=complete_fn)
        rejected = path_ai.run_quiz(
            "demo",
            month="2026-12",
            preview=False,
            apply=True,
            yes_send=False,
            mode="deepseek",
            root=self.root,
            provider=stub,
        )
        self.assertFalse(rejected["ok"])
        self.assertEqual(rejected.get("error"), "payload_rejected")
        self.assertEqual(calls, [])
        self.assertNotIn("13812345678", rejected.get("redacted_payload") or "")

        ok = path_ai.run_quiz(
            "demo",
            month="2026-11",  # different month file
            preview=False,
            apply=True,
            yes_send=True,
            mode="deepseek",
            root=self.root,
            provider=stub,
        )
        self.assertTrue(ok["ok"])
        self.assertTrue(ok["written"])
        self.assertEqual(calls, ["complete"])

    def test_cli_quiz_preview_json(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = path_mod.main(
                [
                    "--root",
                    self.root,
                    "quiz",
                    "demo",
                    "--month",
                    "2026-12",
                    "--preview",
                    "--provider",
                    "workbuddy",
                    "--json",
                ]
            )
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertTrue(data["preview"])
        self.assertFalse(data["written"])
        self.assertNotIn("13812345678", data.get("redacted_payload") or "")


if __name__ == "__main__":
    unittest.main()
