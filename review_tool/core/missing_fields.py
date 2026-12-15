"""J1：由 data_completeness 生成最少补录问题清单（纯函数，零 I/O）。"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def build_missing_prompts(
    completeness: Mapping[str, Any] | None,
    *,
    focus_day: str | None = None,
    max_prompts: int = 5,
) -> list[dict[str, Any]]:
    """把 ``assess_data_completeness`` 结果压成今日优先的补录提示。

    每项：``{field, label, missing_days, today_missing, prompt, cta}``。
    """
    data = dict(completeness or {})
    metrics: Sequence[Mapping[str, Any]] = list(data.get("metrics") or [])
    cta = str(data.get("cta") or "#/reports?tab=ctx")
    end = str(data.get("end") or focus_day or "")
    focus = focus_day or end
    out: list[dict[str, Any]] = []
    # 今日缺失优先，其次按 missing_count 降序
    ranked: list[tuple[int, int, Mapping[str, Any]]] = []
    for m in metrics:
        missing = list(m.get("missing_days") or [])
        if not missing:
            continue
        today_miss = 1 if focus and focus in missing else 0
        ranked.append((today_miss, int(m.get("missing_count") or len(missing)), m))
    ranked.sort(key=lambda t: (-t[0], -t[1]))
    for today_miss, _cnt, m in ranked[: max(0, max_prompts)]:
        field = str(m.get("field") or "")
        label = str(m.get("label") or field)
        missing = list(m.get("missing_days") or [])
        if today_miss:
            prompt = f"今天还缺「{label}」，请上传截图或手填"
        else:
            prompt = f"近窗缺「{label}」{len(missing)} 天（如 {', '.join(missing[:3])}），可补录"
        out.append({
            "field": field,
            "label": label,
            "missing_days": missing,
            "today_missing": bool(today_miss),
            "prompt": prompt,
            "cta": cta,
        })
    return out
