"""A1 · 个人状态开关公式（纯规则层，零 I/O）。

通过对比高状态日与低状态日的候选变量分布（中位数差、均值差、Cohen's d），
识别对精力 / 深度工作 / 系统分影响最大的 Top 3 可操作杠杆。
"""
from __future__ import annotations

import math
import statistics
from typing import Any

MIN_GROUP_SAMPLES = 8

CANDIDATE_LEVERS: tuple[tuple[str, str, str], ...] = (
    ("sleep_h", "睡眠时长", "h"),
    ("bedtime_min", "入睡时间", "min"),
    ("deep_sleep_pct", "深睡占比", "%"),
    ("diet_kcal", "热量摄入", "kcal"),
    ("protein_g", "蛋白质", "g"),
    ("carbs_g", "碳水化合物", "g"),
    ("exercise_min", "当日运动", "min"),
    ("prev_exercise_min", "前日运动", "min"),
    ("phone_h", "屏幕时长", "h"),
)

TARGETS: dict[str, str] = {
    "energy": "精力",
    "work": "深度工作",
    "system": "系统分",
}


def parse_bedtime_minutes(val: Any) -> float | None:
    """将入睡时刻归一化为相对 00:00 的分钟数（21:00–23:59 为 -180..-1，00:00–06:00 为 0..360）。"""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        v = float(val)
        # db 中 bedtime 有时已经是分钟数（如 23*60+30=1410 或相对午夜 -30）
        if 720 <= v <= 1440:
            return v - 1440.0
        return v
    s = str(val).strip()
    if not s:
        return None
    if ":" in s:
        parts = s.split(":", 1)
        try:
            hh, mm = int(parts[0]), int(parts[1])
        except ValueError:
            return None
        mins = hh * 60 + mm
        return float(mins - 1440 if mins >= 720 else mins)
    try:
        return parse_bedtime_minutes(float(s))
    except ValueError:
        return None


def fmt_bedtime_min(val: float) -> str:
    """把相对午夜的分钟数格式化回 ``HH:MM``。"""
    total = int(round(val)) % 1440
    return f"{total // 60:02d}:{total % 60:02d}"


