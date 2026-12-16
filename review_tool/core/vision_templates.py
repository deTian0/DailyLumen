"""截图抽取字段模板声明（纯数据，零 I/O）。

字段表对齐 ``docs/plans/第二轮迭代-G至L-待办计划.md`` §2；
``FieldSpec.name`` 使用库/契约英文字段名（与 ``Record.field`` 一致）。
中文 md 数据块键的映射由 ``vision_parse`` / ``llm_contract`` 负责。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

FieldType = Literal["float", "int", "str", "pct", "hhmm", "duration_h", "regularity_min"]


@dataclass(frozen=True)
class FieldSpec:
    """单个可抽取字段的类型与约束。"""

    name: str
    type: FieldType
    unit: str | None
    min: float | None
    max: float | None
    required: bool
    allow_estimate: bool
    description: str = ""


@dataclass(frozen=True)
class TemplateSpec:
    """一类页面的抽取模板。"""

    kind: str
    fields: tuple[FieldSpec, ...]
    page_markers: tuple[str, ...]
    description: str = ""

    def field_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields)

    def required_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields if f.required)

    def get(self, name: str) -> FieldSpec | None:
        for f in self.fields:
            if f.name == name:
                return f
        return None


def _f(
    name: str,
    type_: FieldType,
    *,
    unit: str | None = None,
    min: float | None = None,
    max: float | None = None,
    required: bool = False,
    allow_estimate: bool = False,
    description: str = "",
) -> FieldSpec:
    return FieldSpec(
        name=name,
        type=type_,
        unit=unit,
        min=min,
        max=max,
        required=required,
        allow_estimate=allow_estimate,
        description=description,
    )


MI_SLEEP_DAY = TemplateSpec(
    kind="mi_sleep_day",
    description="小米运动健康「睡眠 → 日」页",
    page_markers=(
        "睡眠",
        "入睡时间",
        "深睡",
        "清醒次数",
        "睡眠质量",
        "全天睡眠",
        "Xiaomi Watch",
    ),
    fields=(
        _f("date", "str", required=True, description="醒来日 YYYY-MM-DD"),
        _f(
            "sleep_h",
            "duration_h",
            unit="h",
            min=0.01,
            max=14.0,
            required=True,
            description="睡眠总时长（小时）",
        ),
        _f(
            "bedtime",
            "hhmm",
            required=True,
            description="入睡时间 HH:MM（可跨午夜）",
        ),
        _f(
            "wake_time",
            "hhmm",
            required=False,
            allow_estimate=True,
            description="起床时间；首屏常缺失，估算须标 is_estimated",
        ),
        _f(
            "deep_sleep_pct",
            "pct",
            unit="%",
            min=0.0,
            max=100.0,
            required=False,
            description="深睡占比",
        ),
        _f(
            "awake_count",
            "int",
            min=0.0,
            max=50.0,
            required=False,
            description="清醒次数",
        ),
        _f(
            "sleep_quality",
            "int",
            min=0.0,
            max=100.0,
            required=False,
            description="睡眠质量分",
        ),
        _f(
            "sleep_efficiency_pct",
            "pct",
            unit="%",
            min=0.0,
            max=100.0,
            required=False,
            description="睡眠效率 (%)；正式列，不参与四维评分",
        ),
        _f(
            "bedtime_dev_min",
            "regularity_min",
            unit="min",
            min=-180.0,
            max=180.0,
            required=False,
            description="入睡偏差(min)：晚=正、早=负；超出 ±180 标 suspicious",
        ),
        _f(
            "source_device",
            "str",
            required=False,
            description="数据来源设备，如 Xiaomi Watch 5",
        ),
    ),
)

SCREEN_TIME_DAY = TemplateSpec(
    kind="screen_time_day",
    description="系统「屏幕使用时长统计 → 日」页",
    page_markers=("屏幕使用", "使用时长", "今日", "较前"),
    fields=(
        _f("date", "str", required=True, description="统计日 YYYY-MM-DD（无年份时由截图日补全）"),
        _f(
            "phone_h",
            "duration_h",
            unit="h",
            min=0.0,
            max=24.0,
            required=True,
            description="当日屏幕总时长（小时）",
        ),
    ),
)

SCREEN_TIME_APP_LIST = TemplateSpec(
    kind="screen_time_app_list",
    description="系统「应用使用限制 / 按应用时长」列表（常为截至截图时刻，partial）",
    page_markers=("应用", "使用限制", "分钟", "小时"),
    fields=(
        _f(
            "date",
            "str",
            required=False,
            description="常无日期；默认截图日并标 partial",
        ),
        _f(
            "phone_h",
            "duration_h",
            unit="h",
            min=0.0,
            max=24.0,
            required=False,
            description="列表合计（小时）；列表不完整时标 partial",
        ),
        _f(
            "app_usage",
            "str",
            required=True,
            description="JSON 列表 [{app_name, minutes}]；由上层解析",
        ),
    ),
)

# 饮食沿用现有 DIET_FIELDS 口径；模板占位，I4 再细调范围
DIET_DAY = TemplateSpec(
    kind="diet",
    description="饮食 App 日页（沿用 DIET_FIELDS）",
    page_markers=("热量", "碳水", "蛋白质", "脂肪", "kcal"),
    fields=(
        _f("date", "str", required=True),
        _f("diet_kcal", "float", unit="kcal", min=0.0, max=10000.0, required=True),
        _f("carbs_g", "float", unit="g", min=0.0, max=1000.0, required=False),
        _f("fat_g", "float", unit="g", min=0.0, max=500.0, required=False),
        _f("protein_g", "float", unit="g", min=0.0, max=500.0, required=False),
    ),
)

TEMPLATES_BY_KIND: dict[str, TemplateSpec] = {
    MI_SLEEP_DAY.kind: MI_SLEEP_DAY,
    SCREEN_TIME_DAY.kind: SCREEN_TIME_DAY,
    SCREEN_TIME_APP_LIST.kind: SCREEN_TIME_APP_LIST,
    DIET_DAY.kind: DIET_DAY,
}

# CLI / API --kind 别名 → 模板 kind（旧值保留）
KIND_ALIASES: dict[str, str] = {
    "auto": "auto",
    "diet": "diet",
    "sleep": "mi_sleep_day",  # 旧 sleep 指向 Mi 睡眠日页模板
    "screen": "screen_time_day",
    "mi-sleep": "mi_sleep_day",
    "screen-day": "screen_time_day",
    "screen-apps": "screen_time_app_list",
}


def resolve_template(kind: str) -> TemplateSpec | None:
    """按模板 kind 或 CLI 别名取模板；``auto`` 返回 None（需先分类）。"""
    key = (kind or "").strip().lower()
    mapped = KIND_ALIASES.get(key, key)
    if mapped == "auto":
        return None
    return TEMPLATES_BY_KIND.get(mapped)


def template_as_dict(spec: TemplateSpec) -> dict[str, Any]:
    """便于 LLM system prompt / 测试快照。"""
    return {
        "kind": spec.kind,
        "description": spec.description,
        "page_markers": list(spec.page_markers),
        "fields": [
            {
                "name": f.name,
                "type": f.type,
                "unit": f.unit,
                "min": f.min,
                "max": f.max,
                "required": f.required,
                "allow_estimate": f.allow_estimate,
                "description": f.description,
            }
            for f in spec.fields
        ],
    }
