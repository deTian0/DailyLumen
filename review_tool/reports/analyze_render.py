"""周报 / 月报 Markdown 渲染、数据要点与落盘工具（从 ``reports/analyze.py`` 拆分）。

所有对外符号均在 ``reports/analyze.py`` 原路径兼容重导出。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

from ..config import GENERATED_DIR
from ..core.util import minutes_to_clock
from .promises import collect as collect_promises

_WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

_PROMISE_KIND_ORDER = ("improvement", "plan")

_HL_FIELDS: tuple[tuple[str, str, int], ...] = (
    ("system_score", "系统分", 2),
    ("health_score", "健康", 2),
    ("work_score", "工作", 2),
    ("learn_score", "学习", 2),
    ("life_score", "生活", 2),
    ("sleep_h", "睡眠(h)", 2),
    ("phone_h", "屏幕(h)", 2),
    ("deepwork_h", "深度工作(h)", 2),
    ("diet_kcal", "饮食(kcal)", 1),
)


def _pct_str(ratio: float | None) -> str:
    return "—" if ratio is None else f"{ratio * 100:.1f}%"


def _fmt_num(v, digits: int = 2) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{digits}f}".rstrip("0").rstrip(".") if digits else str(v)
    return str(v)


def _fmt_bedtime(mins) -> str:
    if mins is None:
        return "—"
    return minutes_to_clock(mins)


def _md_bar(v: float | None, width: int = 10) -> str:
    if v is None:
        return "—"
    filled = max(0, min(width, int(round(float(v) / 10 * width))))
    return "█" * filled + "░" * (width - filled)


def _week_date_span(conn, iso_week: int) -> tuple[str, str] | None:
    row = conn.execute(
        "SELECT MIN(date), MAX(date) FROM daily_reviews WHERE iso_week=?",
        (iso_week,),
    ).fetchone()
    if not row or not row[0]:
        return None
    return row[0], row[1]


def _daily_rows(conn, where: str, params: tuple) -> list[dict]:
    cols = (
        "date, weekday, training_day, health_score, work_score, learn_score, "
        "life_score, system_score, sleep_h, sleep_quality, bedtime, phone_h, "
        "deepwork_h, learn_h, life_h, diet_kcal"
    )
    return [dict(r) for r in conn.execute(
        f"SELECT {cols} FROM daily_reviews WHERE {where} ORDER BY date", params
    )]


def _render_promise_section(conn, start_date: str, end_date: str) -> list[str]:
    """周报里的承诺兑现段。只统计本周写下的承诺，对账对象是次日。"""
    res = collect_promises(conn, start=start_date, end=end_date)
    L: list[str] = []
    if not res["total"]:
        L.append("> 本周没有写下改进点 / 明日 Top 3。")
        return L

    c = res["counts"]
    kind_txt = " / ".join(f"{b['label']} {b['total']}" for b in res["by_kind"])
    L.append(
        f"> 本周写下 **{res['total']} 条**承诺（{kind_txt}）；"
        f"可判定 **{res['judged']} 条**，"
        f"兑现率 **{_pct_str(res['rate'])}**（只在可判定子集上算）。"
    )
    L.append(
        "> 判据一律来自次日已入库字段（学习时长 / 运动分钟 / 宏量 / 入睡时刻 / 打卡），"
        "判不了的记「无法判定」，次日没写复盘的记「次日未记录」—— **两者都不算没做到**。"
    )
    L += [
        "",
        "| 话题 | 条数 | 兑现 | 未兑现 | 无法判定 | 次日未记录 | 兑现率 |",
        "|------|------|------|--------|----------|------------|--------|",
    ]
    for b in res["by_bucket"]:
        L.append(
            f"| {b['label'] or '未归类'} | {b['total']} | {b['fulfilled']} | "
            f"{b['missed']} | {b['unmapped']} | {b['no_data']} | "
            f"{_pct_str(b['rate'])} |"
        )

    judged = [r for r in res["items"] if r["status"] in ("fulfilled", "missed")]
    if judged:
        L += ["", "**已判定明细**", ""]
        for r in judged:
            mark = "✓" if r["status"] == "fulfilled" else "✗"
            text = r["text"][:42] + "…" if len(r["text"]) > 42 else r["text"]
            L.append(f"- {mark} `{r['date']}` [{r['bucket_label']}] {text} —— {r['evidence']}")

    if c.get("unmapped"):
        L.append("")
        L.append(
            f"> 有 {c['unmapped']} 条无法判定：承诺没写可验证的数字，或落在没有对应字段的"
            "话题（生活琐事 / 工作任务）。想让它可核对，写成 `脂肪≤70g`、`23:30 前`、"
            "`60min` 这种形式。"
        )
    return L


def _prev_data_week(conn, iso_week: int) -> int | None:
    """上一个有数据的 ISO 周（按实际日历跨年排序，2027-W01 可正确回溯 2026-W53）。"""
    rows = conn.execute(
        "SELECT date, iso_week FROM daily_reviews WHERE iso_week IS NOT NULL ORDER BY date"
    ).fetchall()
    ordered: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for d_str, wk in rows:
        try:
            iy = datetime.strptime(d_str, "%Y-%m-%d").isocalendar()[0]
        except ValueError:
            continue
        key = (iy, int(wk))
        if key not in seen:
            seen.add(key)
            ordered.append(key)
    ordered.sort()
    idx = -1
    for i, (_iy, wk) in enumerate(ordered):
        if wk == iso_week:
            idx = i
    if idx > 0:
        return ordered[idx - 1][1]
    if idx == 0:
        return None
    row = conn.execute(
        "SELECT MAX(iso_week) FROM daily_reviews WHERE iso_week<?", (iso_week,)
    ).fetchone()
    return row[0] if row and row[0] is not None else None


def week_highlights(conn, iso_week: int) -> dict:
    """周报数据要点：环比（上一有数据周）/ 周内极值 / 系统分 ≥4.00 连续段。"""
    rows = _daily_rows(conn, "iso_week=?", (iso_week,))
    out: dict = {"iso_week": iso_week, "days": len(rows), "prev_week": None,
                 "deltas": [], "extremes": [], "streak": None}

    prev_wk = _prev_data_week(conn, iso_week)
    if prev_wk is not None:
        out["prev_week"] = prev_wk
        hl_sql = ", ".join(f"AVG({f})" for f, _, _ in _HL_FIELDS)
        cur_avgs = conn.execute(
            f"SELECT {hl_sql} FROM daily_reviews WHERE iso_week=?", (iso_week,)
        ).fetchone()
        prev_avgs = conn.execute(
            f"SELECT {hl_sql} FROM daily_reviews WHERE iso_week=?", (prev_wk,)
        ).fetchone()
        for idx, (f, label, _) in enumerate(_HL_FIELDS):
            c = round(cur_avgs[idx], 2) if cur_avgs and cur_avgs[idx] is not None else None
            p = round(prev_avgs[idx], 2) if prev_avgs and prev_avgs[idx] is not None else None
            if c is None and p is None:
                continue
            out["deltas"].append({
                "field": f, "label": label, "cur": c, "prev": p,
                "delta": round(c - p, 2) if (c is not None and p is not None) else None,
            })

    for f, label, _ in _HL_FIELDS:
        vals = [(r["date"], r[f]) for r in rows if r[f] is not None]
        if not vals:
            continue
        lo = min(vals, key=lambda x: x[1])
        hi = max(vals, key=lambda x: x[1])
        out["extremes"].append({
            "field": f, "label": label,
            "min": {"date": lo[0], "value": lo[1]},
            "max": {"date": hi[0], "value": hi[1]},
        })

    if rows:
        end_date = rows[-1]["date"]
        ok = {
            r[0] for r in conn.execute(
                "SELECT date FROM daily_reviews "
                "WHERE system_score IS NOT NULL AND ROUND(system_score, 2) >= 4.00"
            )
        }
        n = 0
        cur = datetime.strptime(end_date, "%Y-%m-%d")
        while cur.strftime("%Y-%m-%d") in ok:
            n += 1
            cur -= timedelta(days=1)
        week_dates = [r["date"] for r in rows]
        best = run = 0
        for d in week_dates:
            run = run + 1 if d in ok else 0
            best = max(best, run)
        out["streak"] = {
            "threshold": 4.00, "as_of": end_date, "cross_week": n,
            "in_week_best": best,
            "in_week_days": sum(1 for d in week_dates if d in ok),
            "week_days": len(week_dates),
        }
    return out


def _hl_date(d: str) -> str:
    return datetime.strptime(d, "%Y-%m-%d").strftime("%m-%d")


def _render_highlights(hl: dict) -> list[str]:
    """把 ``week_highlights`` 的结果渲染成 md 行（每条带依据数字）。"""
    L: list[str] = []
    if hl["prev_week"] is None:
        L += ["> 环比：无上一有数据周（或本周为全库首周），跳过。", ""]
    elif not hl["deltas"]:
        L += [f"> 环比：上一有数据周 = ISO 第 {hl['prev_week']} 周，但无可比字段。", ""]
    else:
        L += [
            f"**环比**（上一有数据周 = ISO 第 {hl['prev_week']} 周）", "",
            "| 指标 | 本周 | 上周 | Δ |",
            "|------|------|------|---|",
        ]
        for d in hl["deltas"]:
            dv = "—" if d["delta"] is None else f"{d['delta']:+.2f}"
            L.append(f"| {d['label']} | {_fmt_num(d['cur'])} | {_fmt_num(d['prev'])} | {dv} |")
        L.append("")
    if hl["extremes"]:
        L += ["**极值**（本周内）", ""]
        if hl["days"] < 7:
            L += [f"> ⚠️ 本周仅 **{hl['days']}** 天记录，极值为**不完整周**口径，跨周对比时注意。", ""]
        L += ["| 指标 | 最低 | 最高 |", "|------|------|------|"]
        for e in hl["extremes"]:
            mn, mx = e["min"], e["max"]
            L.append(
                f"| {e['label']} | {_fmt_num(mn['value'])}（{_hl_date(mn['date'])}） | "
                f"{_fmt_num(mx['value'])}（{_hl_date(mx['date'])}） |"
            )
        L.append("")
    st = hl["streak"]
    if st:
        L += [
            "**连续段**（系统分 ≥ 4.00）", "",
            f"- 截至 {_hl_date(st['as_of'])}：连续 **{st['cross_week']}** 天（跨周回溯，中断即停）。",
            f"- 本周内：最长连续 **{st['in_week_best']}** 天；达标 {st['in_week_days']}/{st['week_days']} 天。",
        ]
    return L


# ---------------------------------------------------------------------------
# 周报按 section 渲染
# ---------------------------------------------------------------------------

def _week_overview_section(
    s: dict, iso_week: int, d0: str, start: datetime, end: datetime
) -> list[str]:
    title = (
        f"# 周总结 · ISO 第 {iso_week} 周（{d0} {_WEEKDAY_CN[start.weekday()]} ~ "
        f"{end.strftime('%m-%d')} {_WEEKDAY_CN[end.weekday()]}）"
    )
    st = s["training"]
    train_txt = (
        f"{st['done']}/{st['total']}（{_pct_str(st['done'] / st['total'] if st['total'] else None)}）"
        if st["total"] else "无训练日"
    )
    items = (s.get("track_adherence") or {}).get("items") or []
    t_done = sum(i["done"] for i in items)
    t_rec = sum(i["recorded"] for i in items)
    track_txt = f"{t_done}/{t_rec}（{_pct_str(t_done / t_rec if t_rec else None)}）" if t_rec else "无记录"
    miss_txt = (
        "（核心字段缺失: "
        + "、".join(f"{m['field']}×{m['days']}" for m in s["completeness"]["missing"][:6])
        + "）。"
        if s["completeness"]["missing"] else "（核心字段无缺失）。"
    )
    L: list[str] = [
        title, "",
        f"> 由 DailyLumen 周分析脚本（`python -m review_tool week {iso_week} --write`）生成，"
        "数据源为 SQLite 单一库 `local/reviews.db`。",
        f"> 本周共 **{s['days']} 天**记录；数据完整度 **{s['completeness']['rate_pct']}%**{miss_txt}",
        "> ⚠️ **口径提示**：分数取**库的现行口径**。本文件为 `--write` 结构化骨架；"
        "关键发现 / 行动清单等叙事段不自动生成（默认不回填既有手写件）。",
        "", "## 一、四维总览", "",
        "| 维度 | 周均值 | 可视化 |",
        "|------|--------|--------|",
        f"| 系统 | **{_fmt_num(s['system_avg'])}** | {_md_bar(s['system_avg'])} |",
    ]
    for label, v in s["dims"].items():
        L.append(f"| {label} | **{_fmt_num(v)}** | {_md_bar(v)} |")
    fa = s["field_avgs"]
    sd = []
    if fa.get("午睡") is not None:
        sd.append(f"午睡 **{_fmt_num(fa['午睡'], 1)}min**")
    if fa.get("深睡") is not None:
        sd.append(f"深睡 **{_fmt_num(fa['深睡'], 1)}%**")
    if fa.get("清醒次数") is not None:
        sd.append(f"清醒 **{_fmt_num(fa['清醒次数'], 1)} 次**")
    if fa.get("睡眠效率") is not None:
        sd.append(f"效率 **{_fmt_num(fa['睡眠效率'], 1)}%**")
    if fa.get("入睡偏差") is not None:
        # 有符号分钟：正=晚、负=早
        sd.append(f"入睡偏差 **{_fmt_num(fa['入睡偏差'], 1)}min**")
    L += [
        "",
        "> 客观指标均值："
        f"**睡眠 {_fmt_num(fa.get('睡眠'))}h** ｜ **屏幕 {_fmt_num(fa.get('屏幕'))}h** ｜ "
        f"**深度工作 {_fmt_num(fa.get('深度工作'))}h** ｜ **饮食 {_fmt_num(fa.get('饮食'), 1)} kcal** ｜ "
        f"早餐按时 **{_pct_str(s['breakfast_on_time_pct'])}** ｜ "
        f"训练日运动达标 **{train_txt}** ｜ 打卡完成率 **{track_txt}**",
    ]
    if sd:
        L.append("> 睡眠结构均值（有记录日）：" + " ｜ ".join(sd))
    macros = s.get("macros")
    if macros:
        sp = macros["split_pct"]
        L.append(
            f"> 宏量日均（记录 {macros['days']} 天）："
            f"**碳水 {macros['carbs_g']}g ｜ 脂肪 {macros['fat_g']}g ｜ 蛋白质 {macros['protein_g']}g**"
            f"（估算 {macros['kcal']} kcal，碳水 {sp['carbs']}%・脂肪 {sp['fat']}%・蛋白 {sp['protein']}%）"
        )
    return L


def _week_daily_section(conn, iso_week: int, start: datetime, end: datetime) -> list[str]:
    L: list[str] = [
        "", f"## 二、每日明细（{start.strftime('%m-%d')} ~ {end.strftime('%m-%d')}）", "",
        "| 日期 | 星期 | 训练日 | 健康 | 工作 | 学习 | 生活 | 系统 | "
        "睡眠(h) | 质量 | 入睡 | 屏幕(h) | 深度(h) | 学习(h) | 生活(h) | 饮食(kcal) |",
        "|------|------|--------|------|------|------|------|------|"
        "---------|------|------|---------|---------|---------|---------|-----------|",
    ]
    for r in _daily_rows(conn, "iso_week=?", (iso_week,)):
        d = datetime.strptime(r["date"], "%Y-%m-%d")
        L.append(
            f"| {d.strftime('%m-%d')} | {_WEEKDAY_CN[d.weekday()]} | "
            f"{_fmt_num(r['training_day'], 0)} | "
            f"{_fmt_num(r['health_score'], 0)} | {_fmt_num(r['work_score'], 0)} | "
            f"{_fmt_num(r['learn_score'], 0)} | {_fmt_num(r['life_score'], 0)} | "
            f"{_fmt_num(r['system_score'])} | {_fmt_num(r['sleep_h'])} | "
            f"{_fmt_num(r['sleep_quality'], 0)} | {_fmt_bedtime(r['bedtime'])} | "
            f"{_fmt_num(r['phone_h'])} | {_fmt_num(r['deepwork_h'])} | "
            f"{_fmt_num(r['learn_h'])} | {_fmt_num(r['life_h'])} | "
            f"{_fmt_num(r['diet_kcal'], 0)} |"
        )
    return L


def _week_adherence_sections(s: dict) -> list[str]:
    items = (s.get("track_adherence") or {}).get("items") or []
    L: list[str] = ["", "## 四、个人打卡依从率（不计入四维评分）", ""]
    if not items:
        L.append("> 本周无 `personal_tracks` 记录。")
    else:
        L += ["| 类别 | item_key | 完成率 | 次数 | 展示名 |",
              "|------|----------|--------|------|--------|"]
        for it in items:
            L.append(
                f"| {it['category']} | {it['item_key']} | {_pct_str(it['adherence'])} | "
                f"{it['done']}/{it['recorded']} | {it['item']} |"
            )

    hitems = (s.get("habit_adherence") or {}).get("items") or []
    L += ["", "## 五、行为习惯依从率（不计入四维评分 · 与补剂分栏）", ""]
    if not hitems:
        L.append("> 本周无 `habit_logs` 记录。")
    else:
        L += ["| habit_key | 完成率 | 次数 | 展示名 |",
              "|-----------|--------|------|--------|"]
        for it in hitems:
            L.append(
                f"| {it['habit_key']} | {_pct_str(it['adherence'])} | "
                f"{it['done']}/{it['recorded']} | {it['item']} |"
            )
    return L


def _week_training_and_learning(s: dict) -> list[str]:
    ts = s.get("training_structure") or {}
    L: list[str] = ["", "## 六、训练结构（不计入四维评分）", ""]
    if not ts.get("sessions"):
        L.append("> 本周无 `training_sessions` 记录。")
    else:
        L.append(
            f"> 本周 **{ts['sessions']} 课 / {ts['items']} 条明细**"
            "（明细合计仅在 `运动时长_min` 为空时派生，见 R2）。"
        )
        L += ["", "| 日期 | 计划 | 合计(min) | 动作 |",
              "|------|------|-----------|------|"]
        for day in ts.get("by_date") or []:
            moves = "、".join(day.get("moves") or []) or "—"
            plan = day.get("plan_name") or "—"
            mins = day.get("total_min")
            L.append(f"| {day['date']} | {plan} | {mins if mins is not None else '—'} | {moves} |")

    lw = s.get("learning_week") or {}
    L += ["", "## 七、学习记录（不计入四维评分）", ""]
    topics = lw.get("topics") or []
    source = lw.get("hours_source") or "none"
    logs_m = lw.get("logs_minutes")
    used_h = lw.get("learn_h_used_total")
    used_days = lw.get("learn_h_used_days") or 0
    if not topics:
        L.append("> 本周无 `learning_logs` 记录。")
    if source == "logs":
        total_s = f"{logs_m:.0f} min" if logs_m is not None else "—"
        L.append(f"> 本周投入 **{total_s}**（learning_logs） · {lw.get('entries', 0)} 条 · {len(lw.get('days') or [])} 天。")
    elif source == "learn_h":
        hs = f"{used_h:g}h" if used_h is not None else "—"
        L.append(f"> 本周投入 **{hs}**（来自日汇总 learn_h；附录学习记录为空） · {used_days} 天。")
    elif source == "mixed":
        total_s = f"{logs_m:.0f} min" if logs_m is not None else "—"
        hs = f"{used_h:g}h" if used_h is not None else "—"
        L.append(f"> 本周投入 **{total_s}**（logs）+ **{hs}** 空日兜底（learn_h）；同日不双计。")
    if topics:
        L += ["", "| topic_key | 投入 | 次数 | 展示名 |",
              "|-----------|------|------|--------|"]
        for t in topics:
            m = t.get("minutes")
            ms = f"{m:.0f}" if m is not None else "—"
            L.append(f"| {t['topic_key']} | {ms} | {t['entries']} | {t['topic']} |")
        arts = lw.get("artifacts") or []
        if arts:
            L += ["", "**产出物**：", ""] + [f"- {a}" for a in arts]
    return L


def render_week_md(conn, iso_week: int, *, summary: dict | None = None) -> str | None:
    """渲染单周总结 markdown（结构化骨架）。无区间无数据返回 None。"""
    from .analyze import collect

    s = summary if summary is not None else collect(conn, "iso_week=?", (iso_week,), f"ISO 周 {iso_week}")
    if s is None:
        return None
    span = _week_date_span(conn, iso_week)
    assert span is not None
    d0, d1 = span
    start = datetime.strptime(d0, "%Y-%m-%d")
    end = datetime.strptime(d1, "%Y-%m-%d")

    L = _week_overview_section(s, iso_week, d0, start, end)
    L += _week_daily_section(conn, iso_week, start, end)
    L += ["", "## 三、数据要点（脚本计算 · 环比 / 极值 / 连续段）", ""]
    L += _render_highlights(week_highlights(conn, iso_week))
    from .anomalies import collect_anomalies

    wk_anoms = (collect_anomalies(conn, start_date=d0, end_date=d1) or {}).get("anomalies") or []
    if wk_anoms:
        L += ["", "**滚动基线异常点（28 天均值 ± k·σ）**", ""]
        for a in wk_anoms:
            arrow = "偏高" if a["direction"] == "high" else "偏低"
            L.append(
                f"- `{a['date']}` **{a['label']}** {a['value']}{a['unit']}"
                f"（{arrow}，基线均值 {a['mean']}{a['unit']}±{a['std']}，z={a['z']:+.2f}）"
            )
    L += _week_adherence_sections(s)
    L += _week_training_and_learning(s)
    from .phone_structure import collect_phone_structure, render_phone_structure_md

    phone = collect_phone_structure(conn, d0, d1)
    if phone.get("total_minutes"):
        L += render_phone_structure_md(phone)
    L += ["", "## 八、承诺兑现（次日证据型判定 · 不计入四维评分）", ""]
    L += _render_promise_section(conn, start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    from .week_experiments import collect_week_experiments, render_week_experiments_md

    exp_data = collect_week_experiments(
        conn,
        week_start=start.strftime("%Y-%m-%d"),
        week_end=end.strftime("%Y-%m-%d"),
    )
    L += render_week_experiments_md(exp_data)
    L += [
        "", "## 十、自动生成说明", "",
        "> 本文件由 CLI `--write` 落盘。关键发现 / 与上周对比 / 行动清单等叙事段"
        "请人工补写，或继续沿用既有手写周总结（默认**不**用本渲染器回填历史件）。",
        "", "---", "",
        f"*生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} ｜ "
        f"数据来源：local/reviews.db（ISO 周 {iso_week}）｜ "
        f"脚本：`python -m review_tool week {iso_week} --write`*",
        "",
    ]
    return "\n".join(L)


# ---------------------------------------------------------------------------
# 月报按 section 渲染
# ---------------------------------------------------------------------------

def _month_core_section(s: dict, month: int, d0: str, d1: str) -> list[str]:
    year, mon = divmod(month, 100)
    st = s["training"]
    train_txt = (
        f"{st['done']}/{st['total']} = {_pct_str(st['done'] / st['total'] if st['total'] else None)}"
        if st["total"] else "无训练日"
    )
    items = (s.get("track_adherence") or {}).get("items") or []
    t_done = sum(i["done"] for i in items)
    t_rec = sum(i["recorded"] for i in items)
    miss_bits = "、".join(f"{it['field']} × {it['days']}" for it in s["completeness"]["missing"][:6])
    L: list[str] = [
        f"# 月总结 · {year} 年 {mon} 月", "",
        f"> 由 DailyLumen 月分析脚本（`python -m review_tool month {month} --write`）生成。",
        f"> 统计窗口：**{d0} ~ {d1}**，共 **{s['days']} 个有效记录日**。",
        f"> 数据完整度 **{s['completeness']['rate_pct']}%**"
        + (f"（核心字段缺失：{miss_bits}）。" if miss_bits else "。"),
        "> ⚠️ **口径提示**：分数取**库的现行口径**。本文件为 `--write` 结构化骨架；诊断 / 行动清单等叙事段不自动生成。",
        "", "## 一、月度核心数字", "",
        "| 指标 | 本月 |",
        "|------|------|",
        f"| **系统分** | **{_fmt_num(s['system_avg'])}** |",
    ]
    for label, v in s["dims"].items():
        L.append(f"| {label}分 | {_fmt_num(v)} |")
    fa = s["field_avgs"]
    for key, unit in (("睡眠", "h"), ("睡眠质量", ""), ("屏幕", "h"),
                      ("深度工作", "h"), ("饮食", "kcal"),
                      ("午睡", "min"), ("深睡", "%"), ("清醒次数", "次"),
                      ("睡眠效率", "%"), ("入睡偏差", "min")):
        if key in fa:
            cell = f"{_fmt_num(fa[key])} {unit}".strip()
            L.append(f"| {key}均值 | {cell} |")
    track_cell = f"{_pct_str(t_done / t_rec)} ({t_done}/{t_rec})" if t_rec else "无记录"
    L += [
        f"| 早餐按时 | {_pct_str(s['breakfast_on_time_pct'])} |",
        f"| 训练日运动达标 | **{train_txt}** |",
        f"| 打卡完成率 | {track_cell} |",
    ]
    return L


def _month_weekly_and_adherence(conn, month: int, s: dict) -> list[str]:
    L: list[str] = [
        "", "## 二、周趋势（ISO 周）", "",
        "| 周 | 日期 | 天数 | 系统 | 健康 | 工作 | 学习 | 生活 |",
        "|----|------|------|------|------|------|------|------|",
    ]
    week_rows = conn.execute(
        "SELECT iso_week, MIN(date), MAX(date), COUNT(*), "
        "AVG(system_score), AVG(health_score), AVG(work_score), "
        "AVG(learn_score), AVG(life_score) "
        "FROM daily_reviews WHERE month=? GROUP BY iso_week ORDER BY MIN(date)",
        (month,),
    ).fetchall()
    for wk, a, b, n, sys_v, h, w, le, li in week_rows:
        da = datetime.strptime(a, "%Y-%m-%d").strftime("%m-%d")
        db = datetime.strptime(b, "%Y-%m-%d").strftime("%m-%d")
        L.append(
            f"| W{wk} | {da} ~ {db} | {n} | {_fmt_num(sys_v)} | {_fmt_num(h)} | "
            f"{_fmt_num(w)} | {_fmt_num(le)} | {_fmt_num(li)} |"
        )

    adh = s.get("track_adherence") or {}
    items = adh.get("items") or []
    L += ["", "## 三、个人打卡依从率（不计入四维评分）", ""]
    if not items:
        L.append("> 本月无 `personal_tracks` 记录。")
    else:
        L += ["| 类别 | item_key | 完成率 | 次数 |", "|------|----------|--------|------|"]
        for it in items:
            L.append(f"| {it['category']} | {it['item_key']} | {_pct_str(it['adherence'])} | {it['done']}/{it['recorded']} |")
        weeks = adh.get("by_week") or []
        if len(weeks) >= 2:
            L += ["", "> 周趋势：" + " → ".join(f"W{w['iso_week']} {_pct_str(w['adherence'])}" for w in weeks)]

    hadh = s.get("habit_adherence") or {}
    hitems = hadh.get("items") or []
    L += ["", "## 四、行为习惯依从率（不计入四维评分 · 与补剂分栏）", ""]
    if not hitems:
        L.append("> 本月无 `habit_logs` 记录。")
    else:
        L += ["| habit_key | 完成率 | 次数 |", "|-----------|--------|------|"]
        for it in hitems:
            L.append(f"| {it['habit_key']} | {_pct_str(it['adherence'])} | {it['done']}/{it['recorded']} |")
        hweeks = hadh.get("by_week") or []
        if len(hweeks) >= 2:
            L += ["", "> 周趋势：" + " → ".join(f"W{w['iso_week']} {_pct_str(w['adherence'])}" for w in hweeks)]
    return L


def render_month_md(conn, month: int, *, summary: dict | None = None) -> str | None:
    """渲染单月总结 markdown（结构化骨架）。"""
    from .analyze import collect

    s = summary if summary is not None else collect(conn, "month=?", (month,), f"月份 {month}")
    if s is None:
        return None
    span = conn.execute(
        "SELECT MIN(date), MAX(date) FROM daily_reviews WHERE month=?", (month,)
    ).fetchone()
    d0, d1 = span[0], span[1]

    L = _month_core_section(s, month, d0, d1)
    L += _month_weekly_and_adherence(conn, month, s)
    from .phone_structure import collect_phone_structure, render_phone_structure_md

    phone = collect_phone_structure(conn, d0, d1)
    if phone.get("total_minutes"):
        L += render_phone_structure_md(phone)
    L += [
        "", "## 五、自动生成说明", "",
        "> 本文件由 CLI `--write` 落盘。上下半月 / 工作日周末 / 熔断诊断等叙事段"
        "请人工补写（默认**不**回填既有手写月总结）。",
        "", "---", "",
        f"*生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} ｜ "
        f"数据来源：local/reviews.db（月份 {month}）｜ "
        f"脚本：`python -m review_tool month {month} --write`*",
        "",
    ]
    return "\n".join(L)


# ---------------------------------------------------------------------------
# 落盘与润色
# ---------------------------------------------------------------------------

def resolve_week_md_path(conn, iso_week: int, *, root: str | None = None) -> str | None:
    span = _week_date_span(conn, iso_week)
    if not span:
        return None
    root = root or GENERATED_DIR
    d0, d1 = span
    start = datetime.strptime(d0, "%Y-%m-%d")
    end = datetime.strptime(d1, "%Y-%m-%d")
    name = f"周总结-W{iso_week}-{start.strftime('%Y-%m-%d')}_{end.strftime('%m-%d')}.md"
    return os.path.join(root, d0[:7], name)


WEEK_DRAFT_MARKER = "<!-- dailylumen:week-draft-pending -->"


def resolve_week_draft_path(conn, iso_week: int, *, root: str | None = None) -> str | None:
    """周报草稿路径（与正式周总结同目录，带 ``-草稿.md`` 后缀，绝不覆盖正式件）。"""
    formal = resolve_week_md_path(conn, iso_week, root=root)
    if not formal:
        return None
    return formal[:-3] + "-草稿.md"


def render_week_draft_md(
    conn,
    iso_week: int,
    *,
    summary: dict | None = None,
    polish: bool = False,
) -> str | None:
    """渲染带「待确认」标记的周总结草稿（含上周数据 + 趋势 + 承诺兑现），可选 LLM 润色。"""
    base = render_week_md(conn, iso_week, summary=summary)
    if base is None:
        return None
    lines = base.splitlines()
    banner = [
        WEEK_DRAFT_MARKER,
        "> 📝 **状态：待确认（自动周报草稿）** —— 含上周四维数据、环比趋势与承诺兑现；"
        "不自动覆盖正式周总结，人工审阅后请去掉本标记或合入正式件。",
    ]
    if lines and lines[0].startswith("# "):
        out_text = "\n".join([lines[0], "", *banner, *lines[1:]]) + "\n"
    else:
        out_text = "\n".join([*banner, "", *lines]) + "\n"

    if polish:
        try:
            from .report_polish import polish_markdown

            res = polish_markdown(out_text, kind="week")
            if res.get("polished"):
                out_text = res["polished"]
        except Exception:
            # 润色失败时优雅降级为规则草稿，不阻塞主流程
            pass
    return out_text


def write_week_draft_md(
    conn,
    iso_week: int,
    *,
    root: str | None = None,
    force: bool = False,
    polish: bool = False,
) -> tuple[str, str]:
    """生成并落盘周报草稿。若正式周总结已存在且未传 force，返回 ``(formal_path, 'formal_exists')``。"""
    formal = resolve_week_md_path(conn, iso_week, root=root)
    if not formal:
        return "", "missing"
    if os.path.isfile(formal) and not force:
        return formal, "formal_exists"
    draft_path = resolve_week_draft_path(conn, iso_week, root=root)
    assert draft_path
    if os.path.isfile(draft_path) and not force:
        return draft_path, "skipped"
    text = render_week_draft_md(conn, iso_week, polish=polish)
    if text is None:
        return "", "missing"
    _write_text(draft_path, text)
    return draft_path, "written"


def resolve_month_md_path(month: int, *, root: str | None = None) -> str:
    root = root or GENERATED_DIR
    y, m = divmod(month, 100)
    return os.path.join(root, f"{y:04d}-{m:02d}", f"月总结-{month}.md")


def _write_text(path: str, text: str) -> None:
    """写盘并用回读校验（Windows 写盘不可信）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = text.replace("\r\n", "\n").encode("utf-8")
    with open(path, "wb") as f:
        f.write(data)
    with open(path, "rb") as f:
        back = f.read()
    if back != data:
        raise OSError(f"写盘回读失败: {path}")


