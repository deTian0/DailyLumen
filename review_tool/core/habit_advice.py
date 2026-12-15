"""H4：连续未达成习惯的规则型叠加/替代建议（纯函数，零 I/O）。

文案口径与 ``reports.promise_alerts.suggest_step_down`` 对齐，但实现留在 core，
避免 core → reports 反向依赖。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

_SHRINK: dict[str, str] = {
    "sleep": "把入睡目标先放宽 30 分钟，先稳住连续 3 天再逐步提前。",
    "learn": "把每日学习承诺减半至 15–20 分钟，只保留一个最小动作。",
    "exercise": "把训练目标先降级为 10 分钟徒手/拉伸保底，先恢复连续性。",
    "diet": "暂只锁定单一饮食约束，去掉多重叠加限制。",
    "phone": "把屏幕上限先放宽 1 小时，优先只守「睡前 30 分钟离手」。",
    "supplement": "把补剂承诺缩减为早间 1 项核心提醒，绑定固定动作。",
    "work": "把深度工作拆成 1 个 25 分钟番茄起步。",
}


def suggest_habit_step_down(bucket: str, label: str) -> str:
    return _SHRINK.get(
        bucket,
        f"将「{label}」拆小为当前体量的 50% 或 10 分钟最小起步动作，先连续完成 3 天。",
    )


def advise_habits(
    streaks: Sequence[Mapping[str, Any]] | None,
    *,
    min_streak: int = 3,
) -> list[dict[str, Any]]:
    """对连续未达成的习惯给出拆小 / 换时段 / 绑定建议。"""
    out: list[dict[str, Any]] = []
    for s in streaks or []:
        streak = int(s.get("streak") or 0)
        if streak < min_streak:
            continue
        key = str(s.get("habit_key") or s.get("bucket") or "habit")
        label = str(s.get("label") or key)
        out.append({
            "habit_key": key,
            "label": label,
            "streak": streak,
            "advice": suggest_habit_step_down(key, label),
            "alternatives": [
                f"把「{label}」绑到已稳定习惯之后（如刷牙后立刻做）",
                "换到精力更高的时段，先连续 3 天只做最小版",
                f"若连续 {streak} 天未达成，本周允许用替代动作顶上（记录即可）",
            ],
        })
    return out
