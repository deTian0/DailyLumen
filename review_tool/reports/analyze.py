"""周分析 / 月分析：从 SQLite 用 SQL 聚合，打印可读报告。

用法:
    python -m review_tool week            # 所有周汇总
    python -m review_tool week 32         # 指定 ISO 周
    python -m review_tool week 41 --write # 落盘周总结 md（幂等，需 --force 覆盖）
    python -m review_tool week 41 --polish [--write]  # 仅润色叙述（deepseek；R1）
    python -m review_tool month           # 当月 (最近一个月) 汇总
    python -m review_tool month 202608    # 指定月份 202608
    python -m review_tool month 202609 --write [--force] [--check]
    python -m review_tool month 202609 --polish [--write]

口径说明（重要）
----------------
「训练日运动达标」按**二态**统计（v1.3.2 起）：训练日未记录按 0 计，
直接落入「未达标」，不再保留「未记录」豁免态 ——「没填」即「没练」，
达成分母恒等于训练日总数：

    达标 2 / 4 天 = 50%（其中 1 天为描述折算，2 天未记录按 0 计）

历史背景：更早版本曾把「字段空着」与「没运动」混为一谈（v1.3.0 修复），
v1.3.1 引入折算后仍留「未记录」豁免；v1.3.2 用户拍板收口为二态。

另外，「运动时长_min」为空但「二、今日三件事」里提到俯卧撑等动作时，
该值会由 bodyweight 模块**折算**补上（``exercise_src='derived'``）。
报告里会把折算天数单独标出来，避免把估算值当成计时记录。

v1.8.0 起 ``--write`` 把结构化骨架落盘到 ``每日复盘/复盘/YYYY-MM/``；
关键发现 / 行动清单等叙事段**不自动生成**（默认不回填既有手写件）。
"""
from __future__ import annotations

import sys
from datetime import datetime

from ..config import DIMENSIONS, GENERATED_DIR  # noqa: F401
from ..core.learning import week_rollup
from ..core.util import minutes_to_clock  # noqa: F401
from ..storage.db import (
    COLUMNS,
    init_db,
    load_habit_logs,
    load_learning_logs,
    load_training,
)
from .analyze_render import (  # noqa: F401
    _HL_FIELDS,
    _PROMISE_KIND_ORDER,
    _WEEKDAY_CN,
    _daily_rows,
    _fmt_bedtime,
    _fmt_num,
    _hl_date,
    _md_bar,
    _prev_data_week,
    _render_highlights,
    _render_promise_section,
    _run_polish,
    _week_date_span,
    _write_text,
    render_month_md,
    render_week_draft_md,
    render_week_md,
    resolve_month_md_path,
    resolve_week_draft_path,
    resolve_week_md_path,
    week_highlights,
    write_month_md,
    write_week_draft_md,
    write_week_md,
)
from .promises import collect as collect_promises  # noqa: F401
from .streak import render_streaks, summarize_streaks
from .tutor import week_section_lines

DIM_LABEL = {
    "health_score": "健康", "work_score": "工作",
    "learn_score": "学习", "life_score": "生活",
}

# 数据完整度考察的核心字段（叙事型字段如 summary 不计入）
_CORE_FIELDS = [
    "training_day", "sleep_h", "sleep_quality", "bedtime", "exercise_min",
    "diet_kcal", "phone_h", "deepwork_h", "learn_h", "life_h",
]

_WEEK_FIELDS = [
    ("sleep_h", "睡眠"), ("phone_h", "屏幕"),
    ("deepwork_h", "深度工作"), ("diet_kcal", "饮食"),
    # v12/v18 睡眠结构扩展（只记录 + 趋势，不评分；均值为有记录日的平均）
    ("nap_min", "午睡"), ("deep_sleep_pct", "深睡"),
    ("awake_count", "清醒次数"),
    ("sleep_efficiency_pct", "睡眠效率"), ("bedtime_dev_min", "入睡偏差"),
]
_MONTH_FIELDS = [
    ("sleep_h", "睡眠"), ("sleep_quality", "睡眠质量"),
    ("phone_h", "屏幕"), ("deepwork_h", "深度工作"),
    ("diet_kcal", "饮食"),
    ("nap_min", "午睡"), ("deep_sleep_pct", "深睡"),
    ("awake_count", "清醒次数"),
    ("sleep_efficiency_pct", "睡眠效率"), ("bedtime_dev_min", "入睡偏差"),
]

# 标签对齐宽度（按显示列数，中日韩字符算 2 列）
_LABEL_WIDTH = 12