def _strip_gen_line(t: str) -> str:
    return "\n".join(ln for ln in t.splitlines() if not ln.startswith("*生成时间："))


def write_week_md(conn, iso_week: int, *, root: str | None = None,
                  force: bool = False, check_only: bool = False) -> tuple[str, str]:
    """生成并落盘周总结。返回 ``(path, status)``，status ∈ written/skipped/diff/missing。"""
    text = render_week_md(conn, iso_week)
    if text is None:
        return "", "missing"
    path = resolve_week_md_path(conn, iso_week, root=root)
    assert path
    if check_only:
        if not os.path.isfile(path):
            return path, "missing"
        with open(path, "rb") as f:
            old = f.read().replace(b"\r\n", b"\n").decode("utf-8")
        return path, ("ok" if _strip_gen_line(old) == _strip_gen_line(text) else "diff")
    if os.path.isfile(path) and not force:
        return path, "skipped"
    _write_text(path, text)
    return path, "written"


def write_month_md(conn, month: int, *, root: str | None = None,
                   force: bool = False, check_only: bool = False) -> tuple[str, str]:
    text = render_month_md(conn, month)
    if text is None:
        return "", "missing"
    path = resolve_month_md_path(month, root=root)
    if check_only:
        if not os.path.isfile(path):
            return path, "missing"
        with open(path, "rb") as f:
            old = f.read().replace(b"\r\n", b"\n").decode("utf-8")
        return path, ("ok" if _strip_gen_line(old) == _strip_gen_line(text) else "diff")
    if os.path.isfile(path) and not force:
        return path, "skipped"
    _write_text(path, text)
    return path, "written"


