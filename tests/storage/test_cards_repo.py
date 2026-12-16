"""cards_repo + cards_sync（LP-N2）。"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest

from review_tool.pipeline.cards_sync import sync_all_cards, sync_path_cards
from review_tool.storage import cards_repo
from review_tool.storage.db import init_db

CURRICULUM = """---
path: demo
label: 演示
status: active
start: 2026-12-01
weekly_hours: 4
---

## M01 基础 ｜ 先修：无
- [x] U01 甲 ｜ 1h ｜ 书
- [ ] U02 乙 ｜ 1h ｜ 书
"""

NOTE = """# M01-U01 甲

## 卡片

### 卡片 1

- **问**：什么是机会成本？
- **答**：为得到某物而放弃的最高价值。

### 卡片 2

- **问**：边际是什么意思？
- **答**：多做一单位带来的增量。
"""


def _scaffold(root: str) -> None:
    d = os.path.join(root, "demo")
    notes = os.path.join(d, "笔记")
    os.makedirs(notes, exist_ok=True)
    with open(os.path.join(d, "02-课程体系.md"), "w", encoding="utf-8") as f:
        f.write(CURRICULUM)
    with open(os.path.join(notes, "M01-U01-甲.md"), "w", encoding="utf-8") as f:
        f.write(NOTE)
    with open(os.path.join(notes, "单元笔记模板.md"), "w", encoding="utf-8") as f:
        f.write("# 模板\n## 卡片\n")


class TestCardsRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.db = os.path.join(self.tmp, "t.db")
        self.conn = init_db(self.db)
        self.addCleanup(self.conn.close)

    def test_upsert_review_archive(self):
        card = {
            "card_key": "demo:M01-U01:abc12345",
            "path_key": "demo",
            "unit_id": "M01-U01",
            "question": "什么是机会成本？",
            "answer": "放弃的最高价值",
            "source_file": "笔记/M01-U01.md",
        }
        got = cards_repo.upsert_card(self.conn, card, as_of="2026-12-16")
        self.assertEqual(got["stage"], 0)
        self.assertEqual(got["due_date"], "2026-12-16")
        self.assertEqual(got["archived"], 0)

        out = cards_repo.review_card(
            self.conn, card["card_key"], "会", reviewed_on="2026-12-16"
        )
        self.assertEqual(out["next_stage"], 1)
        # 升到 stage=1 → 间隔 CARD_INTERVALS[1]=3 天
        self.assertEqual(out["card"]["due_date"], "2026-12-19")
        self.assertEqual(out["card"]["streak"], 1)
        reviews = cards_repo.list_reviews(self.conn, card["card_key"])
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]["rating"], "会")

        # 同步正文保留复习状态
        card["answer"] = "更新后的答案"
        got2 = cards_repo.upsert_card(self.conn, card, as_of="2026-12-16")
        self.assertEqual(got2["stage"], 1)
        self.assertEqual(got2["answer"], "更新后的答案")

        n = cards_repo.archive_missing(self.conn, "demo", set())
        self.assertEqual(n, 1)
        self.assertEqual(cards_repo.get_card(self.conn, card["card_key"])["archived"], 1)
        with self.assertRaises(ValueError):
            cards_repo.review_card(self.conn, card["card_key"], "会")

    def test_list_due_filters(self):
        for i, q in enumerate(["问A", "问B"]):
            cards_repo.upsert_card(
                self.conn,
                {
                    "card_key": f"demo:U01:h{i}",
                    "path_key": "demo",
                    "unit_id": "U01",
                    "question": q,
                    "answer": "a",
                    "source_file": "f.md",
                    "due_date": "2026-12-10" if i == 0 else "2026-12-20",
                },
                as_of="2026-12-16",
                preserve_review_state=False,
            )
        # 上面 upsert 对新卡会用 initial due=as_of；强制改 due
        self.conn.execute(
            "UPDATE learning_cards SET due_date='2026-12-10' WHERE card_key='demo:U01:h0'"
        )
        self.conn.execute(
            "UPDATE learning_cards SET due_date='2026-12-20' WHERE card_key='demo:U01:h1'"
        )
        due = cards_repo.list_due(self.conn, path_key="demo", as_of="2026-12-16")
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["card_key"], "demo:U01:h0")
        self.assertEqual(cards_repo.count_due(self.conn, path_key="demo", as_of="2026-12-16"), 1)


class TestCardsSync(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        _scaffold(self.tmp)
        self.db = os.path.join(self.tmp, "t.db")
        self.conn = init_db(self.db)
        self.addCleanup(self.conn.close)

    def test_sync_path_and_archive(self):
        r = sync_path_cards(
            self.conn, "demo", root=self.tmp, as_of="2026-12-16"
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["upserted"], 2)
        self.assertEqual(r["cards"], 2)
        due = cards_repo.list_due(self.conn, path_key="demo", as_of="2026-12-16")
        self.assertEqual(len(due), 2)

        # 删掉一张问句 → 再同步应归档
        notes = os.path.join(self.tmp, "demo", "笔记", "M01-U01-甲.md")
        with open(notes, "w", encoding="utf-8") as f:
            f.write(
                "## 卡片\n\n### 卡片 1\n\n- **问**：什么是机会成本？\n- **答**：仍在。\n"
            )
        r2 = sync_path_cards(
            self.conn, "demo", root=self.tmp, as_of="2026-12-16"
        )
        self.assertEqual(r2["cards"], 1)
        self.assertEqual(r2["archived"], 1)
        active = cards_repo.list_by_path(self.conn, "demo")
        self.assertEqual(len(active), 1)

    def test_sync_all_and_missing_path(self):
        all_r = sync_all_cards(self.conn, root=self.tmp, as_of="2026-12-16")
        self.assertTrue(all_r["ok"])
        self.assertGreaterEqual(all_r["upserted"], 2)
        miss = sync_path_cards(self.conn, "nope", root=self.tmp)
        self.assertFalse(miss["ok"])
        self.assertEqual(miss["error"], "not_found")


if __name__ == "__main__":
    unittest.main()