def _check_col(col: str) -> str:
    if col not in COLUMNS:
        raise ValueError(f"未知数据列: {col!r}")
    return col


def _avg(conn, col: str, where: str = "", params: tuple = ()) -> float | None:
    sql = f"SELECT AVG({_check_col(col)}) FROM daily_reviews"
    if where:
        sql += f" WHERE {where}"
    v = conn.execute(sql, params).fetchone()[0]
    return round(v, 2) if v is not None else None


def _bar(v: float | None, width: int = 10) -> str:
    if v is None:
        return ""
    filled = int(round(v / 10 * width))
    return "[" + "█" * filled + "·" * (width - filled) + "]"


def _pct(v: float | None) -> str:
    return f"{round(v * 100)}%" if v is not None else "-"


def _line(label: str, value, width: int = _LABEL_WIDTH) -> str:
    """中文标签行（按显示宽度对齐：中日韩字符按 2 列计）。"""
    dw = sum(2 if ord(ch) > 0x2E80 else 1 for ch in label)
    return f"  {label}{' ' * max(0, width - dw)}: {value}"


def _macro_stats(conn, where: str = "", params: tuple = ()) -> dict | None:
    """三大营养素结构化统计：日均碳水/脂肪/蛋白质 + 宏量热量与供能占比。

    carbs/fat/protein 按 4/9/4 kcal 每克折算。任一宏量都未记录时返回 None。
    """
    cond = f" WHERE {where}" if where else ""
    n, c, f, p = conn.execute(
        f"SELECT COUNT(carbs_g), AVG(carbs_g), AVG(fat_g), AVG(protein_g) "
        f"FROM daily_reviews{cond}",
        params,
    ).fetchone()
    if not n:
        return None
    c, f, p = round(c), round(f), round(p)
    kc, kf, kp = 4 * c, 9 * f, 4 * p
    total = kc + kf + kp
    if total <= 0:
        return None
    pc, pf = round(kc / total * 100), round(kf / total * 100)
    return {
        "days": n, "carbs_g": c, "fat_g": f, "protein_g": p, "kcal": total,
        "split_pct": {"carbs": pc, "fat": pf, "protein": 100 - pc - pf},
    }


def _macro_lines(macros: dict | None) -> str:
    """把宏量统计渲染成两行文本（无数据返回空串）。"""
    if not macros:
        return ""
    s = macros["split_pct"]
    return (
        _line("宏量日均", f"碳水 {macros['carbs_g']}g / 脂肪 {macros['fat_g']}g"
                          f" / 蛋白质 {macros['protein_g']}g (记录 {macros['days']} 天)") + "\n"
        + _line("估算宏量热量", f"{macros['kcal']} kcal ［碳水 {s['carbs']}%・"
                               f"脂肪 {s['fat']}%・蛋白质 {s['protein']}%］")
    )


def training_stats(conn, where: str, params: tuple) -> dict:
    """训练日运动二态统计（v1.3.2 口径）。

    total=训练日总数；done=达标(>0)；derived=描述折算；zero=未记录按 0 计；
    missing=仍无任何数据的天数（理论上仅存在于未重跑 ingest 的旧库）。
    """
    total, done, derived, zero, missing = conn.execute(
        "SELECT "
        "  SUM(CASE WHEN training_day=1 THEN 1 ELSE 0 END), "
        "  SUM(CASE WHEN training_day=1 AND exercise_min > 0 THEN 1 ELSE 0 END), "
        "  SUM(CASE WHEN training_day=1 AND exercise_src='derived' THEN 1 ELSE 0 END), "
        "  SUM(CASE WHEN training_day=1 AND exercise_src='zero' THEN 1 ELSE 0 END), "
        "  SUM(CASE WHEN training_day=1 AND exercise_min IS NULL THEN 1 ELSE 0 END) "
        f"FROM daily_reviews WHERE {where}",
        params,
    ).fetchone()
    total = total or 0
    done = done or 0
    derived = derived or 0
    zero = zero or 0
    missing = missing or 0
    return {
        "total": total,
        "recorded": total - missing,
        "done": done,
        "derived": derived,
        "zero": zero,
        "missing": missing,
    }


def derived_count(conn, where: str, params: tuple) -> int:
    """该区间内运动时长来自「描述折算」的天数（含非训练日）。"""
    return conn.execute(
        f"SELECT COUNT(*) FROM daily_reviews WHERE {where} AND exercise_src='derived'",
        params,
    ).fetchone()[0]


