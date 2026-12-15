"""H3：状态差时的最小可行目标集（纯规则，零 I/O）。"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# 触发阈值（可被调用方覆盖）
SLEEP_LOW_H = 6.0
SYSTEM_SCORE_LOW = 5.0


def build_minimal_goals(
    day_state: Mapping[str, Any] | None,
    *,
    sleep_low_h: float = SLEEP_LOW_H,
    system_score_low: float = SYSTEM_SCORE_LOW,
) -> dict[str, Any]:
    """根据当日睡眠 / 系统分生成最小目标清单。

    ``day_state`` 典型字段：``sleep_h``、``system_score``、``training_day``。
    返回 ``{triggered, reasons, goals:[{id,title,why}]}``；未触发时 goals 为空。
    """
    st = dict(day_state or {})
    reasons: list[str] = []
    goals: list[dict[str, str]] = []

    sleep = st.get("sleep_h")
    if sleep is not None and float(sleep) < sleep_low_h:
        reasons.append(f"睡眠 {sleep}h < {sleep_low_h}h")
        goals.append({
            "id": "sleep_recover",
            "title": "今晚尽量在习惯上床点前后入睡（不追求补时长）",
            "why": "睡眠偏低时优先恢复节律，不叠加新目标",
        })

    score = st.get("system_score")
    if score is not None and float(score) < system_score_low:
        reasons.append(f"系统分 {score} < {system_score_low}")
        goals.append({
            "id": "one_deep_block",
            "title": "完成 1 个 ≥25 分钟深度工作块即可",
            "why": "状态差时用最小块保持连续性",
        })

    if st.get("training_day") and (reasons or goals):
        goals.append({
            "id": "train_or_walk",
            "title": "训练日：完成计划或改为 20 分钟步行",
            "why": "保留选项，避免全有或全无",
        })

    # 去重 id
    seen: set[str] = set()
    uniq: list[dict[str, str]] = []
    for g in goals:
        if g["id"] in seen:
            continue
        seen.add(g["id"])
        uniq.append(g)

    return {
        "triggered": bool(reasons),
        "reasons": reasons,
        "goals": uniq,
    }
