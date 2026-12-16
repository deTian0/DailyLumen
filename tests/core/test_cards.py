"""core.cards 纯规则单测（LP-N2）；覆盖率目标 ≥95%。"""
from __future__ import annotations

import unittest

from review_tool.core import cards as c

SAMPLE = """# M01-U02 供给曲线

## 问题先行（5m）

1. 什么是供给？

## 卡片

### 卡片 1

- **问**：供给曲线为什么向右上方倾斜？
- **答**：价格上升，生产者愿意供给更多。

### 卡片 2

- **问**：什么是均衡价格？
- **答**：供给等于需求时的价格。

### 卡片 3

- **问**：
- **答**：空问应被丢弃

## 联系现实（5m）

- 房租
"""


class TestParseCards(unittest.TestCase):
    def test_section_body_and_parse(self):
        cards = c.parse_cards_section(
            SAMPLE, path_key="macro", unit_id="M01-U02", source_file="M01-U02.md"
        )
        self.assertEqual(len(cards), 2)
        self.assertEqual(cards[0]["path_key"], "macro")
        self.assertEqual(cards[0]["unit_id"], "M01-U02")
        self.assertIn("供给曲线", cards[0]["question"])
        self.assertIn("均衡价格", cards[1]["question"])
        self.assertTrue(cards[0]["card_key"].startswith("macro:M01-U02:"))
        self.assertEqual(len(cards[0]["card_key"].split(":")[-1]), 8)

    def test_stable_key_ignores_answer_and_whitespace(self):
        a = c.make_card_key("p", "U01", "  什么是 GDP？  ")
        b = c.make_card_key("p", "U01", "什么是 GDP？")
        self.assertEqual(a, b)
        # 改答不换键：键只依赖问句
        self.assertEqual(
            c.hash8("什么是 GDP？"),
            c.make_card_key("p", "U01", "什么是 GDP？").split(":")[-1],
        )

    def test_parse_note_infers_unit_from_filename(self):
        cards = c.parse_note_cards(
            SAMPLE, path_key="macro", source_file="笔记/M01-U02-supply.md"
        )
        self.assertEqual(cards[0]["unit_id"], "M01-U02")

    def test_unit_id_from_filename_variants(self):
        self.assertEqual(c.unit_id_from_filename("M1-U3-foo.md"), "M01-U03")
        self.assertEqual(c.unit_id_from_filename("note-U12.md"), "U12")
        self.assertEqual(c.unit_id_from_filename("readme.md"), "")

    def test_empty_and_missing_section(self):
        self.assertEqual(c.section_body("## 其它\n"), "")
        self.assertEqual(
            c.parse_cards_section("无卡片", path_key="p", unit_id="U01"), []
        )

    def test_duplicate_questions_deduped(self):
        text = """## 卡片

### 卡片 1

- **问**：同一问
- **答**：a

### 卡片 2

- **问**：同一问
- **答**：b
"""
        cards = c.parse_cards_section(text, path_key="p", unit_id="U01")
        self.assertEqual(len(cards), 1)

    def test_qa_english_labels(self):
        text = """## 卡片

### Card 1

- **Q**: What is CPI?
- **A**: Consumer price index.
"""
        cards = c.parse_cards_section(text, path_key="p", unit_id="U01")
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["question"], "What is CPI?")


class TestSrs(unittest.TestCase):
    def test_intervals(self):
        self.assertEqual(c.intervals(), [1, 3, 7, 16, 30])
        self.assertEqual(c.interval_days(0), 1)
        self.assertEqual(c.interval_days(4), 30)
        self.assertEqual(c.interval_days(99), 30)

    def test_next_stage_ratings(self):
        self.assertEqual(c.next_stage(0, "会"), 1)
        self.assertEqual(c.next_stage(3, "会"), 4)
        self.assertEqual(c.next_stage(4, "会"), 4)  # 封顶
        self.assertEqual(c.next_stage(2, "模糊"), 2)
        self.assertEqual(c.next_stage(3, "不会"), 0)

    def test_illegal_rating(self):
        with self.assertRaises(ValueError):
            c.next_stage(0, "maybe")

    def test_apply_rating_know(self):
        out = c.apply_rating(
            {"stage": 1, "streak": 2, "lapses": 0},
            "会",
            reviewed_on="2026-12-16",
        )
        self.assertEqual(out["prev_stage"], 1)
        self.assertEqual(out["next_stage"], 2)
        self.assertEqual(out["stage"], 2)
        self.assertEqual(out["streak"], 3)
        self.assertEqual(out["lapses"], 0)
        self.assertEqual(out["due_date"], "2026-12-23")  # +7
        self.assertEqual(out["last_reviewed"], "2026-12-16")

    def test_apply_rating_fuzzy_and_dont(self):
        fuzzy = c.apply_rating(
            {"stage": 2, "streak": 5, "lapses": 1},
            "模糊",
            reviewed_on="2026-12-16",
        )
        self.assertEqual(fuzzy["stage"], 2)
        self.assertEqual(fuzzy["streak"], 5)
        self.assertEqual(fuzzy["lapses"], 1)
        self.assertEqual(fuzzy["due_date"], "2026-12-23")  # stage2 → +7

        bad = c.apply_rating(
            {"stage": 3, "streak": 5, "lapses": 1},
            "不会",
            reviewed_on="2026-12-16",
        )
        self.assertEqual(bad["stage"], 0)
        self.assertEqual(bad["streak"], 0)
        self.assertEqual(bad["lapses"], 2)
        self.assertEqual(bad["due_date"], "2026-12-17")  # stage0 → +1

    def test_due_from_and_initial(self):
        self.assertEqual(c.due_from("2026-12-16", 0), "2026-12-17")
        init = c.initial_state(as_of="2026-12-16")
        self.assertEqual(init["stage"], 0)
        self.assertEqual(init["due_date"], "2026-12-16")
        self.assertIsNone(init["last_reviewed"])


if __name__ == "__main__":
    unittest.main()