def _training_line(st: dict) -> str:
    total, done, missing = st["total"], st["done"], st["missing"]
    derived, zero = st.get("derived", 0), st.get("zero", 0)
    if total == 0:
        return _line("训练日运动", "无训练日记录")
    if missing == total:
        return _line("训练日运动", f"训练日 {total} 天均无运动数据（旧库未重跑 ingest）")
    text = f"达标 {done}/{total} 天 = {_pct(done / total)}"
    notes = []
    if derived:
        notes.append(f"{derived} 天为描述折算")
    if zero:
        notes.append(f"{zero} 天未记录按 0 计")
    if notes:
        text += f"（其中 {'，'.join(notes)}）"
    if missing:
        text += f"  ⚠️ 另有 {missing} 天无数据（旧库未重跑 ingest）"
    return _line("训练日运动", text)


def completeness(conn, where: str, params: tuple) -> tuple[float, list[tuple[str, int]]]:
    """核心字段完整度 -> (完整率, [(字段, 缺失天数), ...] 按缺失降序)。"""
    null_exprs = ", ".join(f"SUM({col} IS NULL)" for col in _CORE_FIELDS)
    row = conn.execute(
        f"SELECT COUNT(*), {null_exprs} FROM daily_reviews WHERE {where}", params
    ).fetchone()
    n = int(row[0] or 0) if row else 0
    if not n:
        return 0.0, []
    missing: list[tuple[str, int]] = []
    for idx, col in enumerate(_CORE_FIELDS, start=1):
        m = int(row[idx] or 0)
        if m:
            missing.append((col, m))
    missing.sort(key=lambda x: -x[1])
    filled = n * len(_CORE_FIELDS) - sum(m for _, m in missing)
    return filled / (n * len(_CORE_FIELDS)), missing


def track_adherence(conn, where: str, params: tuple) -> dict:
    """周期内个人打卡依从率（按 ``item_key`` 聚合，按 ``category`` 分组）。

    口径与 ``pipeline/export._adherence`` 一致：完成率 = done 次数 / 有记录次数。
    键来自入库时 ``core/tracks`` 归一化结果 —— **不重造 ID 规则**。
    打卡**不参与四维评分**；与 ClickUp「习惯与打卡」永久分离。

    返回 ``{"items": [...], "categories": [...], "by_week": [...]}``；
    无打卡行时三项皆空列表。
    """
    rows = conn.execute(
        "SELECT pt.category, pt.item_key, MAX(pt.item) AS item, "
        "       COUNT(*) AS recorded, "
        "       SUM(CASE WHEN pt.done=1 THEN 1 ELSE 0 END) AS done "
        "FROM personal_tracks pt "
        "JOIN daily_reviews dr ON dr.date = pt.date "
        f"WHERE {where} "
        "GROUP BY pt.category, pt.item_key "
        "ORDER BY pt.category, pt.item_key",
        params,
    ).fetchall()
    items: list[dict] = []
    cat_acc: dict[str, dict] = {}
    for r in rows:
        recorded = int(r["recorded"] or 0)
        done = int(r["done"] or 0)
        rate = round(done / recorded, 4) if recorded else None
        cat = r["category"]
        items.append({
            "category": cat,
            "item_key": r["item_key"],
            "item": r["item"],
            "recorded": recorded,
            "done": done,
            "adherence": rate,
        })
        bucket = cat_acc.setdefault(cat, {"recorded": 0, "done": 0})
        bucket["recorded"] += recorded
        bucket["done"] += done

    categories = []
    for cat in sorted(cat_acc):
        b = cat_acc[cat]
        categories.append({
            "category": cat,
            "recorded": b["recorded"],
            "done": b["done"],
            "adherence": round(b["done"] / b["recorded"], 4) if b["recorded"] else None,
        })

    # 周期内按 ISO 周的总体依从率（可选趋势；单周时通常只有一行）
    week_rows = conn.execute(
        "SELECT dr.iso_week AS iso_week, "
        "       COUNT(*) AS recorded, "
        "       SUM(CASE WHEN pt.done=1 THEN 1 ELSE 0 END) AS done "
        "FROM personal_tracks pt "
        "JOIN daily_reviews dr ON dr.date = pt.date "
        f"WHERE {where} "
        "GROUP BY dr.iso_week "
        "ORDER BY dr.iso_week",
        params,
    ).fetchall()
    by_week = []
    for r in week_rows:
        recorded = int(r["recorded"] or 0)
        done = int(r["done"] or 0)
        by_week.append({
            "iso_week": r["iso_week"],
            "recorded": recorded,
            "done": done,
            "adherence": round(done / recorded, 4) if recorded else None,
        })

    return {"items": items, "categories": categories, "by_week": by_week}


