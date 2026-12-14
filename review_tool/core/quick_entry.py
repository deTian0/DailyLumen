"""D2: 一句话快速录入解析器（纯规则，零 I/O）。

示例输入：``"今天跑了5公里，睡了7.5小时，屏幕4小时，吃了1600大卡"``
→ 提取结构化契约字段（先预览确认再写盘/入库，绝不静默写）。
"""
from __future__ import annotations

import re
from typing import Any

_PATTERNS: list[tuple[str, re.Pattern[str], Any]] = [
    ("睡眠时长_h", re.compile(r"(?:睡了?|睡眠(?:时长)?)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:小时|h|H)"), float),
    ("睡眠质量", re.compile(r"睡眠质量\s*([0-9]{1,3})"), int),
    ("入睡时间", re.compile(r"(?:入睡(?:时间)?|睡于|([01]?\d|2[0-3])[:：]([0-5]\d)\s*睡)"), None),
    ("手机屏幕_h", re.compile(r"(?:屏幕|手机(?:屏幕)?)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:小时|h|H)"), float),
    ("深度工作_h", re.compile(r"(?:深度工作|专注)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:小时|h|H)"), float),
    ("学习投入_h", re.compile(r"(?:学习(?:投入)?|看书|阅读)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:小时|h|H)"), float),
    ("生活投入_h", re.compile(r"(?:生活(?:投入)?)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:小时|h|H)"), float),
    ("饮食热量_kcal", re.compile(r"(?:吃了?|饮食(?:热量)?|热量)\s*([0-9]{3,4})\s*(?:大卡|kcal|千卡|卡)"), int),
    ("体重_kg", re.compile(r"(?:体重|称重)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:kg|公斤|KG)"), float),
    ("运动时长_min", re.compile(r"(?:运动(?:了)?|训练(?:了)?|健身(?:了)?|跑步(?:了)?)\s*([0-9]+)\s*(?:分钟|min)"), int),
]

_RUN_KM_RE = re.compile(r"跑(?:了|步)?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:公里|km|KM)")
_BEDTIME_RE = re.compile(r"(?:(?:([01]?\d|2[0-3])[:：]([0-5]\d))\s*(?:入睡|睡)|(?:入睡(?:时间)?|睡于)\s*([01]?\d|2[0-3])[:：]([0-5]\d))")


def parse_quick_entry(text: str) -> dict[str, Any]:
    """把一句话自然语言解析为 ``{fields, warnings, ambiguous}``（纯规则）。"""
    raw = (text or "").strip()
    if not raw:
        return {"fields": {}, "warnings": ["输入为空"], "ambiguous": False}

    fields: dict[str, Any] = {}
    warnings: list[str] = []

    for key, pat, cast in _PATTERNS:
        if key == "入睡时间":
            bm = _BEDTIME_RE.search(raw)
            if bm:
                hh = bm.group(1) or bm.group(3)
                mm = bm.group(2) or bm.group(4)
                fields["入睡时间"] = f"{int(hh):02d}:{mm}"
            continue
        matches = pat.findall(raw)
        if len(matches) > 1:
            warnings.append(f"字段「{key}」命中多处数值（{matches}），已取首处，请确认")
        if matches:
            try:
                fields[key] = cast(matches[0])
            except (TypeError, ValueError):
                pass

    # 若提到「跑了 X 公里」但未写运动分钟，按每公里 6.5 分钟折算为运动时长（并标注估算）
    if "运动时长_min" not in fields:
        rm = _RUN_KM_RE.search(raw)
        if rm:
            km = float(rm.group(1))
            fields["运动时长_min"] = max(5, int(round(km * 6.5)))
            fields["训练日"] = "是"
            warnings.append(f"由跑步 {km:g} km 估算运动时长 {fields['运动时长_min']} min（请确认）")

    if "训练日" not in fields:
        if "训练日" in raw or "去练了" in raw or "训练了" in raw:
            fields["训练日"] = "是"
        elif "休息日" in raw or "没训练" in raw:
            fields["训练日"] = "否"

    if not fields:
        warnings.append("未能识别出结构化字段，请补充单位（如小时/分钟/kcal/kg）")

    return {
        "fields": fields,
        "warnings": warnings,
        "ambiguous": any("多处数值" in w or "估算" in w for w in warnings),
    }
