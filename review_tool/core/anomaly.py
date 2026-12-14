"""C4: 个人滚动基线异常检测纯规则（零 I/O）。

基于前 ``window_days`` 天（不含当日）的个人均值 ± ``k_sigma * σ`` 标出异常点；
当基线样本点数 < ``min_points`` 或标准差近似 0 时自动抑制，防止误报。
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any


def detect_anomalies(
    series: list[tuple[str, float]],
    *,
    metric: str,
    label: str,
    unit: str = "",
    window_days: int = 28,
    k_sigma: float = 2.0,
    min_points: int = 10,
) -> list[dict[str, Any]]:
    """对按日序列 ``[(YYYY-MM-DD, value), ...]`` 做滚动基线异常检测。"""
    if not series or window_days <= 0 or k_sigma <= 0:
        return []
    ordered = sorted(series, key=lambda kv: kv[0])
    parsed: list[tuple[datetime, str, float]] = []
    for d_str, val in ordered:
        try:
            dt = datetime.strptime(d_str, "%Y-%m-%d")
        except ValueError:
            continue
        parsed.append((dt, d_str, float(val)))

    anomalies: list[dict[str, Any]] = []
    for idx, (dt, d_str, val) in enumerate(parsed):
        win_start = dt - timedelta(days=window_days)
        base = [v for prev_dt, _, v in parsed[:idx] if win_start <= prev_dt < dt]
        if len(base) < min_points:
            continue
        mean = sum(base) / len(base)
        var = sum((x - mean) ** 2 for x in base) / len(base)
        std = math.sqrt(var)
        if std < 1e-6:
            continue
        z = (val - mean) / std
        if abs(z) >= k_sigma:
            anomalies.append({
                "date": d_str,
                "metric": metric,
                "label": label,
                "unit": unit,
                "value": round(val, 2),
                "mean": round(mean, 2),
                "std": round(std, 2),
                "z": round(z, 2),
                "direction": "high" if z > 0 else "low",
                "baseline_n": len(base),
            })
    return anomalies
