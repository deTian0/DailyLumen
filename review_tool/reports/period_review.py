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

USAGE_YEAR = "review-year <YYYY> [--whitepaper] [--write] [--out PATH] [--stdout]"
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


def collect_whitepaper(conn, year: int) -> dict[str, Any] | None:
    """A3：聚合 2026 年度个人白皮书 6 个章节的数据（复用既有只读模块）。"""
    y = int(year)
    y_str = f"{y:04d}"
    period = collect_period(
        conn,
        title=f"{y_str} 年度白皮书",
        where="month BETWEEN ? AND ?",
        params=(y * 100 + 1, y * 100 + 12),
    )
    if period is None:
        return None

    # 1. 体征
    body = None
    try:
        from .body import collect as body_collect

        body = body_collect(conn)
    except Exception:
        body = None

    # 2. 训练与营养（当年统计）
    training_sessions = 0
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM training_sessions WHERE date LIKE ?",
            (f"{y_str}-%",),
        ).fetchone()
        training_sessions = int(row[0] or 0) if row else 0
    except Exception:
        training_sessions = 0

    diet_avg: dict[str, Any] = {}
    try:
        row = conn.execute(
            "SELECT AVG(diet_kcal), AVG(protein_g), AVG(carbs_g), AVG(fat_g) "
            "FROM daily_reviews WHERE date LIKE ? AND diet_kcal IS NOT NULL",
            (f"{y_str}-%",),
        ).fetchone()
        if row:
            diet_avg = {
                "kcal": round(float(row[0]), 0) if row[0] is not None else None,
                "protein_g": round(float(row[1]), 1) if row[1] is not None else None,
                "carbs_g": round(float(row[2]), 1) if row[2] is not None else None,
                "fat_g": round(float(row[3]), 1) if row[3] is not None else None,
            }
    except Exception:
        diet_avg = {}

    # 3. 状态开关 Top 3
    levers = None
    try:
        from .levers import collect_levers

        levers = collect_levers(conn, target="energy", days=365, end=f"{y_str}-12-31", top_n=3)
    except Exception:
        levers = None

    # 4. 卡点与承诺兑现
    patterns = None
    promises = None
    try:
        from .themes import collect_patterns

        patterns = collect_patterns(conn, days=365, end=f"{y_str}-12-31")
    except Exception:
        patterns = None
    try:
        from .promises import collect as promises_collect

        promises = promises_collect(conn, start=f"{y_str}-01-01", end=f"{y_str}-12-31")
    except Exception:
        promises = None

    # 5. 学习与阅读
    learn_minutes = 0.0
    try:
        row = conn.execute(
            "SELECT COALESCE(SUM(minutes), 0.0) FROM learning_logs WHERE date LIKE ?",
            (f"{y_str}-%",),
        ).fetchone()
        learn_minutes = round(float(row[0] or 0.0), 1) if row else 0.0
    except Exception:
        learn_minutes = 0.0

    # 6. 年度财务总览（无数据时优雅跳过）
    finance_year = None
    try:
        from ..storage.finance_repo import compute_annual_summary

        fy = compute_annual_summary(conn, y)
        if fy.get("available"):
            finance_year = fy
    except Exception:
        finance_year = None

    return {
        "year": y,
        "period": period,
        "body": body,
        "training_sessions": training_sessions,
        "diet_avg": diet_avg,
        "levers": levers,
        "patterns": patterns,
        "promises": promises,
        "learn_minutes": learn_minutes,
        "finance_year": finance_year,
    }


