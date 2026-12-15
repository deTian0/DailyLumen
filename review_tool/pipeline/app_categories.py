"""加载应用分类映射（pipeline 层；core 保持零 I/O）。"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any

from ..config import LOCAL_DIR
from ..core.app_category import EMPTY_MAPPING


def app_categories_path() -> str:
    return os.path.join(LOCAL_DIR, "app_categories.json")


def load_app_category_mapping(path: str | None = None) -> Mapping[str, str]:
    """读 ``local/app_categories.json``；缺失/损坏时返回空映射。"""
    p = path or app_categories_path()
    if not os.path.isfile(p):
        return EMPTY_MAPPING
    try:
        with open(p, encoding="utf-8") as f:
            data: Any = json.load(f)
    except (OSError, json.JSONDecodeError):
        return EMPTY_MAPPING
    if not isinstance(data, dict):
        return EMPTY_MAPPING
    out: dict[str, str] = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
            out[k.strip()] = v.strip()
    return out
