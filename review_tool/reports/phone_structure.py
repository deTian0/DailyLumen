"""手机使用结构：类别占比 / Top N 应用（P5.2 / I3.3）。

数据来自 ``app_usage``；相关分析复用 ``correlate.MIN_SAMPLES``，相关≠因果。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..storage import app_usage_repo as au
from .correlate import MIN_SAMPLES, pearson, strength_label


def category_share(
    conn,
    start: str,
    end: str,
) -> list[dict[str, Any]]:
    """窗口内各类别分钟与占比（按分钟降序）。"""
    rows = au.range_summary(conn, start, end, by="category")
    total = sum(r["minutes"] for r in rows) or 0.0
    out: list[dict[str, Any]] = []
    for r in rows:
        share = (r["minutes"] / total) if total else 0.0
        out.append({
            "category": r["key"],
            "minutes": round(r["minutes"], 1),
            "share": round(share, 4),
            "share_pct": round(share * 100, 1),
            "rows": r["rows"],
        })
    return out


def top_apps(
    conn,
    start: str,
    end: str,
    *,
    n: int = 5,
) -> list[dict[str, Any]]:
    """窗口内 Top N 应用（按分钟）。"""
    rows = au.range_summary(conn, start, end, by="app_name")
    out: list[dict[str, Any]] = []
    for r in rows[: max(1, n)]:
        out.append({
            "app_name": r["key"],
            "minutes": round(r["minutes"], 1),
            "rows": r["rows"],
        })
    return out


def daily_category_minutes(conn, start: str, end: str) -> dict[str, float]:
    """按日汇总全部 app_usage 分钟（用于与 sleep_h 等对齐相关）。"""
    rows = au.load_app_usage(conn, start=start, end=end)
    by: dict[str, float] = {}
    for r in rows:
        d = str(r["date"])
        by[d] = by.get(d, 0.0) + float(r["minutes"] or 0)
    return by


def correlate_phone_vs_sleep(
    conn,
    start: str,
    end: str,
    *,
    min_samples: int = MIN_SAMPLES,
) -> dict[str, Any]:
    """窗口内「应用合计分钟」↔「睡眠时长」Pearson；样本不足只标观察。"""
    phone_by = daily_category_minutes(conn, start, end)
    sleep_by: dict[str, float] = {}
    for r in conn.execute(
        "SELECT date, sleep_h FROM daily_reviews "
        "WHERE date>=? AND date<=? AND sleep_h IS NOT NULL",
        (start, end),
    ):
        sleep_by[str(r[0])] = float(r[1])
    xs: list[float] = []
    ys: list[float] = []
    for d, mins in sorted(phone_by.items()):
        if d in sleep_by:
            xs.append(mins / 60.0)  # 小时
            ys.append(sleep_by[d])
    n = len(xs)
    sufficient = n >= min_samples
    r_val = pearson(xs, ys) if sufficient else None
    return {
        "left": "app_usage_h",
        "right": "sleep_h",
        "label": "应用合计 ↔ 睡眠",
        "n": n,
        "sufficient": sufficient,
        "r": None if r_val is None else round(r_val, 3),
        "strength": strength_label(r_val) if sufficient else None,
        "min_samples": min_samples,
        "disclaimer": "相关≠因果；样本不足时仅作观察。",
    }


def reading_vs_learn(
    conn,
    start: str,
    end: str,
    categories: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """阅读类 app_usage 分钟 vs 复盘 ``learn_h``（展示用，不改评分）。

    微信读书 Gateway 仅提供书单旁证，**无日阅读分钟**入库；此处不调用 Weread API。
    """
    cats = categories if categories is not None else category_share(conn, start, end)
    reading_min = 0.0
    for c in cats:
        if str(c.get("category") or "") == "阅读":
            reading_min = float(c.get("minutes") or 0)
            break
    learn_h = 0.0
    learn_days = 0
    for r in conn.execute(
        "SELECT learn_h FROM daily_reviews "
        "WHERE date>=? AND date<=? AND learn_h IS NOT NULL",
        (start, end),
    ):
        learn_h += float(r[0] or 0)
        learn_days += 1
    return {
        "reading_category_minutes": round(reading_min, 1),
        "learn_h_sum": round(learn_h, 2),
        "learn_days": learn_days,
        "weread_daily_minutes": None,
        "note": (
            "阅读类为手机 app_usage 分类合计；微信读书无日阅读分钟入库，"
            "仅书单旁证。本块只展示，不改评分口径。"
        ),
    }


def collect_phone_structure(
    conn,
    start: str,
    end: str,
    *,
    top_n: int = 5,
    min_samples: int = MIN_SAMPLES,
) -> dict[str, Any]:
    """完整结构包：类别占比 + Top N + 与睡眠相关 + 阅读对照（P5.4）。

    明细含 partial（如「应用使用限制」页）时只出相对排序与趋势，
    不出总屏占比：该页按应用独立累计，合计可能大于屏幕总时长。
    """
    rows = au.load_app_usage(conn, start=start, end=end)
    is_partial = any(bool(r.get("is_partial")) for r in rows)
    cats = category_share(conn, start, end)
    apps = top_apps(conn, start, end, n=top_n)
    corr = correlate_phone_vs_sleep(
        conn, start, end, min_samples=min_samples,
    )
    if is_partial:
        corr["disclaimer"] += " 应用明细为 partial（限制页独立累计），仅作相对趋势。"
    reading = reading_vs_learn(conn, start, end, categories=cats)
    return {
        "start": start,
        "end": end,
        "is_partial": is_partial,
        "caveat": (
            "应用明细来自「应用使用限制」页或标记为 partial，"
            "仅作相对排序与趋势，不代表当日屏幕总量拆分、不计算占比。"
            if is_partial else None
        ),
        "categories": cats,
        "top_apps": apps,
        "total_minutes": round(sum(c["minutes"] for c in cats), 1),
        "correlate_sleep": corr,
        "reading_vs_learn": reading,
    }


def render_phone_structure_md(data: dict[str, Any]) -> list[str]:
    """可嵌入周/月报的 markdown 行。"""
    is_partial = bool(data.get("is_partial"))
    L = [
        "",
        "## 手机使用结构",
        "",
        f"> 窗口 {data['start']} → {data['end']} · 明细合计 "
        f"{data.get('total_minutes', 0)} 分钟"
        + ("（partial，非总屏）" if is_partial else ""),
        "",
    ]
    if is_partial:
        L += [f"> {data.get('caveat', '')}", ""]
    cats = data.get("categories") or []
    if not cats:
        L.append("_本窗口无 app_usage 明细。_")
        return L
    if is_partial:
        L += ["### 类别相对排序（非总屏占比）", "", "| 类别 | 分钟 |", "| --- | ---: |"]
        for c in cats:
            L.append(f"| {c['category']} | {c['minutes']} |")
    else:
        L += ["### 类别占比", "", "| 类别 | 分钟 | 占比 |", "| --- | ---: | ---: |"]
        for c in cats:
            L.append(
                f"| {c['category']} | {c['minutes']} | {c['share_pct']}% |"
            )
    L += ["", "### Top 应用", "", "| 应用 | 分钟 |", "| --- | ---: |"]
    for a in data.get("top_apps") or []:
        L.append(f"| {a['app_name']} | {a['minutes']} |")
    corr = data.get("correlate_sleep") or {}
    L += ["", "### 与睡眠相关（观察）", ""]
    if not corr.get("sufficient"):
        L.append(
            f"- {corr.get('label')}: 样本 n={corr.get('n', 0)} "
            f"< {corr.get('min_samples', MIN_SAMPLES)}，样本不足，仅作观察。"
        )
    else:
        L.append(
            f"- {corr.get('label')}: n={corr['n']} · r={corr['r']} "
            f"（{corr.get('strength')}）· {corr.get('disclaimer')}"
        )
    rv = data.get("reading_vs_learn") or {}
    if rv:
        L += [
            "",
            "### 阅读类 vs 学习投入（展示）",
            "",
            f"- 阅读类 app：{rv.get('reading_category_minutes', 0)} 分钟",
            f"- 复盘 learn_h 合计：{rv.get('learn_h_sum', 0)} h"
            f"（{rv.get('learn_days', 0)} 天有值）",
            f"- {rv.get('note', '')}",
        ]
    return L


def week_span_from_iso(conn, iso_week: int) -> tuple[str, str] | None:
    row = conn.execute(
        "SELECT MIN(date), MAX(date) FROM daily_reviews WHERE iso_week=?",
        (iso_week,),
    ).fetchone()
    if not row or not row[0]:
        return None
    return str(row[0]), str(row[1])


def last_n_days_span(end: str, *, days: int = 14) -> tuple[str, str]:
    end_d = datetime.strptime(end, "%Y-%m-%d")
    start_d = end_d - timedelta(days=days - 1)
    return start_d.strftime("%Y-%m-%d"), end
