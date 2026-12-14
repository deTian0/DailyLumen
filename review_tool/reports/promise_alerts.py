"""C2: 承诺连续未兑现闭环提醒、目标缩小建议与忽略持久化。"""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

from ..config import PROMISE_DISMISSED_PATH, PROMISE_MISS_STREAK_DAYS
from .promises import collect as collect_promises

_SHRINK_SUGGESTIONS: dict[str, str] = {
    "sleep": "把入睡目标先放宽 30 分钟（如 23:00 → 23:30），先稳住连续 3 天再逐步提前。",
    "learn": "把每日学习承诺减半至 15–20 分钟，只保留一个最小动作（如读 5 页或背 10 个词）。",
    "exercise": "把训练目标先降级为 10 分钟徒手/拉伸保底，先恢复连续性再加量。",
    "diet": "暂只锁定单一饮食约束（如控脂肪或控晚间加餐），去掉多重叠加限制。",
    "phone": "把屏幕上限先放宽 1 小时，优先只守「睡前 30 分钟离手」一条底线。",
    "supplement": "把补剂承诺缩减为早间 1 项核心提醒，绑定固定动作（刷牙/早餐后）。",
    "work": "把深度工作拆成 1 个 25 分钟番茄起步，完成后再决定是否续做。",
}


def suggest_step_down(bucket: str, label: str) -> str:
    """按承诺桶生成可落地的目标缩小方案（规则生成，确定性）。"""
    return _SHRINK_SUGGESTIONS.get(
        bucket,
        f"将「{label}」拆小为当前体量的 50% 或 10 分钟最小起步动作，先连续完成 3 天。",
    )


def load_dismissed(path: str | None = None) -> dict[str, dict[str, Any]]:
    p = path or PROMISE_DISMISSED_PATH
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def dismiss_promise_alert(
    bucket: str,
    *,
    reason: str = "",
    last_missed_date: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    """记录用户忽略某桶的连续未兑现提醒，写盘后回读校验。"""
    p = path or PROMISE_DISMISSED_PATH
    os.makedirs(os.path.dirname(p), exist_ok=True)
    data = load_dismissed(p)
    rec = {
        "bucket": bucket,
        "dismissed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "last_missed_date": last_missed_date,
        "reason": reason.strip()[:120],
    }
    data[bucket] = rec
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    with open(p, "wb") as f:
        f.write(raw)
    with open(p, "rb") as f:
        if f.read() != raw:
            raise OSError(f"忽略记录写盘回读失败: {p}")
    return rec


def detect_promise_miss_streaks(
    conn,
    *,
    threshold: int = PROMISE_MISS_STREAK_DAYS,
    dismiss_path: str | None = None,
    include_dismissed: bool = False,
) -> list[dict[str, Any]]:
    """检测各承诺桶末尾连续未兑现天数 >= threshold，附带目标缩小建议与忽略状态。"""
    if threshold <= 0:
        return []
    res = collect_promises(conn)
    by_bucket: dict[str, list[dict[str, Any]]] = {}
    for item in res.get("items") or []:
        st = item.get("status")
        if st not in ("fulfilled", "missed"):
            continue
        b = item.get("bucket") or "other"
        by_bucket.setdefault(b, []).append(item)

    dismissed = load_dismissed(dismiss_path)
    alerts: list[dict[str, Any]] = []
    for bucket, items in sorted(by_bucket.items()):
        # 按日期归并：同一天任一条兑现则视为当日非纯未兑现，否则为未兑现日
        day_status: dict[str, str] = {}
        label = items[-1].get("bucket_label") or bucket
        for it in items:
            d = str(it["date"])
            if day_status.get(d) == "fulfilled":
                continue
            day_status[d] = it["status"]
        ordered_days = sorted(day_status)
        streak = 0
        missed_dates: list[str] = []
        for d in reversed(ordered_days):
            if day_status[d] == "missed":
                streak += 1
                missed_dates.append(d)
            else:
                break
        if streak < threshold:
            continue
        missed_dates.reverse()
        latest_missed = missed_dates[-1]
        dis = dismissed.get(bucket)
        # 仅当在最新未兑现日之后（或匹配该最新未兑现日）被忽略时生效；有更新的未兑现则重新提醒
        is_dismissed = bool(
            dis and (
                dis.get("last_missed_date") == latest_missed
                or (dis.get("last_missed_date") is None)
            )
        )
        if is_dismissed and not include_dismissed:
            continue
        alerts.append({
            "bucket": bucket,
            "label": label,
            "streak": streak,
            "threshold": threshold,
            "dates": missed_dates,
            "latest_missed": latest_missed,
            "suggestion": suggest_step_down(bucket, label),
            "dismissed": is_dismissed,
        })
    return alerts
