"""core.weread_archive 纯规则单测（零 I/O，LP-N3）。"""
from __future__ import annotations

import unittest

from review_tool.core.weread_archive import (
    append_highlights,
    existing_weread_ids,
    extract_book_id,
    format_highlight_block,
    parse_material_table,
    safe_title,
)

TABLE = """# 选材表

| 模块 | 角色 | 材料 | 版本/译者或讲者 | 链接 | 核实日期 | 微信读书 | 替代方案 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| M01 | 主 | 经济学原理 | 曼昆 | https://weread.qq.com/web/reader/abc123def | 2026-01-01 | 已上架 | — |
| M01 | 辅 | | | | 未核实 | | |
| M02 | 主 | 国富论 | 斯密 | （待填） | 未核实 | bookXYZ999 | 公开课 |
| M02 | 辅 | 无关公开课视频 | — | https://example.com | 未核实 | 未查 | — |
"""


class TestParseMaterialTable(unittest.TestCase):
    def test_rows_and_book_id(self):
        rows = parse_material_table(TABLE)
        titles = [r["title"] for r in rows]
        self.assertEqual(titles, ["经济学原理", "国富论", "无关公开课视频"])
        self.assertEqual(rows[0]["module_id"], "M01")
        self.assertEqual(rows[0]["book_id"], "abc123def")
        self.assertEqual(rows[1]["book_id"], "bookXYZ999")
        self.assertIsNone(rows[2]["book_id"])

    def test_empty_and_garbage(self):
        self.assertEqual(parse_material_table(""), [])
        self.assertEqual(parse_material_table("| a | b |\n| --- | --- |\n"), [])


class TestFormatAndIds(unittest.TestCase):
    def test_format_contains_marker(self):
        block = format_highlight_block(
            "bm-1", "第一行\n第二行", chapter="Ch1", create_time=1704067200
        )
        self.assertIn("<!-- weread:bm-1 -->", block)
        self.assertIn("> 第一行", block)
        self.assertIn("章节：Ch1", block)

    def test_existing_ids(self):
        text = "手写\n<!-- weread:a -->\nx\n<!-- weread:b -->\n"
        self.assertEqual(existing_weread_ids(text), {"a", "b"})

    def test_extract_and_safe_title(self):
        self.assertEqual(
            extract_book_id("https://weread.qq.com/web/bookDetail/deadbeef01"),
            "deadbeef01",
        )
        self.assertEqual(safe_title("a/b:c?"), "a_b_c")


class TestAppendIdempotent(unittest.TestCase):
    def test_append_twice_and_handwritten_intact(self):
        handwritten = "# 笔记\n\n这是手写段落，勿动。\n\n更多手写。\n"
        b1 = format_highlight_block("id-1", "划线甲")
        b2 = format_highlight_block("id-2", "划线乙")
        text1, info1 = append_highlights(handwritten, [b1, b2])
        self.assertEqual(info1["added"], 2)
        self.assertTrue(info1["section_created"])
        self.assertTrue(text1.startswith(handwritten.rstrip("\n")))
        self.assertIn("这是手写段落，勿动。", text1)

        text2, info2 = append_highlights(text1, [b1, b2])
        self.assertEqual(info2["added"], 0)
        self.assertEqual(text2, text1)

        # new id only
        b3 = format_highlight_block("id-3", "划线丙")
        text3, info3 = append_highlights(text2, [b1, b3])
        self.assertEqual(info3["added"], 1)
        self.assertIn("<!-- weread:id-3 -->", text3)
        # 手写仍在段前
        prefix = handwritten.rstrip("\n")
        self.assertTrue(text3.startswith(prefix))

    def test_existing_section_append(self):
        base = "# x\n\n手写\n\n## 微信读书摘录\n\n<!-- weread:old -->\n> 旧\n"
        block = format_highlight_block("new", "新")
        out, info = append_highlights(base, [block])
        self.assertEqual(info["added"], 1)
        self.assertFalse(info["section_created"])
        self.assertIn("手写", out.split("## 微信读书摘录")[0])


if __name__ == "__main__":
    unittest.main()