def _run_polish(*, kind: str, path: str, write: bool) -> int:
    """润色已有周/月报叙述；默认 dry-run。"""
    from ..pipeline.deepseek import DeepSeekCredError, DeepSeekError, DeepSeekModeError
    from .report_polish import polish_markdown

    if not os.path.isfile(path):
        print(f"找不到已落盘报告: {path}", file=sys.stderr)
        print("请先 week/month --write 生成骨架后再 --polish。", file=sys.stderr)
        return 1
    with open(path, encoding="utf-8") as f:
        original = f.read()
    try:
        result = polish_markdown(original, kind=kind)
    except (DeepSeekModeError, DeepSeekCredError) as e:
        print(str(e), file=sys.stderr)
        return 2
    except (DeepSeekError, ValueError) as e:
        print(f"润色失败: {e}", file=sys.stderr)
        return 1

    if not result["changed"]:
        print(f"[polish] 无可润色叙述块或内容未变: {path}")
        return 0
    print(f"[polish] 可润色块 {result['block_count']}；changed=True")
    shown = 0
    for i, (a, b) in enumerate(zip(result["original"].splitlines(), result["polished"].splitlines(), strict=False)):
        if a != b:
            print(f"  L{i + 1}: - {a[:100]}")
            print(f"  L{i + 1}: + {b[:100]}")
            shown += 1
            if shown >= 8:
                print("  …")
                break
    if not write:
        print("[dry-run] 未写盘；确认后加 --write（仅叙述润色，表格/数字受 R1 保护）。")
        return 0
    _write_text(path, result["polished"])
    print(f"[written] {path}")
    return 0