def habit_adherence(conn, where: str, params: tuple) -> dict:
    """周期内行为习惯依从率（按 ``habit_key`` 聚合）。

    与 ``track_adherence``（补剂/护肤）**分栏不混**（R3）。
    完成率 = done 次数 / 有记录次数；不参与四维（G5）。
    """
    dates = [
        r[0] for r in conn.execute(
            f"SELECT date FROM daily_reviews WHERE {where} ORDER BY date",
            params,
        )
    ]
    if not dates:
        return {"items": [], "by_week": []}
    rows = load_habit_logs(conn, start=dates[0], end=dates[-1])
    date_set = set(dates)
    # 仅计入本周期有复盘日的习惯行
    filtered = [r for r in rows if r["date"] in date_set]

    acc: dict[str, dict] = {}
    for r in filtered:
        key = r["habit_key"]
        b = acc.setdefault(key, {
            "habit_key": key, "item": r["item"], "recorded": 0, "done": 0,
        })
        b["recorded"] += 1
        if int(r["done"] or 0) == 1:
            b["done"] += 1
        if r["item"]:
            b["item"] = r["item"]

    items = []
    for key in sorted(acc):
        b = acc[key]
        rate = round(b["done"] / b["recorded"], 4) if b["recorded"] else None
        items.append({**b, "adherence": rate})

    # 按 ISO 周总体依从率
    week_of = {
        r[0]: r[1] for r in conn.execute(
            f"SELECT date, iso_week FROM daily_reviews WHERE {where}", params
        )
    }
    week_acc: dict[int, dict] = {}
    for r in filtered:
        wk = week_of.get(r["date"])
        if wk is None:
            continue
        b = week_acc.setdefault(wk, {"recorded": 0, "done": 0})
        b["recorded"] += 1
        if int(r["done"] or 0) == 1:
            b["done"] += 1
    by_week = []
    for wk in sorted(week_acc):
        b = week_acc[wk]
        by_week.append({
            "iso_week": wk,
            "recorded": b["recorded"],
            "done": b["done"],
            "adherence": round(b["done"] / b["recorded"], 4) if b["recorded"] else None,
        })
    return {"items": items, "by_week": by_week}


def _track_adherence_lines(adh: dict | None) -> list[str]:
    """渲染「个人打卡依从率」段落；无数据时给一行说明。"""
    L: list[str] = []
    L.append("")
    L.append("  ---- 个人打卡依从率（不计入四维评分）----")
    if not adh or not adh.get("items"):
        L.append(_line("打卡", "本周期无 personal_tracks 记录"))
        return L
    for it in adh["items"]:
        rate = _pct(it["adherence"])
        L.append(_line(
            f"{it['category']}/{it['item_key']}",
            f"{rate}（{it['done']}/{it['recorded']}）· {it['item']}",
        ))
    if adh.get("categories"):
        L.append(_line("类别小计", ""))
        for c in adh["categories"]:
            L.append(_line(
                f"  · {c['category']}",
                f"{_pct(c['adherence'])}（{c['done']}/{c['recorded']}）",
            ))
    weeks = adh.get("by_week") or []
    if len(weeks) >= 2:
        bits = [f"W{w['iso_week']} {_pct(w['adherence'])}" for w in weeks]
        L.append(_line("周趋势", " → ".join(bits)))
    return L


def _habit_adherence_lines(adh: dict | None) -> list[str]:
    """渲染「行为习惯依从率」段落（与补剂分栏）。"""
    L: list[str] = []
    L.append("")
    L.append("  ---- 行为习惯依从率（不计入四维评分 · 与补剂分栏）----")
    if not adh or not adh.get("items"):
        L.append(_line("习惯", "本周期无 habit_logs 记录"))
        return L
    for it in adh["items"]:
        L.append(_line(
            it["habit_key"],
            f"{_pct(it['adherence'])}（{it['done']}/{it['recorded']}）· {it['item']}",
        ))
    weeks = adh.get("by_week") or []
    if len(weeks) >= 2:
        bits = [f"W{w['iso_week']} {_pct(w['adherence'])}" for w in weeks]
        L.append(_line("周趋势", " → ".join(bits)))
    return L