def _quantile(sorted_vals: list[float], q: float) -> float:
    """线性插值分位数（sorted_vals 须已升序且非空）。"""
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def _cohens_d(high: list[float], low: list[float]) -> float:
    """Cohen's d（使用合并标准差；零方差返回 0.0）。"""
    n1, n2 = len(high), len(low)
    if n1 < 2 or n2 < 2:
        return 0.0
    m1 = statistics.fmean(high)
    m2 = statistics.fmean(low)
    v1 = statistics.variance(high)
    v2 = statistics.variance(low)
    denom = n1 + n2 - 2
    if denom <= 0:
        return 0.0
    pooled_var = ((n1 - 1) * v1 + (n2 - 1) * v2) / denom
    if pooled_var <= 0:
        return 0.0
    return (m1 - m2) / math.sqrt(pooled_var)


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _split_groups(
    rows: list[dict[str, Any]],
    target: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """按目标字段拆分高状态组 / 低状态组，返回 (high, low, rule_desc)。"""
    if target == "energy":
        high = [r for r in rows if str(r.get("energy") or "").strip() == "高"]
        low = [r for r in rows if str(r.get("energy") or "").strip() == "低"]
        return high, low, "精力=高 vs 精力=低（忽略中与缺失）"

    field = "deepwork_h" if target == "work" else "system_score"
    scored: list[tuple[float, dict[str, Any]]] = []
    for r in rows:
        v = _to_float(r.get(field))
        if v is None and target == "work":
            v = _to_float(r.get("work_h"))
        if v is not None:
            scored.append((v, r))
    scored.sort(key=lambda x: x[0])
    n = len(scored)
    if n < 4:
        return [], [], f"{TARGETS[target]} Top 25% vs Bottom 25%（样本不足 4 条）"
    k = max(1, int(math.floor(n * 0.25)))
    low = [r for _, r in scored[:k]]
    high = [r for _, r in scored[-k:]]
    return high, low, f"{TARGETS[target]} Top 25%（n={k}）vs Bottom 25%（n={k}）"


def _fmt_val(key: str, val: float, unit: str) -> str:
    if key == "bedtime_min":
        return fmt_bedtime_min(val)
    if unit in ("kcal", "g", "min", "%"):
        return f"{val:.0f}{unit}"
    return f"{val:.1f}{unit}"


def _build_suggestion(key: str, label: str, unit: str, direction: str, threshold: float) -> str:
    t_str = _fmt_val(key, threshold, unit)
    if key == "bedtime_min":
        if direction == "lower":
            return f"尽量在 {t_str} 前入睡"
        return f"参考高状态日入睡时刻 {t_str}"
    op = "≥" if direction == "higher" else "≤"
    return f"{label}尽量保持 {op} {t_str}"


def compute_levers(
    rows: list[dict[str, Any]],
    *,
    target: str = "energy",
    top_n: int = 3,
    min_group: int = MIN_GROUP_SAMPLES,
) -> dict[str, Any]:
    """纯函数：计算指定目标下的状态开关 Top N。"""
    t = target if target in TARGETS else "energy"
    high_rows, low_rows, split_rule = _split_groups(rows, t)
    high_n, low_n = len(high_rows), len(low_rows)
    sufficient = high_n >= min_group and low_n >= min_group

    evaluated: list[dict[str, Any]] = []
    for key, label, unit in CANDIDATE_LEVERS:
        h_vals: list[float] = []
        l_vals: list[float] = []
        for r in high_rows:
            v = parse_bedtime_minutes(r.get(key)) if key == "bedtime_min" else _to_float(r.get(key))
            if v is not None:
                h_vals.append(v)
        for r in low_rows:
            v = parse_bedtime_minutes(r.get(key)) if key == "bedtime_min" else _to_float(r.get(key))
            if v is not None:
                l_vals.append(v)

        if len(h_vals) < 2 or len(l_vals) < 2:
            continue

        h_sorted = sorted(h_vals)
        l_sorted = sorted(l_vals)
        h_med = round(float(statistics.median(h_sorted)), 2)
        l_med = round(float(statistics.median(l_sorted)), 2)
        h_mean = round(float(statistics.fmean(h_sorted)), 2)
        l_mean = round(float(statistics.fmean(l_sorted)), 2)
        med_diff = round(h_med - l_med, 2)
        mean_diff = round(h_mean - l_mean, 2)
        d = round(_cohens_d(h_sorted, l_sorted), 3)

        direction = "higher" if med_diff > 0 or (med_diff == 0 and mean_diff >= 0) else "lower"
        threshold = round(
            _quantile(h_sorted, 0.25) if direction == "higher" else _quantile(h_sorted, 0.75),
            2,
        )
        item_sufficient = len(h_vals) >= min_group and len(l_vals) >= min_group
        evaluated.append({
            "key": key,
            "label": label,
            "unit": unit,
            "high_n": len(h_vals),
            "low_n": len(l_vals),
            "high_median": h_med,
            "low_median": l_med,
            "high_median_display": _fmt_val(key, h_med, unit),
            "low_median_display": _fmt_val(key, l_med, unit),
            "median_diff": med_diff,
            "high_mean": h_mean,
            "low_mean": l_mean,
            "mean_diff": mean_diff,
            "cohens_d": d,
            "abs_d": round(abs(d), 3),
            "direction": direction,
            "threshold": threshold,
            "threshold_display": _fmt_val(key, threshold, unit),
            "suggestion": _build_suggestion(key, label, unit, direction, threshold),
            "sufficient": item_sufficient,
        })

    evaluated.sort(key=lambda x: (-x["abs_d"], -abs(x["median_diff"])))
    top_levers = evaluated[: max(1, int(top_n))]

    return {
        "target": t,
        "target_label": TARGETS[t],
        "split_rule": split_rule,
        "total_rows": len(rows),
        "high_group_n": high_n,
        "low_group_n": low_n,
        "sufficient": sufficient,
        "sample_warning": None if sufficient else "样本不足，仅供参考",
        "top_levers": top_levers,
        "all_levers": evaluated,
        "note": "基于分组中位数差与 Cohen's d 排序；相关≠因果。",
    }
