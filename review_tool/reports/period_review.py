"""C5: 季度/年度离线静态 HTML 回顾生成器（单文件、无外链、可打印）。

用法::

    python -m review_tool review-year 2026 [--out PATH] [--stdout]
    python -m review_tool review-quarter 2026Q4 [--out PATH] [--stdout]
"""
from __future__ import annotations

import html
import os
import re
import sys
from datetime import datetime, timedelta
from typing import Any

from ..config import DIMENSIONS, EXPORT_DIR
from ..storage.db import init_db
from .analyze import collect as analyze_collect

USAGE_YEAR = "review-year <YYYY> [--out PATH] [--stdout]"
USAGE_QUARTER = "review-quarter <YYYYQN> [--out PATH] [--stdout]"

_DIM_NAMES = {
    "health_score": "健康",
    "work_score": "工作",
    "learn_score": "学习",
    "life_score": "生活",
}


def _longest_streak(dates: list[str]) -> int:
    if not dates:
        return 0
    s = sorted(set(dates))
    best = cur = 1
    prev = datetime.strptime(s[0], "%Y-%m-%d").date()
    for d in s[1:]:
        dt = datetime.strptime(d, "%Y-%m-%d").date()
        cur = cur + 1 if (dt - prev) == timedelta(days=1) else 1
        best = max(best, cur)
        prev = dt
    return best


def _quarter_months(label: str) -> tuple[int, int, tuple[int, int, int]]:
    m = re.match(r"^(\d{4})[-]?[Qq]([1-4])$", (label or "").strip())
    if not m:
        raise ValueError(f"季度格式应为 YYYYQ1..YYYYQ4，收到: {label}")
    year, q = int(m.group(1)), int(m.group(2))
    start_m = (q - 1) * 3 + 1
    return year, q, (year * 100 + start_m, year * 100 + start_m + 1, year * 100 + start_m + 2)