def learning_week(conn, where: str, params: tuple) -> dict:
    """周期内学习记录汇总（独立指标区，不计入四维）。

    F2：附带 ``learn_h`` 投入兜底字段；本函数不拉书单旁证（不触网）。
    """
    from .tutor import enrich_week_hours_from_logs

    dates = [
        r[0] for r in conn.execute(
            f"SELECT date FROM daily_reviews WHERE {where} ORDER BY date",
            params,
        )
    ]
    if not dates:
        week = week_rollup([])
        return enrich_week_hours_from_logs(week, [], [])
    logs = [
        dict(r) for r in load_learning_logs(
            conn, start=dates[0], end=dates[-1]
        )
        if r["date"] in set(dates)
    ]
    week = week_rollup(logs)
    learn_h_rows = [
        {"date": r[0], "learn_h": r[1]}
        for r in conn.execute(
            "SELECT date, learn_h FROM daily_reviews "
            "WHERE date BETWEEN ? AND ? ORDER BY date",
            (dates[0], dates[-1]),
        ).fetchall()
        if r[0] in set(dates)
    ]
    return enrich_week_hours_from_logs(week, logs, learn_h_rows)


def _learning_week_lines(week: dict | None) -> list[str]:
    """渲染「学习记录」段落（独立指标区）。"""
    L: list[str] = []
    L.append("")
    L.append("  ---- 学习记录（不计入四维评分）----")
    L.extend(week_section_lines(week or {}))
    return L


def _training_structure_lines(ts: dict | None) -> list[str]:
    """渲染「训练结构」段落（独立指标区）。"""
    L: list[str] = []
    L.append("")
    L.append("  ---- 训练结构（不计入四维评分）----")
    if not ts or not ts.get("sessions"):
        L.append(_line("训练明细", "本周期无 training_sessions 记录"))
        return L
    L.append(_line(
        "课次/动作",
        f"{ts['sessions']} 课 / {ts['items']} 条明细",
    ))
    for day in ts.get("by_date") or []:
        moves = "、".join(day.get("moves") or []) or "—"
        plan = day.get("plan_name") or "—"
        mins = day.get("total_min")
        mins_s = f"{mins}min" if mins is not None else "—"
        L.append(_line(day["date"], f"{plan} · {mins_s} · {moves}"))
    for m in (ts.get("by_move") or [])[:8]:
        L.append(_line(
            f"  · {m['item_key']}",
            f"{m['sessions']} 次 · 体积合计 {m['volume']}",
        ))
    return L


def collect(conn, where: str, params: tuple, title: str) -> dict | None:
    """把周 / 月报告涉及的全部数字收集成结构化 dict（渲染与 JSON 共用同一份数据）。

    返回 None 表示该区间没有任何记录。要点：**先取数、再渲染**，
    这样 `--json` 与文本报告不可能出现口径分歧。
    """
    fields = _MONTH_FIELDS if "month" in where else _WEEK_FIELDS
    avg_cols = [*DIMENSIONS, "system_score", "commute_done", "breakfast_on_time",
                *(col for col, _ in fields)]
    avg_sql = ", ".join(f"AVG({c})" for c in avg_cols)
    agg = conn.execute(
        f"SELECT COUNT(*), {avg_sql} FROM daily_reviews WHERE {where}", params
    ).fetchone()
    n = int(agg[0] or 0) if agg else 0
    if not n:
        return None

    def _agg(i: int) -> float | None:
        v = agg[i]
        return round(v, 2) if v is not None else None

    dim_count = len(DIMENSIONS)
    dims = {DIM_LABEL[d]: _agg(1 + i) for i, d in enumerate(DIMENSIONS)}
    system_avg = _agg(1 + dim_count)
    commute_pct = agg[2 + dim_count]
    breakfast_pct = agg[3 + dim_count]
    field_base = 4 + dim_count
    field_avgs = {lbl: _agg(field_base + i) for i, (_col, lbl) in enumerate(fields)}

    rate, missing = completeness(conn, where, params)
    worst = min(
        ((DIM_LABEL[d], dims[DIM_LABEL[d]]) for d in DIMENSIONS),
        key=lambda x: x[1] if x[1] is not None else 99,
    )
    return {
        "title": title,
        "days": n,
        "system_avg": system_avg,
        "dims": dims,
        "breakfast_on_time_pct": breakfast_pct,   # 0-1 浮点，渲染走 _pct
        "commute_pct": commute_pct,
        "training": training_stats(conn, where, params),
        "derived_days": derived_count(conn, where, params),
        "field_avgs": field_avgs,
        "macros": _macro_stats(conn, where, params),
        "completeness": {
            "rate": round(rate, 4),
            "rate_pct": round(rate * 100),
            "missing": [{"field": c, "days": m} for c, m in missing],
        },
        "worst_dim": {"name": worst[0], "value": worst[1]},
        "track_adherence": track_adherence(conn, where, params),
        "habit_adherence": habit_adherence(conn, where, params),
        "streaks": _streaks_for_scope(conn, where, params),
        "training_structure": training_structure(conn, where, params),
        "learning_week": learning_week(conn, where, params),
    }


