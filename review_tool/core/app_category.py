"""应用名 → 类别映射。

零 I/O：映射表由调用方传入（通常来自 ``local/app_categories.json``）；
core 不读文件、不内置个人应用清单。未命中返回 ``其它``。
类别建议：社交 / 视频 / 游戏 / 阅读 / 工具 / 其它（映射表可自定义）。
"""

from __future__ import annotations

from collections.abc import Mapping

DEFAULT_CATEGORY = "其它"

# 建议类别标签；映射值可自定义，不强制落在此集合内。
SUGGESTED_CATEGORIES: tuple[str, ...] = (
    "社交",
    "视频",
    "游戏",
    "阅读",
    "工具",
    "其它",
)

# 空映射占位：调用方应传入自有配置；仓库不塞个人清单。
EMPTY_MAPPING: Mapping[str, str] = {}


def categorize(app_name: str, mapping: Mapping[str, str]) -> str:
    """将应用名映射到类别；``mapping`` 未命中（或名为空）时返回 ``其它``。

    匹配规则：对 ``app_name`` 做首尾空白裁剪后精确查找；大小写敏感。
    ``mapping`` 的值原样返回（允许自定义类别名）。
    """
    if not isinstance(app_name, str):
        return DEFAULT_CATEGORY
    key = app_name.strip()
    if not key:
        return DEFAULT_CATEGORY
    category = mapping.get(key)
    if category is None:
        return DEFAULT_CATEGORY
    if not isinstance(category, str):
        return DEFAULT_CATEGORY
    cleaned = category.strip()
    return cleaned if cleaned else DEFAULT_CATEGORY
