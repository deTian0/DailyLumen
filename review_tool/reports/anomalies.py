"""C4: 体重 / 训练量 / 打卡完成率 滚动基线异常检测报告层。"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..config import ANOMALY_RULES
from ..core.anomaly import detect_anomalies
from ..storage.db import load_body_metrics


def collect_anomalies(
    conn,
    *,
    as_of: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    lookback_days: int = 7,
    k_sigma: float | None = None,
    window_days: int | None = None,
    min_points: int | None = None,
) -> dict[str, Any]:
    """检测体重、训练量、打卡完成率在目标区间内的滚动基线异常点。"""
    w_days = int(window_days if window_days is not None else ANOMALY_RULES["window_days"])
    k = float(k_sigma if k_sigma is not None else ANOMALY_RULES["k_sigma"])
    min_pts = int(min_points if min_points is not None else ANOMALY_RULES["min_points"])

    weights = [
        (str(r["date"]), float(r["weight_kg"]))
        for r in load_body_metrics(conn)
        if r["weight_kg"] is not None
    ]
    exercises = [
        (str(r[0]), float(r[1]))
        for r in conn.execute(
            "SELECT date, exercise_min FROM daily_reviews WHERE exercise_min IS NOT NULL ORDER BY date"
        ).fetchall()
    ]
    tracks = [
        (str(r[0]), round(float(r[1]) * 100.0 / float(r[2]), 2))
        for r in conn.execute(
            "SELECT date, SUM(done), COUNT(*) FROM personal_tracks GROUP BY date HAVING COUNT(*) > 0 ORDER BY date"
        ).fetchall()
    ]
    # R1.5 可选：睡眠效率滚动基线（列存在且有值才跑）
    efficiencies: list[tuple[str, float]] = []
    cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_reviews)")}
    if "sleep_efficiency_pct" in cols:
        efficiencies = [
            (str(r[0]), float(r[1]))
            for r in conn.execute(
                "SELECT date, sleep_efficiency_pct FROM daily_reviews "
                "WHERE sleep_efficiency_pct IS NOT NULL ORDER BY date"
            ).fetchall()
        ]

    all_anoms = (
        detect_anomalies(weights, metric="weight_kg", label="体重", unit="kg", window_days=w_days, k_sigma=k, min_points=min_pts)
        + detect_anomalies(exercises, metric="exercise_min", label="训练量", unit="min", window_days=w_days, k_sigma=k, min_points=min_pts)
        + detect_anomalies(tracks, metric="track_rate", label="打卡完成率", unit="%", window_days=w_days, k_sigma=k, min_points=min_pts)
        + detect_anomalies(
            efficiencies, metric="sleep_efficiency_pct", label="睡眠效率",
            unit="%", window_days=w_days, k_sigma=k, min_points=min_pts,
        )
    )

    if start_date and end_date:
        lo, hi = start_date, end_date
    else:
        anchor = as_of or conn.execute("SELECT MAX(date) FROM daily_reviews").fetchone()[0]
        if anchor:
            hi = str(anchor)
            try:
                lo = (datetime.strptime(hi, "%Y-%m-%d") - timedelta(days=max(lookback_days - 1, 0))).strftime("%Y-%m-%d")
            except ValueError:
                lo = hi
        else:
            lo = hi = ""

    filtered = [a for a in all_anoms if (not lo or lo <= a["date"] <= hi)]
    filtered.sort(key=lambda a: (a["date"], a["metric"]))
    return {
        "as_of": hi or None,
        "window_days": w_days,
        "k_sigma": k,
        "min_points": min_pts,
        "anomalies": filtered,
    }