def render_whitepaper_markdown(data: dict[str, Any]) -> str:
    """将年度个人白皮书渲染为 Markdown（6 个章节）。"""
    y = data["year"]
    period = data["period"]
    s = period["summary"]
    lines = [
        f"# {y} 年度个人白皮书",
        "",
        f"> 数据范围：{y}-01-01 ~ {y}-12-31 · 累计记录 **{s['days']} 天** · 最长连续 **{period['longest_streak']} 天**",
        "",
        "## 1. 年度四维与体征曲线",
        "",
        f"- 系统分均值：**{s['system_avg'] or '—'}**（数据完整度 {s['completeness']['rate_pct']}%）",
    ]
    if period.get("best_day"):
        lines.append(f"- 里程碑峰值日：{period['best_day']['date']}（{period['best_day']['score']:.2f} 分）")
    if period.get("top_improvement"):
        ti = period["top_improvement"]
        lines.append(f"- 最大进步维度：{ti['label']}（{ti['delta']:+.2f}）")
    dims = s.get("dims") or {}
    if dims:
        lines.append("- 四维均分：" + " · ".join(f"{k} {v if v is not None else '—'}" for k, v in dims.items()))
    body = data.get("body")
    if body and body.get("latest"):
        lines.append(
            f"- 最新体征：体重 {body['latest'].get('weight_kg')} kg"
            + (f"（BMI {body.get('bmi')} · {body.get('bmi_band')}）" if body.get("bmi") else "")
        )

    lines.extend(["", "## 2. 年度训练与饮食达成", ""])
    lines.append(f"- 年度训练课次：**{data.get('training_sessions', 0)} 次**")
    da = data.get("diet_avg") or {}
    if da.get("kcal") is not None:
        lines.append(
            f"- 日均饮食：{da['kcal']:.0f} kcal · 蛋白 {da.get('protein_g') or '—'}g · "
            f"碳水 {da.get('carbs_g') or '—'}g · 脂肪 {da.get('fat_g') or '—'}g"
        )

    lines.extend(["", "## 3. 年度状态开关 Top 3", ""])
    lv_list = (data.get("levers") or {}).get("top_levers") or []
    if lv_list:
        for idx, lv in enumerate(lv_list, start=1):
            lines.append(
                f"{idx}. **{lv['label']}**（|d|={lv['abs_d']:.2f}）："
                f"高状态 {lv['high_median_display']} vs 低状态 {lv['low_median_display']} → {lv['suggestion']}"
            )
    else:
        lines.append("- 暂无足够数据计算年度状态开关。")

    lines.extend(["", "## 4. 年度卡点与承诺兑现", ""])
    pat = data.get("patterns")
    if pat:
        lines.append(f"- 场景规律：{pat.get('summary_line')}")
    pr = data.get("promises")
    if pr and pr.get("rate") is not None:
        lines.append(f"- 年度承诺兑现率：**{round(float(pr['rate']) * 100)}%**")

    lines.extend(["", "## 5. 年度阅读与学习", ""])
    lines.append(f"- 累计记录学习时长：**{data.get('learn_minutes', 0) / 60:.1f} 小时**（{data.get('learn_minutes', 0):.0f} 分钟）")

    lines.extend(["", "## 6. 年度财务总览与订阅断舍离", ""])
    fy = data.get("finance_year")
    if fy and fy.get("available"):
        sr = f"{fy['saving_rate']:.1f}%" if fy.get("saving_rate") is not None else "—"
        lines.append(
            f"- 总收入 ¥{fy['income_total']:,.2f} · 总支出 ¥{fy['expense_total']:,.2f} · "
            f"净结余 ¥{fy['net_saving']:,.2f}（储蓄率 {sr}）"
        )
        lines.append(
            f"- 订阅/会员累计 ¥{fy['subscriptions_total']:,.2f}（{len(fy['subscriptions'])} 项） · "
            f"小额高频(<¥20) {fy['small_freq_count']} 笔 / ¥{fy['small_freq_total']:,.2f}"
        )
        top_subs = (fy.get("subscriptions") or [])[:5]
        if top_subs:
            lines.append("- 订阅 Top 5：" + "、".join(f"{x['name']}(¥{x['total']:,.0f})" for x in top_subs))
    else:
        lines.append("- （本年度暂无财务流水，已优雅跳过。）")

    return "\n".join(lines) + "\n"


def _write_text_verified(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    data = text.encode("utf-8")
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
    whitepaper = "--whitepaper" in argv
    write_flag = "--write" in argv
    out_path = os.path.join(
        EXPORT_DIR,
        f"{year_s}-年度白皮书.md" if whitepaper else f"review-year-{year_s}.html",
    )
    if "--out" in argv:
        idx = argv.index("--out")
        if idx + 1 < len(argv):
            out_path = argv[idx + 1]
    conn = init_db()
    try:
        if whitepaper:
            wp = collect_whitepaper(conn, int(year_s))
            if wp is None:
                print(f"{year_s} 年暂无数据。")
                return 1
            md = render_whitepaper_markdown(wp)
            if write_flag or "--out" in argv:
                _write_text_verified(out_path, md)
                print(f"[written] {out_path}")
            else:
                print(md)
            return 0
        y_int = int(year_s)
        data = collect_period(
            conn,
            title=f"{year_s} 年度回顾",
            where="month BETWEEN ? AND ?",
            params=(y_int * 100 + 1, y_int * 100 + 12),
        )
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
