"""近 N 天客观指标来源与缺失日（P4.8 / I2.8）。

与 ``analyze.completeness``（全库核心字段 NULL 占比）语义不同：本模块看**日历窗口**
内每日是否有值 / 来源，供 doctor 与后续 MissingFieldsCard 复用。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from ..storage import source_repo as sr

# 客观采集指标（英文字段名 = data_sources.field / daily_reviews 列）
OBJECTIVE_FIELDS: tuple[str, ...] = ("sleep_h", "phone_h", "diet_kcal", "steps")
# 预留：仅当 data_sources 出现才纳入、且尚无 daily_reviews 列的字段
OPTIONAL_SOURCE_ONLY_FIELDS: tuple[str, ...] = ()

FIELD_LABELS: dict[str, str] = {
    "sleep_h": "睡眠",
    "phone_h": "屏幕",
    "diet_kcal": "饮食",
    "steps": "步数",
}

# daily_reviews 上确有的列（缺列时只看来源表）
_REVIEW_VALUE_COLS: frozenset[str] = frozenset({"sleep_h", "phone_h", "diet_kcal", "steps"})


def _parse_day(day: str) -> date:
    return datetime.strptime(day, "%Y-%m-%d").date()


def window_days(end: str, *, days: int = 14) -> list[str]:
    """以 end 为末日的连续 days 天（含 end），升序。"""
    end_d = _parse_day(end)
    start_d = end_d - timedelta(days=days - 1)
    out: list[str] = []
    cur = start_d
    while cur <= end_d:
        out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _pick_source_kind(rows: list[dict[str, Any]]) -> str | None:
    """同日同字段多来源时：manual > export_file > screenshot。"""
    if not rows:
        return None
    priority = {"manual": 0, "export_file": 1, "screenshot": 2}
    best = min(rows, key=lambda r: priority.get(str(r.get("source_kind") or ""), 99))
    return str(best.get("source_kind") or "") or None


def assess_data_completeness(
    conn,
    *,
    today: str | None = None,
    days: int = 14,
) -> dict[str, Any]:
    """近 ``days`` 天各客观指标：有值日 / 来源 / 缺失日 + brief_line。"""
    end = today or date.today().isoformat()
    days_list = window_days(end, days=days)
    start = days_list[0]

    # 先看来源表里是否有 steps 等可选字段
    probe_fields = list(OBJECTIVE_FIELDS) + list(OPTIONAL_SOURCE_ONLY_FIELDS)
    src_rows = sr.get_sources_range(conn, start, end, fields=probe_fields)
    present_optional = {
        f for f in OPTIONAL_SOURCE_ONLY_FIELDS
        if any(r.get("field") == f for r in src_rows)
    }
    fields = list(OBJECTIVE_FIELDS) + sorted(present_optional)

    by_df: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in src_rows:
        key = (str(r["date"]), str(r["field"]))
        by_df.setdefault(key, []).append(r)

    # daily_reviews 现值
    value_cols = [c for c in fields if c in _REVIEW_VALUE_COLS]
    present_values: dict[tuple[str, str], Any] = {}
    if value_cols:
        cols_sql = ", ".join(["date", *value_cols])
        for row in conn.execute(
            f"SELECT {cols_sql} FROM daily_reviews WHERE date>=? AND date<=?",
            (start, end),
        ):
            d = row[0]
            for i, col in enumerate(value_cols, start=1):
                if row[i] is not None:
                    present_values[(d, col)] = row[i]

    metrics: list[dict[str, Any]] = []
    brief_parts: list[str] = []
    total_missing = 0
    for field in fields:
        present_days: list[dict[str, Any]] = []
        missing: list[str] = []
        for d in days_list:
            rows = by_df.get((d, field), [])
            kind = _pick_source_kind(rows)
            has_val = (d, field) in present_values
            # 有值或有来源登记都算「有」；仅来源无值（如 steps）也算有
            if has_val or kind:
                present_days.append({
                    "date": d,
                    "source_kind": kind or ("manual" if has_val else None),
                    "has_value": has_val,
                })
            else:
                missing.append(d)
        total_missing += len(missing)
        label = FIELD_LABELS.get(field, field)
        metrics.append({
            "field": field,
            "label": label,
            "present_days": present_days,
            "missing_days": missing,
            "missing_count": len(missing),
            "covered": len(days_list) - len(missing),
        })
        if missing:
            brief_parts.append(f"{label}缺 {len(missing)} 日")

    if brief_parts:
        brief_line = f"数据完整性（近 {days} 天）: " + " / ".join(brief_parts)
    else:
        brief_line = f"数据完整性（近 {days} 天）: 睡眠/屏幕/饮食均已覆盖"

    return {
        "start": start,
        "end": end,
        "days": days,
        "fields": fields,
        "metrics": metrics,
        "total_missing": total_missing,
        "brief_line": brief_line,
        "cta": "#/reports?tab=ctx",
        "cta_label": "去读图/导入补录",
    }
