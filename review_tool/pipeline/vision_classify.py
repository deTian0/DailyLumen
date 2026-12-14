"""截图版式识别：调用 LLMProvider 判定 page_kind + 置信度。

周/月页与 unknown 由上层校验直接 reject；本模块只负责分类。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core.vision_templates import TEMPLATES_BY_KIND
from ..integrations.llm.base import LLMProvider

PAGE_KINDS = (
    "mi_sleep_day",
    "mi_sleep_week",
    "mi_sleep_month",
    "screen_day",
    "screen_apps",
    "diet",
    "unknown",
)

_DAY_KINDS = frozenset({"mi_sleep_day", "screen_day", "screen_apps", "diet"})
_REJECT_KINDS = frozenset({"mi_sleep_week", "mi_sleep_month", "unknown"})


@dataclass(frozen=True)
class ClassifyResult:
    page_kind: str
    confidence: float
    raw: dict[str, Any] | None = None

    @property
    def is_day_page(self) -> bool:
        return self.page_kind in _DAY_KINDS

    @property
    def should_reject(self) -> bool:
        return self.page_kind in _REJECT_KINDS or self.page_kind not in PAGE_KINDS


_CLASSIFY_SYSTEM = (
    "你是 DailyLumen 截图版式分类器。只输出一个 JSON object："
    '{"page_kind": "...", "confidence": 0.0-1.0}。'
    f"page_kind 只能是: {', '.join(PAGE_KINDS)}。"
    "周/月睡眠页用 mi_sleep_week / mi_sleep_month；"
    "屏幕日页用 screen_day；应用列表用 screen_apps；"
    "饮食 App 用 diet；无法判断用 unknown。不要其它文字。"
)


def classify_page(
    provider: LLMProvider,
    images: list[Any],
    *,
    system: str = _CLASSIFY_SYSTEM,
) -> ClassifyResult:
    """调用 provider.extract_from_images 做版式分类。"""
    # 用一个空模板占位；provider 只依赖 system 提示
    template = TEMPLATES_BY_KIND.get("mi_sleep_day")
    data = provider.extract_from_images(images, template=template, system=system)
    if not isinstance(data, dict):
        return ClassifyResult(page_kind="unknown", confidence=0.0, raw={"bad": data})
    kind = str(data.get("page_kind") or data.get("kind") or "unknown").strip()
    if kind not in PAGE_KINDS:
        # 兼容旧别名
        alias = {
            "sleep": "mi_sleep_day",
            "mi-sleep": "mi_sleep_day",
            "screen": "screen_day",
            "screen-day": "screen_day",
            "screen-apps": "screen_apps",
        }.get(kind.lower(), "unknown")
        kind = alias
    try:
        conf = float(data.get("confidence", 0.0))
    except (TypeError, ValueError):
        conf = 0.0
    conf = max(0.0, min(1.0, conf))
    return ClassifyResult(page_kind=kind, confidence=conf, raw=dict(data))
