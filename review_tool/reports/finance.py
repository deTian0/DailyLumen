"""财务月报渲染与 ``finance`` CLI 子命令入口。

用法：
    python -m review_tool finance import <xlsx_path> [--yes] [--force]
    python -m review_tool finance monthly [YYYY-MM] [--json] [--out <md_path>]
    python -m review_tool finance snapshot --month YYYY-MM --account <name> --kind asset|debt --balance <num> [--currency CNY] [--cny <num>]
    python -m review_tool finance snapshot --list [--month YYYY-MM]
    python -m review_tool finance budget --cat <cat1|_TOTAL_> --amount <num> [--month default|YYYY-MM]
    python -m review_tool finance budget --list [--month YYYY-MM]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ..config import DB_PATH
from ..integrations.importers.suishouji_xlsx import compute_file_hash, parse_suishouji_xlsx
from ..storage.db import open_db
from ..storage.finance_repo import (
    apply_suishouji_rows,
    compute_cross_insights,
    compute_monthly_summary,
    get_effective_budgets,
    latest_transaction_month,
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


def _cmd_monthly(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="finance monthly")
    p.add_argument("month", nargs="?", default=None, help="YYYY-MM，默认取最新有数据月份")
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
    print(f"未知 finance 子命令: {sub}（支持: import / monthly / snapshot / budget）")
    return 2