def training_structure(conn, where: str, params: tuple) -> dict:
    """周期内训练课 / 动作明细汇总（独立指标区，不计入四维）。

    返回 ``{"sessions": n, "items": n, "by_date": [...], "by_move": [...]}``。
    """
    # 用 daily_reviews 日期集合限定窗口（与 where 口径一致）
    dates = [
        r[0] for r in conn.execute(
            f"SELECT date FROM daily_reviews WHERE {where} ORDER BY date",
            params,
        )
    ]
    if not dates:
        return {"sessions": 0, "items": 0, "by_date": [], "by_move": []}
    data = load_training(conn, start=dates[0], end=dates[-1])
    date_set = set(dates)
    sessions = [dict(r) for r in data["sessions"] if r["date"] in date_set]
    items = [dict(r) for r in data["items"] if r["date"] in date_set]

    by_date_map: dict[str, dict] = {}
    for s in sessions:
        bucket = by_date_map.setdefault(s["date"], {
            "date": s["date"],
            "plan_name": None,
            "total_min": None,
            "moves": [],
        })
        if s["plan_name"] and not bucket["plan_name"]:
            bucket["plan_name"] = s["plan_name"]
        if s["total_min"] is not None:
            bucket["total_min"] = (bucket["total_min"] or 0) + int(s["total_min"])
    for it in items:
        bucket = by_date_map.setdefault(it["date"], {
            "date": it["date"], "plan_name": None, "total_min": None, "moves": [],
        })
        bit = it["item_key"]
        if it["sets"] is not None and it["reps"] is not None:
            bit += f" {it['sets']}×{it['reps']}"
        elif it["minutes"] is not None:
            bit += f" {it['minutes']}min"
        if it["load_kg"] is not None:
            bit += f" @{it['load_kg']}kg"
        bucket["moves"].append(bit)

    move_acc: dict[str, dict] = {}
    for it in items:
        key = it["item_key"]
        b = move_acc.setdefault(key, {"item_key": key, "sessions": 0, "volume": 0})
        b["sessions"] += 1
        if it["sets"] is not None and it["reps"] is not None:
            b["volume"] += int(it["sets"]) * int(it["reps"])

    return {
        "sessions": len(sessions),
        "items": len(items),
        "by_date": [by_date_map[d] for d in sorted(by_date_map)],
        "by_move": sorted(move_acc.values(), key=lambda x: (-x["sessions"], x["item_key"])),
    }


def _streaks_for_scope(conn, where: str, params: tuple) -> dict:
    """周期末日为 as_of；打卡键限于本周期出现过的 item_key。"""
    end = conn.execute(
        f"SELECT MAX(date) FROM daily_reviews WHERE {where}", params
    ).fetchone()[0]
    keys = [r[0] for r in conn.execute(
        "SELECT DISTINCT pt.item_key FROM personal_tracks pt "
        "JOIN daily_reviews dr ON dr.date = pt.date "
        f"WHERE {where} ORDER BY pt.item_key",
        params,
    )]
    return summarize_streaks(conn, as_of=end, track_keys=keys)


def render_summary(s: dict) -> str:
    """把 `collect()` 的结构化结果渲染成可读文本。"""
    L: list[str] = []
    L.append(f"\n{'=' * 52}")
    L.append(f"{s['title']}  (共 {s['days']} 天)")
    L.append(f"{'=' * 52}")
    L.append(_line("记录天数", s["days"]))
    L.append(_line("系统分均值", s["system_avg"]))
    for label, v in s["dims"].items():
        bar = _bar(v) if v else "  - "
        L.append(_line(f"{label}分均值", f"{v}  {bar}"))
    L.append(_line("早餐按时", _pct(s["breakfast_on_time_pct"])))
    # 通勤完成（v1.37.0 废弃，用户 2026-10-21 拍板）：通勤是固定的 2×2.4km/日，
    # 「今天通勤了吗」恒为是，打卡率 22.8% 只反映「懒得填」，不反映任何事实。
    # 列与解析保留（老 md 仍能入库），但**不再出现在任何报告里**。
    L.append(_training_line(s["training"]))
    if s["derived_days"]:
        L.append(_line("运动折算", f"{s['derived_days']} 天的运动时长由"
                                   "「三件事」描述折算（非计时记录）"))
    for lbl, v in s["field_avgs"].items():
        L.append(_line(f"{lbl}均值", v))
    ml = _macro_lines(s["macros"])
    if ml:
        L.append(ml)
    detail = "、".join(f"{m['field']}×{m['days']}"
                       for m in s["completeness"]["missing"][:6]) or "无"
    L.append(_line("数据完整度",
                   f"{s['completeness']['rate_pct']}%（核心字段缺失: {detail}）"))
    L.append(f"  >> 最差维度: {s['worst_dim']['name']} ({s['worst_dim']['value']})")
    L.extend(_track_adherence_lines(s.get("track_adherence")))
    L.extend(_habit_adherence_lines(s.get("habit_adherence")))
    L.extend(_training_structure_lines(s.get("training_structure")))
    L.extend(_learning_week_lines(s.get("learning_week")))
    if s.get("streaks"):
        L.append(render_streaks(s["streaks"]))
    return "\n".join(L)


