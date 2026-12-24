"""财务月报渲染与 ``finance`` CLI 子命令入口。

用法：
    python -m review_tool finance import <xlsx_path> [--yes] [--force]
    python -m review_tool finance monthly [YYYY-MM] [--coach-prompt] [--json] [--out <md_path>]
    python -m review_tool finance snapshot --month YYYY-MM --account <name> --kind asset|debt --balance <num> [--currency CNY] [--cny <num>]
    python -m review_tool finance snapshot --list [--month YYYY-MM]
    python -m review_tool finance budget --cat <cat1|_TOTAL_> --amount <num> [--month default|YYYY-MM]
    python -m review_tool finance budget --list [--month YYYY-MM]
    python -m review_tool finance year [YYYY] [--json] [--out FILE]
    python -m review_tool finance networth [--months 12] [--target-months 6] [--json]
    python -m review_tool finance diet [--months 3] [--json]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ..config import DB_PATH, PROFILE
from ..integrations.importers.suishouji_xlsx import compute_file_hash, parse_suishouji_xlsx
from ..storage.db import open_db
from ..storage.finance_repo import (
    apply_suishouji_rows,
    compute_annual_summary,
    compute_cross_insights,
    compute_diet_cost_health,
    compute_monthly_summary,
    compute_networth_series,
    get_effective_budgets,
    latest_transaction_month,
    list_available_years,
    list_balance_snapshots,
    preview_suishouji_rows,
    upsert_balance_snapshot,
    upsert_budget,
)


def _fmt_cny(val: float | None) -> str:
    if val is None:
        return "—"
    return f"¥{val:,.2f}"


def render_monthly_markdown(summary: dict[str, Any], cross: dict[str, Any]) -> str:
    """将月度财务摘要与复盘交叉统计渲染为中文 Markdown 报告。"""
    lines: list[str] = []
    m = summary["month"]
    lines.append(f"# {m} 月度财务复盘报告")
    lines.append("")

    # 1. 核心卡片
    lines.append("## 1. 核心指标")
    lines.append("")
    sr = f"{summary['saving_rate']:.1f}%" if summary["saving_rate"] is not None else "—"
    lines.append("| 指标 | 数值 | 说明 |")
    lines.append("|---|---:|---|")
    lines.append(f"| 总收入 | {_fmt_cny(summary['income_total'])} | 含当月所有收入 |")
    budget_note = ""
    if summary.get("total_budget") is not None:
        used = summary.get("budget_total_used_pct")
        budget_note = f"总预算 {_fmt_cny(summary['total_budget'])}（已用 {used}%）"
    lines.append(f"| 总支出 | {_fmt_cny(summary['expense_total'])} | {budget_note or '含退款负向冲抵'} |")
    lines.append(f"| 净结余 | {_fmt_cny(summary['net_saving'])} | 收入 − 支出 |")
    lines.append(f"| 储蓄率 | {sr} | 净结余 / 总收入 |")
    lines.append(
        f"| 数据完整度 | {summary['completeness_pct']:.1f}% | "
        f"{summary['active_days']}/{summary['days_in_month']} 天有流水 |"
    )
    lines.append(
        f"| 日均餐饮 | {_fmt_cny(summary['daily_food_avg'])} | "
        f"小额(<¥20) {summary['small_freq_count']} 笔 / {_fmt_cny(summary['small_freq_total'])} |"
    )
    cr = summary["credit_ratio"]
    lines.append(
        f"| 信用消费占比 | {cr['amount_pct']:.1f}% | "
        f"{cr['count']} 笔（{_fmt_cny(cr['total'])}） |"
    )

    nw = summary.get("net_worth")
    if nw:
        em = f"{nw['emergency_months']:.1f} 个月" if nw["emergency_months"] is not None else "—"
        lines.append(
            f"| 净资产（{nw['snapshot_month']}） | {_fmt_cny(nw['net_worth'])} | "
            f"资产 {_fmt_cny(nw['total_asset'])} / 负债 {_fmt_cny(nw['total_debt'])} |"
        )
        lines.append(
            f"| 应急金覆盖 | {em} | 流动资产 {_fmt_cny(nw['liquid_asset'])} |"
        )
    lines.append("")

    # 2. 支出结构与预算进度
    lines.append("## 2. 支出结构")
    lines.append("")
    lines.append("| 性质 | 金额 | 占比 |")
    lines.append("|---|---:|---:|")
    for k, info in summary["by_nature"].items():
        lines.append(f"| {k} | {_fmt_cny(info['amount'])} | {info['pct']:.1f}% |")
    lines.append("")

    if summary["by_cat1"]:
        lines.append("### 一级分类与预算进度")
        lines.append("")
        lines.append("| 一级分类 | 支出 | 占比 | 预算 | 执行率 |")
        lines.append("|---|---:|---:|---:|---:|")
        for item in summary["by_cat1"]:
            b_str = _fmt_cny(item["budget"]) if item["budget"] is not None else "—"
            u_str = f"{item['budget_used_pct']:.1f}%" if item["budget_used_pct"] is not None else "—"
            lines.append(f"| {item['cat1']} | {_fmt_cny(item['amount'])} | {item['pct']:.1f}% | {b_str} | {u_str} |")
        lines.append("")

    # 3. 异常漂移预警
    if summary["drift_alerts"]:
        lines.append("## 3. 类别漂移预警")
        lines.append("")
        for a in summary["drift_alerts"]:
            lines.append(
                f"- **{a['cat1']}**：{_fmt_cny(a['amount'])} "
                f"（近 6 月中位数 {_fmt_cny(a['median_6m'])}，**{a['ratio']}×**，+{_fmt_cny(a['diff'])}）"
            )
        lines.append("")

    # 4. 单笔 Top 10
    if summary["top_expenses"]:
        lines.append("## 4. 单笔支出 Top 10")
        lines.append("")
        lines.append("| 日期 | 分类 | 账户 | 金额 | 备注 |")
        lines.append("|---|---|---|---:|---|")
        for x in summary["top_expenses"]:
            cat = f"{x['cat1']}>{x['cat2']}" if x["cat2"] else x["cat1"]
            note = str(x["note"]).replace("|", "/")[:40]
            lines.append(f"| {x['date']} | {cat} | {x['account']} | {_fmt_cny(x['amount'])} | {note} |")
        lines.append("")

    # 5. 与每日复盘联动
    lines.append("## 5. 与每日复盘联动")
    lines.append("")
    ln = cross["late_night"]
    sleep_txt = f"，相关日均睡眠 {ln['avg_sleep_h']:.1f}h" if ln["avg_sleep_h"] is not None else ""
    lines.append(f"- **深夜消费（23:00–05:00）**：{ln['count']} 笔 / {_fmt_cny(ln['total'])}{sleep_txt}")

    ms = cross["mood_spend"]
    if ms.get("available"):
        lines.append(
            f"- **低分日 vs 高分日弹性支出**（评分中位数 {ms['median_score']}）："
            f"低分日（{ms['low_days']}天）日均 {_fmt_cny(ms['low_day_flex_avg'])} vs "
            f"高分日（{ms['high_days']}天）日均 {_fmt_cny(ms['high_day_flex_avg'])}"
        )

    roi = cross["roi"]
    if roi["learn_minutes"] is not None:
        lines.append(
            f"- **学习投入产出**：支出 {_fmt_cny(roi['learn_spend'])} / "
            f"学习 {roi['learn_minutes']:.0f} min（{_fmt_cny(roi['learn_cost_per_hour'])}/h）"
        )
    if roi["training_count"] is not None:
        lines.append(
            f"- **运动健身投入产出**：支出 {_fmt_cny(roi['fitness_spend'])} / "
            f"训练 {roi['training_count']} 次（{_fmt_cny(roi['cost_per_session'])}/次）"
        )
    if not cross.get("available"):
        lines.append("- （当月暂无每日复盘/学习/训练记录可联动）")

    return "\n".join(lines) + "\n"


def _cmd_import(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="finance import")
    p.add_argument("xlsx_path")
    p.add_argument("--yes", action="store_true", help="确认写入数据库")
    p.add_argument("--force", action="store_true", help="忽略 file_hash 去重强制重导")
    p.add_argument("--db", default=None)
    args = p.parse_args(argv)

    target_db = args.db or DB_PATH
    xlsx_path = Path(args.xlsx_path)
    file_hash = compute_file_hash(xlsx_path)
    parsed = parse_suishouji_xlsx(xlsx_path)
    with open_db(target_db, init=True) as conn:
        if not args.yes:
            pv = preview_suishouji_rows(conn, file_hash=file_hash, file_name=xlsx_path.name, parsed=parsed)
            print(f"[预览] 文件: {pv['file_name']}")
            print(f"  日期范围: {pv['date_range'][0]} ~ {pv['date_range'][1]}")
            print(f"  总行数: {pv['total_rows']} | 已导入过同文件: {'是' if pv['already_imported'] else '否'}")
            print(
                f"  新增: {pv['to_insert']} | 窗口内待删: {pv['to_delete']} | "
                f"未变: {pv['unchanged']} | 受保护人工标注: {pv['overrides_preserved']}"
            )
            for t, info in pv["by_type"].items():
                print(f"    - {t}: {info['count']} 笔, ¥{info['amount']:,.2f}")
            print("（预览模式未写库；确认无误请追加 --yes 执行入库）")
            return 0

        res = apply_suishouji_rows(conn, file_hash=file_hash, file_name=xlsx_path.name, parsed=parsed, force=args.force)
        conn.commit()
        if res["status"] == "skipped_duplicate":
            print(f"[跳过] 文件已导入过: {res['file_name']}（如需强制重导请加 --force）")
            return 0
        print(
            f"[完成] 导入 {res['file_name']}: 写入 {res['record_count']} 笔，"
            f"替换删除 {res['deleted']} 笔（窗口 {res['date_range'][0]} ~ {res['date_range'][1]}）"
        )
        return 0


def build_monthly_coach_context(conn, month: str) -> str:
    """Phase C：合成月度「AI 财务 × 成长教练包」（脱敏 ~1,200 字，不含密钥与完整流水明细）。"""
    from .persona import collect_persona

    m = month.strip()
    summary = compute_monthly_summary(conn, m)
    cross = compute_cross_insights(conn, m)
    persona = collect_persona(conn, days=90)
    pt = PROFILE.get("macro_targets", {}).get("protein_g")
    diet = compute_diet_cost_health(conn, months=3, protein_target=pt)

    exp_lines: list[str] = []
    try:
        from ..storage import experiments_repo as er

        active = er.list_active(conn)
        for ex in active[:5]:
            exp_lines.append(f"- [进行中] {ex.get('title') or ex.get('name') or ex.get('key')}：{ex.get('goal') or ex.get('note') or ''}")
    except Exception:
        exp_lines = []
    if not exp_lines:
        exp_lines.append("- （当前无进行中的微实验记录）")

    lines = [
        f"# {m} 月度 AI 财务 × 成长教练包（已脱敏）",
        "",
        "## 一、个人长期画像（1 页纸使用说明书摘要）",
        persona["markdown"].strip(),
        "",
        f"## 二、{m} 财务与健康核心摘要",
        f"- 总收入：{_fmt_cny(summary['income_total'])} · 总支出：{_fmt_cny(summary['expense_total'])} · "
        f"净结余：{_fmt_cny(summary['net_saving'])}（储蓄率 {summary['saving_rate'] if summary['saving_rate'] is not None else '—'}%）",
    ]
    if summary.get("total_budget") is not None:
        lines.append(f"- 总预算：{_fmt_cny(summary['total_budget'])}（已用 {summary.get('budget_total_used_pct')}%）")
    if summary.get("drift_alerts"):
        lines.append(
            "- 漂移预警：" + "、".join(
                f"{a['cat1']}({a['ratio']}×, {_fmt_cny(a['amount'])})"
                for a in summary["drift_alerts"]
            )
        )
    nw = summary.get("net_worth")
    if nw:
        em_t = nw.get("emergency_months_total")
        em_r = nw.get("emergency_months_rigid")
        lines.append(
            f"- 净资产：{_fmt_cny(nw['net_worth'])} · 应急金覆盖："
            f"总支出 {em_t if em_t is not None else '—'} 月 / 刚性 {em_r if em_r is not None else '—'} 月"
        )
    if diet.get("available"):
        lines.append(
            f"- 饮食性价比：正餐 {diet['meal_pct']}% / 饮品零食 {diet['drink_snack_pct']}% · "
            f"每克蛋白约 ¥{diet['cost_per_protein_g']:.3f}"
        )
    ln = cross.get("late_night") or {}
    lines.append(f"- 深夜消费（23:00–05:00）：{ln.get('count', 0)} 笔 / {_fmt_cny(ln.get('total', 0))}")

    lines.extend([
        "",
        "## 三、当前微实验进度",
        *exp_lines,
        "",
        "## 四、给 AI 教练的指令",
        "请基于以上数据（勿编造未提供的数字），只输出：",
        "1. **下月最多 2 个消费/储蓄微实验**（带可量化验收线，例如「饮品咖啡月支出 ≤ ¥150」）；",
        "2. **下月 1 个健康/习惯微实验**（对齐我的状态开关 Top 3）；",
        "3. 每个微实验给出 1 句「触发场景 → 最小替代动作」。",
    ])
    return "\n".join(lines) + "\n"


def _cmd_monthly(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="finance monthly")
    p.add_argument("month", nargs="?", default=None, help="YYYY-MM，默认取最新有数据月份")
    p.add_argument("--coach-prompt", action="store_true", help="输出月度 AI 教练包")
    p.add_argument("--json", action="store_true")
    p.add_argument("--out", default=None)
    p.add_argument("--db", default=None)
    args = p.parse_args(argv)

    target_db = args.db or DB_PATH
    with open_db(target_db, init=True) as conn:
        month = args.month or latest_transaction_month(conn)
        if not month:
            print("财务库暂无流水记录，请先运行 `python -m review_tool finance import <xlsx_path> --yes`。")
            return 1
        if args.coach_prompt:
            coach_md = build_monthly_coach_context(conn, month)
            if args.out:
                out_path = Path(args.out)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(coach_md, encoding="utf-8")
                print(f"[已写入] {out_path}")
            else:
                print(coach_md)
            return 0
        summary = compute_monthly_summary(conn, month)
        cross = compute_cross_insights(conn, month)

    if args.json:
        text = json.dumps({"summary": summary, "cross": cross}, ensure_ascii=False, indent=2)
    else:
        text = render_monthly_markdown(summary, cross)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"[已写入] {out_path}")
    else:
        print(text)
    return 0


def _cmd_snapshot(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="finance snapshot")
    p.add_argument("--list", action="store_true")
    p.add_argument("--month", default=None)
    p.add_argument("--account", default=None)
    p.add_argument("--kind", choices=["asset", "debt"], default=None)
    p.add_argument("--balance", type=float, default=None)
    p.add_argument("--currency", default="CNY")
    p.add_argument("--cny", type=float, default=None)
    p.add_argument("--note", default="")
    p.add_argument("--db", default=None)
    args = p.parse_args(argv)

    target_db = args.db or DB_PATH
    with open_db(target_db, init=True) as conn:
        if args.list:
            rows = list_balance_snapshots(conn, month=args.month)
            if not rows:
                print("暂无余额快照。")
                return 0
            print(f"月末余额快照（{rows[0]['month']}）：")
            for r in rows:
                print(
                    f"  [{r['kind']}] {r['account']}: {r['balance']:,.2f} {r['currency']} "
                    f"(CNY {r['cny_amount']:,.2f})"
                )
            total = sum(float(r["cny_amount"]) for r in rows)
            print(f"  净资产合计: ¥{total:,.2f}")
            return 0

        if not (args.month and args.account and args.kind and args.balance is not None):
            print("录入快照需提供: --month YYYY-MM --account <名> --kind asset|debt --balance <金额>")
            return 2
        saved = upsert_balance_snapshot(
            conn,
            month=args.month,
            account=args.account,
            kind=args.kind,
            balance=args.balance,
            currency=args.currency,
            cny_amount=args.cny,
            note=args.note,
        )
        conn.commit()
        print(
            f"[已保存] {saved['month']} {saved['account']} ({saved['kind']}): "
            f"{saved['balance']:,.2f} {saved['currency']} (CNY {saved['cny_amount']:,.2f})"
        )
        return 0


def _cmd_budget(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="finance budget")
    p.add_argument("--list", action="store_true")
    p.add_argument("--month", default="default")
    p.add_argument("--cat", default=None)
    p.add_argument("--amount", type=float, default=None)
    p.add_argument("--db", default=None)
    args = p.parse_args(argv)

    target_db = args.db or DB_PATH
    with open_db(target_db, init=True) as conn:
        if args.list:
            budgets = get_effective_budgets(conn, args.month)
            if not budgets:
                print("暂无预算设置。")
                return 0
            print(f"生效预算（{args.month}）：")
            for cat, amt in sorted(budgets.items()):
                print(f"  {cat}: ¥{amt:,.2f}")
            return 0

        if not (args.cat and args.amount is not None):
            print("设置预算需提供: --cat <一级分类|_TOTAL_> --amount <金额> [--month default|YYYY-MM]")
            return 2
        saved = upsert_budget(conn, month=args.month, cat1=args.cat, amount=args.amount)
        conn.commit()
        print(f"[已保存] 预算 {saved['month']} / {saved['cat1']}: ¥{saved['amount']:,.2f}")
        return 0


def render_annual_markdown(data: dict[str, Any]) -> str:
    """将年度财务总览与订阅断舍离渲染为 Markdown。"""
    y = data["year"]
    if not data.get("available"):
        return f"# {y} 年度财务账单\n\n（该年度暂无财务流水记录。）\n"
    sr = f"{data['saving_rate']:.1f}%" if data.get("saving_rate") is not None else "—"
    lines = [
        f"# {y} 年度财务账单与订阅断舍离",
        "",
        "## 1. 全年总览",
        "",
        f"- **总收入**：{_fmt_cny(data['income_total'])}",
        f"- **总支出**：{_fmt_cny(data['expense_total'])}",
        f"- **净结余**：{_fmt_cny(data['net_saving'])}（储蓄率 {sr}）",
        f"- **订阅/会员累计**：{_fmt_cny(data['subscriptions_total'])}（{len(data['subscriptions'])} 项）",
        f"- **小额高频（<¥20）**：{data['small_freq_count']} 笔 / {_fmt_cny(data['small_freq_total'])}",
        "",
        "## 2. 12 个月收支趋势",
        "",
        "| 月份 | 收入 | 支出 | 净结余 | 储蓄率 |",
        "|---|---:|---:|---:|---:|",
    ]
    for m in data["months"]:
        msr = f"{m['saving_rate']:.1f}%" if m.get("saving_rate") is not None else "—"
        lines.append(
            f"| {m['month']} | {_fmt_cny(m['income'])} | {_fmt_cny(m['expense'])} "
            f"| {_fmt_cny(m['net_saving'])} | {msr} |"
        )
    if data["subscriptions"]:
        lines.extend([
            "",
            "## 3. 订阅 / 会员排行（断舍离清单）",
            "",
            "| 订阅项 | 分类 | 扣款次数 | 年总花费 | 均价 | 最近扣款 |",
            "|---|---|---:|---:|---:|---|",
        ])
        for s in data["subscriptions"]:
            lines.append(
                f"| {s['name']} | {s['cat']} | {s['count']} | {_fmt_cny(s['total'])} "
                f"| {_fmt_cny(s['avg_amount'])} | {s['last_date']} |"
            )
    if data["top_categories"]:
        lines.extend([
            "",
            "## 4. Top 10 消费分类",
            "",
            "| 分类 | 金额 | 占比 |",
            "|---|---:|---:|",
        ])
        for c in data["top_categories"]:
            lines.append(f"| {c['category']} | {_fmt_cny(c['amount'])} | {c['pct']:.1f}% |")
    return "\n".join(lines) + "\n"


def _cmd_year(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="finance year")
    p.add_argument("year", nargs="?", type=int, default=None)
    p.add_argument("--json", action="store_true")
    p.add_argument("--out", default=None)
    p.add_argument("--db", default=None)
    args = p.parse_args(argv)

    target_db = args.db or DB_PATH
    with open_db(target_db, init=True) as conn:
        y = args.year
        if y is None:
            years = list_available_years(conn)
            y = years[0] if years else 2026
        data = compute_annual_summary(conn, y)

    text = json.dumps(data, ensure_ascii=False, indent=2) if args.json else render_annual_markdown(data)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"[已写入] {out_path}")
    else:
        print(text)
    return 0


def _cmd_networth(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="finance networth")
    p.add_argument("--months", type=int, default=12)
    p.add_argument("--target-months", type=int, default=6)
    p.add_argument("--json", action="store_true")
    p.add_argument("--db", default=None)
    args = p.parse_args(argv)

    target_db = args.db or DB_PATH
    with open_db(target_db, init=True) as conn:
        data = compute_networth_series(conn, months=args.months, target_months=args.target_months)

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    if not data.get("available"):
        print("暂无余额快照数据。")
        return 0
    print(f"净资产与应急金曲线（目标 {data['target_months']} 个月刚性支出）：")
    for it in data["items"]:
        em = f"{it['emergency_months']:.1f} 月" if it["emergency_months"] is not None else "—"
        gap = _fmt_cny(it["emergency_gap"]) if it["emergency_gap"] is not None else "—"
        delta = f"{it['mom_delta']:+,.2f}" if it["mom_delta"] is not None else "—"
        print(
            f"  {it['month']} | 净资产 {_fmt_cny(it['net_worth'])} (环比 {delta}) | "
            f"流动 {_fmt_cny(it['liquid_asset'])} | 应急 {em} | 缺口 {gap}"
        )
    return 0


def _cmd_diet(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="finance diet")
    p.add_argument("--months", type=int, default=3)
    p.add_argument("--json", action="store_true")
    p.add_argument("--db", default=None)
    args = p.parse_args(argv)

    pt = PROFILE.get("macro_targets", {}).get("protein_g")
    target_db = args.db or DB_PATH
    with open_db(target_db, init=True) as conn:
        data = compute_diet_cost_health(conn, months=args.months, protein_target=pt)

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    if not data.get("available"):
        print(data.get("note") or "暂无可匹配的饮食花费与健康数据。")
        return 0
    hs = data["high_spend_days"]
    ls = data["low_spend_days"]
    cpp = f"¥{data['cost_per_protein_g']:.3f}/g" if data["cost_per_protein_g"] is not None else "—"
    print(f"饮食花费 vs 饮食健康（近 {data['months']} 月，匹配 {data['matched_days']} 天）")
    print(
        f"  总餐饮 {_fmt_cny(data['total_food_spend'])} | "
        f"正餐 {_fmt_cny(data['meal_total'])} ({data['meal_pct']}%) | "
        f"饮品/零食 {_fmt_cny(data['drink_snack_total'])} ({data['drink_snack_pct']}%)"
    )
    print(f"  每克蛋白花费: {cpp}")
    print(
        f"  高花费日({hs['days']}天): 均消费 {_fmt_cny(hs['avg_spend'])} / "
        f"热量 {hs['avg_kcal'] or '—'} kcal / 蛋白 {hs['avg_protein_g'] or '—'}g / "
        f"达标率 {hs['protein_hit_rate_pct'] if hs['protein_hit_rate_pct'] is not None else '—'}%"
    )
    print(
        f"  低花费日({ls['days']}天): 均消费 {_fmt_cny(ls['avg_spend'])} / "
        f"热量 {ls['avg_kcal'] or '—'} kcal / 蛋白 {ls['avg_protein_g'] or '—'}g / "
        f"达标率 {ls['protein_hit_rate_pct'] if ls['protein_hit_rate_pct'] is not None else '—'}%"
    )
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print((__doc__ or "").strip())
        return 0
    sub, rest = argv[0], argv[1:]
    if sub == "import":
        return _cmd_import(rest)
    if sub == "monthly":
        return _cmd_monthly(rest)
    if sub == "snapshot":
        return _cmd_snapshot(rest)
    if sub == "budget":
        return _cmd_budget(rest)
    if sub == "year":
        return _cmd_year(rest)
    if sub == "networth":
        return _cmd_networth(rest)
    if sub == "diet":
        return _cmd_diet(rest)
    print(f"未知 finance 子命令: {sub}（支持: import / monthly / snapshot / budget / year / networth / diet）")
    return 2
