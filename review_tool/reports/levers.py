"""A1 · 个人状态开关公式（报告与 CLI 入口）。

用法:
    python -m review_tool levers [--target energy|work|system] [--days 180] [--json]
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from typing import Any

from ..core.levers import TARGETS, compute_levers
from ..storage.db import get_conn


def _load_daily_rows(conn, *, days: int = 180, end: str | None = None) -> list[dict[str, Any]]:
    end_d = date.fromisoformat(end) if end else date.today()
    start_d = end_d - timedelta(days=max(1, int(days)) - 1)
    # 多取 1 天用于计算前日运动（prev_exercise_min）
    fetch_start = start_d - timedelta(days=1)

    raw = conn.execute(
        "SELECT date, sleep_h, bedtime, deep_sleep_pct, diet_kcal, protein_g, "
        "carbs_g, exercise_min, phone_h, energy, deepwork_h, system_score "
        "FROM daily_reviews "
        "WHERE date >= ? AND date <= ? "
        "ORDER BY date ASC",
        (fetch_start.isoformat(), end_d.isoformat()),
    ).fetchall()

    ex_by_date: dict[str, float] = {}
    for r in raw:
        if r[7] is not None:
            ex_by_date[str(r[0])] = float(r[7])

    rows: list[dict[str, Any]] = []
    for r in raw:
        d_str = str(r[0])
        if d_str < start_d.isoformat():
            continue
        prev_d = (date.fromisoformat(d_str) - timedelta(days=1)).isoformat()
        rows.append({
            "date": d_str,
            "sleep_h": r[1],
            "bedtime_min": r[2],
            "deep_sleep_pct": r[3],
            "diet_kcal": r[4],
            "protein_g": r[5],
            "carbs_g": r[6],
            "exercise_min": r[7],
            "prev_exercise_min": ex_by_date.get(prev_d),
            "phone_h": r[8],
            "energy": r[9],
            "deepwork_h": r[10],
            "system_score": r[11],
        })
    return rows


def collect_levers(
    conn,
    *,
    target: str = "energy",
    days: int = 180,
    end: str | None = None,
    top_n: int = 3,
) -> dict[str, Any]:
    rows = _load_daily_rows(conn, days=days, end=end)
    res = compute_levers(rows, target=target, top_n=top_n)
    res["days"] = int(days)
    res["end"] = end or (rows[-1]["date"] if rows else date.today().isoformat())
    return res


def render_levers_text(data: dict[str, Any]) -> str:
    lines = [
        f"个人状态开关 Top {len(data['top_levers'])} · 目标: {data['target_label']}（近 {data.get('days', 180)} 天）",
        f"分组: {data['split_rule']}（高组 n={data['high_group_n']} / 低组 n={data['low_group_n']}）",
    ]
    if data.get("sample_warning"):
        lines.append(f"⚠️ {data['sample_warning']}")
    lines.append("")
    if not data["top_levers"]:
        lines.append("暂无足够数据计算状态开关。")
        return "\n".join(lines)
    for idx, lv in enumerate(data["top_levers"], start=1):
        lines.append(
            f"{idx}. {lv['label']}（|d|={lv['abs_d']:.2f}）: "
            f"高状态中位 {lv['high_median_display']} vs 低状态中位 {lv['low_median_display']}"
        )
        lines.append(f"   → 建议阈值: {lv['suggestion']}")
    lines.append("")
    lines.append(data["note"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print("用法: python -m review_tool levers [--target energy|work|system] [--days 180] [--json]")
        return 0
    target = "energy"
    days = 180
    as_json = "--json" in argv
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--target" and i + 1 < len(argv):
            target = argv[i + 1]
            i += 1
        elif a == "--days" and i + 1 < len(argv):
            days = int(argv[i + 1])
            i += 1
        elif a == "--json":
            pass
        elif a.startswith("-"):
            print(f"未知选项: {a}", file=sys.stderr)
            return 2
        i += 1
    if target not in TARGETS:
        print(f"无效 target: {target}（可选: energy / work / system）", file=sys.stderr)
        return 2
    conn = get_conn()
    try:
        data = collect_levers(conn, target=target, days=days)
    finally:
        conn.close()
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(render_levers_text(data))
    return 0