def _report(conn, where: str, params: tuple, title: str) -> dict | None:
    """周 / 月共用的报告主体（文本渲染）。返回结构化结果供上层复用。"""
    s = collect(conn, where, params, title)
    if s is not None:
        print(render_summary(s))
    return s


def _dump(obj) -> None:
    """打印结构化 JSON（供 `--json` 使用）。"""
    import json
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def report_week(conn, iso_week: int | None = None, *, as_json: bool = False) -> list[dict]:
    """周汇总。`as_json=True` 时不打印文本，返回/打印结构化结果。"""
    cur = conn.execute(
        "SELECT iso_week FROM daily_reviews WHERE iso_week IS NOT NULL "
        "GROUP BY iso_week ORDER BY MIN(date)"
    )
    weeks = [r[0] for r in cur.fetchall()]
    if iso_week is not None:
        weeks = [w for w in weeks if w == iso_week]
    if not weeks:
        if not as_json:
            print("无可分析的周数据。")
        return []
    out: list[dict] = []
    for wk in weeks:
        s = collect(conn, "iso_week=?", (wk,), f"ISO 周 {wk}")
        if s is None:
            continue
        s["highlights"] = week_highlights(conn, wk)
        out.append(s)
        if not as_json:
            print(render_summary(s))
    if as_json:
        _dump(out)
    return out


def report_month(conn, month: int | None = None, *, as_json: bool = False) -> dict | None:
    """月汇总（含与上月的系统分趋势）。`as_json=True` 时输出结构化结果。"""
    if month is None:
        month = default_month(conn)
    if month is None:
        if not as_json:
            print("无任何数据。")
        return None
    n = conn.execute(
        "SELECT COUNT(*) FROM daily_reviews WHERE month=?", (month,)
    ).fetchone()[0]
    if not n:
        if not as_json:
            print(f"月份 {month} 暂无数据。")
        return None

    prev = conn.execute(
        "SELECT MAX(month) FROM daily_reviews WHERE month<?", (month,)
    ).fetchone()[0]
    trend = None
    if prev:
        prev_v = _avg(conn, "system_score", "month=?", (prev,))
        cur_v = _avg(conn, "system_score", "month=?", (month,))
        # 必须取整，否则会打印出 -0.010000000000000675 这种浮点尾差
        delta = round(cur_v - prev_v, 2) if (cur_v is not None and prev_v is not None) else None
        trend = {"prev_month": prev, "prev": prev_v, "current": cur_v, "delta": delta}

    if as_json:
        s = collect(conn, "month=?", (month,), f"月份 {month}")
        if s is not None:
            s["trend"] = trend
            _dump(s)
        return s

    _report(conn, "month=?", (month,), f"月份 {month}")
    if trend:
        d = trend["delta"]
        arrow = "▲" if (d and d > 0) else ("▼" if d and d < 0 else "—")
        print(_line("系统分趋势",
                    f"{trend['prev']} -> {trend['current']}  {arrow} {d}"))
    return None


# ---------------------------------------------------------------------------
# md 落盘（v1.8.0）：结构化骨架，对齐现行手写件的章节 / 表头
# ---------------------------------------------------------------------------

def default_month(conn) -> int | None:
    """默认月份 = 库内最新月（CLI ``month`` 与 Web 月报共用口径）。"""
    return conn.execute("SELECT MAX(month) FROM daily_reviews").fetchone()[0]


def default_week(conn) -> tuple[int, int] | None:
    """默认周 = 库内最新入库日所在的 ``(ISO 年, ISO 周)``。无数据返回 None。"""
    latest = conn.execute("SELECT MAX(date) FROM daily_reviews").fetchone()[0]
    if not latest:
        return None
    y, w, _ = datetime.strptime(latest, "%Y-%m-%d").isocalendar()
    return y, w