def collect_period(conn, *, title: str, where: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    s = analyze_collect(conn, where, params, title)
    if s is None:
        return None
    rows = conn.execute(
        f"SELECT date, system_score, {', '.join(DIMENSIONS)} FROM daily_reviews WHERE {where} ORDER BY date",
        params,
    ).fetchall()
    dates = [str(r[0]) for r in rows]
    longest = _longest_streak(dates)

    # 最大进步项：对比窗口前半与后半的四维均值差
    improvements: list[dict[str, Any]] = []
    mid = len(rows) // 2
    if mid >= 1:
        first_half, second_half = rows[:mid], rows[mid:]
        for idx, col in enumerate(DIMENSIONS, start=2):
            v1 = [float(r[idx]) for r in first_half if r[idx] is not None]
            v2 = [float(r[idx]) for r in second_half if r[idx] is not None]
            if v1 and v2:
                delta = round(sum(v2) / len(v2) - sum(v1) / len(v1), 2)
                improvements.append({"field": col, "label": _DIM_NAMES.get(col, col), "delta": delta})
    improvements.sort(key=lambda x: x["delta"], reverse=True)

    sys_vals = [(str(r[0]), float(r[1])) for r in rows if r[1] is not None]
    best_day = max(sys_vals, key=lambda x: x[1]) if sys_vals else None

    return {
        "title": title,
        "summary": s,
        "longest_streak": longest,
        "best_day": {"date": best_day[0], "score": best_day[1]} if best_day else None,
        "top_improvement": improvements[0] if improvements else None,
        "improvements": improvements,
    }


def render_offline_html(data: dict[str, Any]) -> str:
    """渲染单文件离线静态 HTML（零外链脚本/字体/图片）。"""
    s = data["summary"]
    title = html.escape(data["title"])
    top_imp = data.get("top_improvement")
    imp_txt = (
        f"{html.escape(top_imp['label'])} ({top_imp['delta']:+.2f})"
        if top_imp else "—"
    )
    best_day = data.get("best_day")
    best_txt = f"{best_day['date']} ({best_day['score']:.2f})" if best_day else "—"
    dim_rows = "".join(
        f"<tr><th>{html.escape(k)}</th><td>{v if v is not None else '—'}</td></tr>"
        for k, v in (s.get("dims") or {}).items()
    )
    return (
        "<!doctype html>\n"
        "<html lang=\"zh-CN\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        f"<title>DailyLumen · {title}</title>\n"
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;max-width:780px;margin:2rem auto;padding:0 1rem;color:#1a2332;background:#f8fafc;}"
        "h1{color:#0a6b60;border-bottom:2px solid #d6f2eb;padding-bottom:.5rem;}"
        ".cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:1rem 0;}"
        ".card{background:#fff;border:1px solid #d9e2ec;border-radius:12px;padding:12px 14px;}"
        ".label{font-size:12px;color:#5a6a78;}.val{font-size:22px;font-weight:700;margin-top:4px;}"
        "table{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden;margin-top:1rem;}"
        "th,td{padding:10px 12px;border-bottom:1px solid #e6edf3;text-align:left;}"
        "@media print{body{background:#fff;margin:0;}}"
        "</style>\n</head>\n<body>\n"
        f"<h1>DailyLumen {title}</h1>\n"
        "<div class=\"cards\">\n"
        f"<div class=\"card\"><div class=\"label\">记录天数</div><div class=\"val\">{s['days']} 天</div></div>\n"
        f"<div class=\"card\"><div class=\"label\">系统分均值</div><div class=\"val\">{s['system_avg'] or '—'}</div></div>\n"
        f"<div class=\"card\"><div class=\"label\">最长连续天数</div><div class=\"val\">{data['longest_streak']} 天</div></div>\n"
        f"<div class=\"card\"><div class=\"label\">最大进步项</div><div class=\"val\">{imp_txt}</div></div>\n"
        "</div>\n"
        f"<p><strong>里程碑峰值日：</strong>{html.escape(best_txt)} ｜ <strong>数据完整度：</strong>{s['completeness']['rate_pct']}%</p>\n"
        "<h2>四维均分</h2>\n<table><tbody>\n"
        f"{dim_rows}\n"
        "</tbody></table>\n"
        "<p style=\"color:#5a6a78;font-size:12px;margin-top:2rem;\">离线单文件生成，无任何外部依赖或外链。</p>\n"
        "</body>\n</html>\n"
    )


def _write_html(path: str, html_text: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    data = html_text.encode("utf-8")
    with open(path, "wb") as f:
        f.write(data)
    with open(path, "rb") as f:
        if f.read() != data:
            raise OSError(f"写盘回读校验失败: {path}")


def main_year(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {USAGE_YEAR}")
        return 0
    year_s = argv[0]
    if not (year_s.isdigit() and len(year_s) == 4):
        print(f"参数错误: 年份应为 4 位数字，收到 {year_s}", file=sys.stderr)
        return 2
    out_path = os.path.join(EXPORT_DIR, f"review-year-{year_s}.html")
    if "--out" in argv:
        idx = argv.index("--out")
        if idx + 1 < len(argv):
            out_path = argv[idx + 1]
    conn = init_db()
    try:
        data = collect_period(conn, title=f"{year_s} 年度回顾", where="date LIKE ?", params=(f"{year_s}-%",))
    finally:
        conn.close()
    if data is None:
        print(f"{year_s} 年暂无数据。")
        return 1
    page = render_offline_html(data)
    if "--stdout" in argv:
        print(page)
        return 0
    _write_html(out_path, page)
    print(f"[written] {out_path}")
    return 0


def main_quarter(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {USAGE_QUARTER}")
        return 0
    try:
        year, q, months = _quarter_months(argv[0])
    except ValueError as e:
        print(f"参数错误: {e}", file=sys.stderr)
        return 2
    out_path = os.path.join(EXPORT_DIR, f"review-quarter-{year}Q{q}.html")
    if "--out" in argv:
        idx = argv.index("--out")
        if idx + 1 < len(argv):
            out_path = argv[idx + 1]
    conn = init_db()
    try:
        data = collect_period(
            conn, title=f"{year} Q{q} 季度回顾",
            where="month IN (?, ?, ?)", params=months,
        )
    finally:
        conn.close()
    if data is None:
        print(f"{year}Q{q} 暂无数据。")
        return 1
    page = render_offline_html(data)
    if "--stdout" in argv:
        print(page)
        return 0
    _write_html(out_path, page)
    print(f"[written] {out_path}")
    return 0
