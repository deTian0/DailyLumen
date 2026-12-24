"""A2 · 1 页纸「个人使用说明书 / AI Context」。

严格控制在 ~600 字内，天然脱敏（无密钥、无具体账单明细），可直接复制给任意 AI 作为长期上下文。

用法:
    python -m review_tool persona [--days 90] [--write] [--out PATH] [--json]
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from typing import Any

from ..config import EXPORT_DIR, PROFILE
from ..storage.db import get_conn
from ..storage.finance_repo import compute_diet_cost_health
from .levers import collect_levers
from .themes import collect_patterns

DEFAULT_OUT = os.path.join(EXPORT_DIR, "个人使用说明书.md")


def _safe_body(conn) -> dict[str, Any] | None:
    try:
        from .body import collect as body_collect

        return body_collect(conn)
    except Exception:
        return None


def _safe_promises(conn, *, start: str | None = None, end: str | None = None) -> dict[str, Any] | None:
    try:
        from .promises import collect as promises_collect

        return promises_collect(conn, start=start, end=end)
    except Exception:
        return None


def _safe_tutor(conn) -> dict[str, Any] | None:
    try:
        from .tutor import collect as tutor_collect

        return tutor_collect(conn)
    except Exception:
        return None


def _safe_diet_finance(conn, protein_target: float | None) -> dict[str, Any] | None:
    try:
        return compute_diet_cost_health(conn, months=3, protein_target=protein_target)
    except Exception:
        return None


def _safe_training_summary(conn) -> str:
    try:
        wds = PROFILE.get("training_weekdays") or []
        wd_map = {0: "周一", 1: "周二", 2: "周三", 3: "周四", 4: "周五", 5: "周六", 6: "周日"}
        if wds:
            return "、".join(wd_map.get(int(d), str(d)) for d in wds)
        return "未固定训练日"
    except Exception:
        return "未配置"


def collect_persona(conn, *, days: int = 90) -> dict[str, Any]:
    """合成 1 页纸个人使用说明书结构化数据与 Markdown。"""
    macros = PROFILE.get("macro_targets") or {}
    protein_target = macros.get("protein_g")
    body = _safe_body(conn)
    levers = collect_levers(conn, target="energy", days=max(days, 90), top_n=3)
    patterns = collect_patterns(conn, days=days)
    promises = _safe_promises(conn, start=patterns.get("start"), end=patterns.get("end"))
    diet_fin = _safe_diet_finance(conn, protein_target)
    tutor = _safe_tutor(conn)

    # 1. 基础档案与目标
    profile_lines: list[str] = []
    if PROFILE.get("name"):
        profile_lines.append(f"- 称呼：{PROFILE['name']}")
    if PROFILE.get("height_cm"):
        profile_lines.append(f"- 身高：{PROFILE['height_cm']} cm")
    if body and body.get("latest"):
        w = body["latest"].get("weight_kg")
        tgt = body.get("targets") or {}
        tgt_txt = (
            f"（目标区间 {tgt.get('weight_kg_low')}–{tgt.get('weight_kg_high')} kg）"
            if tgt.get("weight_kg_low") and tgt.get("weight_kg_high")
            else ""
        )
        if w is not None:
            profile_lines.append(f"- 当前体重：{w} kg{tgt_txt}")
    if macros:
        p = macros.get("protein_g")
        c = macros.get("carbs_g")
        f = macros.get("fat_g")
        profile_lines.append(f"- 宏量目标：蛋白 {p or '—'}g / 碳水 {c or '—'}g / 脂肪 {f or '—'}g")
    profile_lines.append(f"- 训练节奏：{_safe_training_summary(conn)}")

    # 2. 状态开关 Top 3
    lever_lines: list[str] = []
    for i, lv in enumerate(levers.get("top_levers") or [], start=1):
        lever_lines.append(
            f"{i}. **{lv['label']}**：{lv['suggestion']}"
            f"（高状态 {lv['high_median_display']} vs 低状态 {lv['low_median_display']}）"
        )
    if not lever_lines:
        lever_lines.append("- 暂无足够数据提取状态开关。")

    # 3. 高频卡点与避坑规则
    pitfall_lines: list[str] = [f"- 场景规律：{patterns.get('summary_line') or '暂无明显规律'}"]
    if promises and promises.get("rate") is not None:
        pitfall_lines.append(f"- 近 {days} 天承诺兑现率：{round(float(promises['rate']) * 100)}%")
    top_co = [c for c in (patterns.get("cooccurrence") or []) if c.get("count", 0) > 0][:2]
    if top_co:
        pitfall_lines.append(
            "- 高频伴随因素：" + "、".join(f"{c['label']}({c['rate_pct']:.0f}%)" for c in top_co)
        )

    # 4. 饮食与消费画像（脱敏，不含账单明细）
    diet_lines: list[str] = []
    if diet_fin and diet_fin.get("available"):
        hs = diet_fin["high_spend_days"]
        diet_lines.append(
            f"- 餐饮结构：正餐占比 {diet_fin['meal_pct']}%，饮品/零食占比 {diet_fin['drink_snack_pct']}%"
        )
        if diet_fin.get("cost_per_protein_g") is not None:
            diet_lines.append(f"- 饮食性价比：平均每克蛋白质约 ¥{diet_fin['cost_per_protein_g']:.3f}")
        if hs.get("protein_hit_rate_pct") is not None:
            diet_lines.append(f"- 高花费日蛋白达标率：{hs['protein_hit_rate_pct']}%")
    else:
        diet_lines.append("- 暂无足够的餐饮与营养交叉数据。")

    # 5. 当前成长聚焦
    growth_lines: list[str] = []
    if tutor:
        paths = tutor.get("paths") or []
        if paths:
            names = [str(p.get("title") or p.get("key") or "") for p in paths[:3] if p]
            growth_lines.append("- 学习路径：" + "、".join(n for n in names if n))
        due_n = len(tutor.get("due_today") or [])
        over_n = len(tutor.get("overdue") or [])
        growth_lines.append(f"- 复习队列：今日待复习 {due_n} 项，逾期 {over_n} 项")
    if not growth_lines:
        growth_lines.append("- 持续复盘与输出，保持稳定节奏。")

    sections = [
        {"key": "profile", "title": "1. 基础档案与目标", "lines": profile_lines},
        {"key": "levers", "title": "2. 我的状态开关 Top 3", "lines": lever_lines},
        {"key": "pitfalls", "title": "3. 高频卡点与避坑规则", "lines": pitfall_lines},
        {"key": "diet", "title": "4. 饮食与消费画像（脱敏）", "lines": diet_lines},
        {"key": "growth", "title": "5. 当前成长聚焦", "lines": growth_lines},
    ]

    md_lines = [
        "# 个人使用说明书（AI Context）",
        "",
        f"> 生成于 {datetime.now().strftime('%Y-%m-%d')} · 统计窗口近 {days} 天 · 已脱敏（无密钥、无账单明细）",
        "",
    ]
    for sec in sections:
        md_lines.append(f"## {sec['title']}")
        md_lines.extend(sec["lines"])
        md_lines.append("")
    md_lines.append("> 给 AI 的协作提示：给出建议时优先围绕上述「状态开关」与「避坑规则」，避免空泛激励。")

    return {
        "days": int(days),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sections": sections,
        "markdown": "\n".join(md_lines) + "\n",
    }


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print("用法: python -m review_tool persona [--days 90] [--write] [--out PATH] [--json]")
        return 0
    days = 90
    write_file = "--write" in argv
    as_json = "--json" in argv
    out_path = DEFAULT_OUT
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--days" and i + 1 < len(argv):
            days = int(argv[i + 1])
            i += 1
        elif a == "--out" and i + 1 < len(argv):
            out_path = argv[i + 1]
            i += 1
        elif a in ("--write", "--json"):
            pass
        elif a.startswith("-"):
            print(f"未知选项: {a}", file=sys.stderr)
            return 2
        i += 1

    conn = get_conn()
    try:
        data = collect_persona(conn, days=days)
    finally:
        conn.close()

    if write_file:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(data["markdown"])
        if not as_json:
            print(f"[written] {out_path}")
            return 0

    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(data["markdown"])
    return 0