def week_iso_years(conn, iso_week: int) -> list[int]:
    """库内 ``iso_week`` 命中行实际分布在哪些 ISO 年（PRE-06 跨年歧义探测）。

    库只存 ``iso_week`` 整数不存年；CLI ``week N`` 口径保持不变（按周号聚合），
    Web 侧据此校验 ``year`` 与数据一致、并在多年混叠时显式报歧义。
    """
    years = {
        datetime.strptime(r[0], "%Y-%m-%d").isocalendar()[0]
        for r in conn.execute(
            "SELECT date FROM daily_reviews WHERE iso_week=?", (iso_week,)
        )
    }
    return sorted(years)


def _main_week(
    conn, pos: list[str], *, as_json: bool, do_write: bool,
    do_force: bool, do_check: bool, do_polish: bool, do_draft: bool = False,
) -> int:
    wk = int(pos[1]) if len(pos) > 1 else None
    if do_draft:
        if wk is None:
            dw = default_week(conn)
            wk = dw[1] if dw else None
        if wk is None:
            print("无任何数据，无法生成周报草稿。")
            return 1
        path, status = write_week_draft_md(conn, wk, force=do_force, polish=do_polish)
        if status == "missing":
            print(f"ISO 周 {wk} 暂无数据。")
            return 1
        if status == "formal_exists":
            print(f"[skipped] 正式周总结已存在，拒绝覆盖: {path}")
            return 0
        print(f"[{status}] {path}")
        return 0
    if do_polish:
        if wk is None:
            print("用法: week <ISO周> --polish [--write]")
            return 2
        path = resolve_week_md_path(conn, wk)
        if not path:
            print(f"ISO 周 {wk} 暂无数据。")
            return 1
        return _run_polish(kind="week", path=path, write=do_write)
    if do_write or do_check:
        if wk is None:
            print("用法: week <ISO周> --write|--check [--force]")
            return 2
        path, status = write_week_md(conn, wk, force=do_force, check_only=do_check)
        if status == "missing" and not path:
            print(f"ISO 周 {wk} 暂无数据。")
            return 1
        print(f"[{status}] {path}")
        if not do_check:
            report_week(conn, wk, as_json=False)
        return 0 if status in ("written", "skipped", "ok") else 1
    report_week(conn, wk, as_json=as_json)
    return 0


def _main_month(
    conn, pos: list[str], argv: list[str], *, as_json: bool, do_write: bool,
    do_force: bool, do_check: bool, do_polish: bool,
) -> int:
    mon = int(pos[1]) if len(pos) > 1 else None
    if "--deep" in argv:
        mon = default_month(conn) if mon is None else mon
        if mon is None:
            print("无任何数据。")
            return 1
        from .monthly import build_month_deep
        res = build_month_deep(conn, mon)
        if res is None:
            print(f"月份 {mon} 暂无数据。")
            return 1
        print(f"[written] {res['md_path']}")
        print(f"[chart] {res['chart_path']}")
        return 0
    if do_polish:
        mon = default_month(conn) if mon is None else mon
        if mon is None:
            print("无任何数据。")
            return 1
        return _run_polish(kind="month", path=resolve_month_md_path(mon), write=do_write)
    if do_write or do_check:
        mon = default_month(conn) if mon is None else mon
        if mon is None:
            print("无任何数据。")
            return 1
        path, status = write_month_md(conn, mon, force=do_force, check_only=do_check)
        if status == "missing" and not path:
            print(f"月份 {mon} 暂无数据。")
            return 1
        print(f"[{status}] {path}")
        if not do_check:
            report_month(conn, mon, as_json=False)
        return 0 if status in ("written", "skipped", "ok") else 1
    report_month(conn, mon, as_json=as_json)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    opts = {
        "as_json": "--json" in argv,
        "do_write": "--write" in argv,
        "do_force": "--force" in argv,
        "do_check": "--check" in argv,
        "do_polish": "--polish" in argv,
    }
    do_draft = "--draft" in argv
    pos = [a for a in argv if not a.startswith("-")]
    conn = init_db()
    try:
        mode = pos[0] if pos else "month"
        if mode == "week":
            return _main_week(conn, pos, do_draft=do_draft, **opts)
        if mode == "month":
            return _main_month(conn, pos, argv, **opts)
        print("用法: python -m review_tool [week|month] [周号|月份] "
              "[--json] [--write] [--force] [--check] [--polish]")
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
