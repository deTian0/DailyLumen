"""P0.7: app_category.categorize — 应用名 → 类别（映射由调用方传入）。"""

from __future__ import annotations

import unittest

from review_tool.core.app_category import (
    DEFAULT_CATEGORY,
    EMPTY_MAPPING,
    SUGGESTED_CATEGORIES,
    categorize,
)

# 合成用例映射：仅用于测试，不代表 core 默认个人清单。
_SAMPLE_MAPPING: dict[str, str] = {
    "微信": "社交",
    "QQ": "社交",
    "抖音": "视频",
    "Bilibili": "视频",
    "王者荣耀": "游戏",
    "微信读书": "阅读",
    "时钟": "工具",
    "设置": "工具",
}


class TestSuggestedCategories(unittest.TestCase):
    def test_contains_expected_labels(self):
        self.assertEqual(
            SUGGESTED_CATEGORIES,
            ("社交", "视频", "游戏", "阅读", "工具", "其它"),
        )
        self.assertEqual(DEFAULT_CATEGORY, "其它")
        self.assertIn(DEFAULT_CATEGORY, SUGGESTED_CATEGORIES)

    def test_empty_mapping_is_empty(self):
        self.assertEqual(dict(EMPTY_MAPPING), {})


class TestCategorizeHit(unittest.TestCase):
    def test_exact_hits(self):
        self.assertEqual(categorize("微信", _SAMPLE_MAPPING), "社交")
        self.assertEqual(categorize("王者荣耀", _SAMPLE_MAPPING), "游戏")
        self.assertEqual(categorize("微信读书", _SAMPLE_MAPPING), "阅读")
        self.assertEqual(categorize("抖音", _SAMPLE_MAPPING), "视频")
        self.assertEqual(categorize("时钟", _SAMPLE_MAPPING), "工具")

    def test_strips_whitespace_on_name(self):
        self.assertEqual(categorize("  微信  ", _SAMPLE_MAPPING), "社交")
        self.assertEqual(categorize("\t王者荣耀\n", _SAMPLE_MAPPING), "游戏")

    def test_custom_category_allowed(self):
        mapping = {"Notion": "生产力"}
        self.assertEqual(categorize("Notion", mapping), "生产力")


class TestCategorizeMiss(unittest.TestCase):
    def test_unknown_returns_其它(self):
        self.assertEqual(categorize("未知App", _SAMPLE_MAPPING), "其它")
        self.assertEqual(categorize("未知App", _SAMPLE_MAPPING), DEFAULT_CATEGORY)

    def test_empty_mapping_always_其它(self):
        self.assertEqual(categorize("微信", EMPTY_MAPPING), "其它")
        self.assertEqual(categorize("微信", {}), "其它")

    def test_empty_or_blank_name(self):
        self.assertEqual(categorize("", _SAMPLE_MAPPING), "其它")
        self.assertEqual(categorize("   ", _SAMPLE_MAPPING), "其它")

    def test_case_sensitive(self):
        # 映射键为 "Bilibili"；小写不命中
        self.assertEqual(categorize("bilibili", _SAMPLE_MAPPING), "其它")
        self.assertEqual(categorize("Bilibili", _SAMPLE_MAPPING), "视频")

    def test_non_str_name(self):
        self.assertEqual(categorize(None, _SAMPLE_MAPPING), "其它")  # type: ignore[arg-type]
        self.assertEqual(categorize(123, _SAMPLE_MAPPING), "其它")  # type: ignore[arg-type]

    def test_blank_or_non_str_category_value(self):
        mapping = {"X": "  ", "Y": 42}  # type: ignore[dict-item]
        self.assertEqual(categorize("X", mapping), "其它")
        self.assertEqual(categorize("Y", mapping), "其它")


if __name__ == "__main__":
    unittest.main()
