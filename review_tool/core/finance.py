"""个人财务分析纯计算模块（领域层：零 I/O，不依赖 sqlite3 或 storage）。

包含：
- 支出性质映射：刚性 / 自我投资 / 弹性
- ``summarize_transactions(...)``：月度收支、储蓄率、预算执行、漂移预警、净资产与应急金
- ``summarize_cross_insights(...)``：与每日复盘 / 学习 / 训练的交叉统计（优雅降级）
"""
from __future__ import annotations

import calendar
import statistics
from collections import defaultdict
from typing import Any

NATURE_RIGID = "刚性"
NATURE_INVEST = "自我投资"
NATURE_FLEX = "弹性"

CREDIT_KEYWORDS = ("花呗", "信用卡", "民生", "邮政")
ILLIQUID_KEYWORDS = ("股票", "基金", "同花顺", "binance", "理财")


def classify_expense_nature(cat1: str, cat2: str) -> str:
    """将支出分类映射为 刚性 / 自我投资 / 弹性。"""
    c1 = cat1.strip()
    c2 = cat2.strip()
    if c1 == "学习进修" or (c1 == "休闲娱乐" and c2 == "运动健身"):
        return NATURE_INVEST
    if c1 == "食品酒水":
        return NATURE_RIGID if c2 == "早午晚餐" else NATURE_FLEX
    if c1 in ("行车交通", "居家物业", "交流通讯"):
        return NATURE_RIGID
    if c1 == "医疗保健":
        return NATURE_RIGID if c2 in ("药品费", "治疗费") else NATURE_FLEX
    if c1 == "金融保险":
        return NATURE_RIGID if c2 == "商业保险" else NATURE_FLEX
    return NATURE_FLEX


def prev_month(month: str) -> str:
    """返回上一个月份（YYYY-MM）。"""
    year = int(month[:4])
    mon = int(month[5:7])
    if mon == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{mon - 1:02d}"


def days_in_month(month: str) -> int:
    """返回指定月份的天数。"""
    return calendar.monthrange(int(month[:4]), int(month[5:7]))[1]


def compute_net_worth_dict(
    snaps: list[dict[str, Any]],
    snapshot_month: str,
    recent_spends: list[float],
    *,
    rigid_spends: list[float] | None = None,
) -> dict[str, Any] | None:
    """根据余额快照与近 6 月支出计算净资产与双口径应急金覆盖月数。

    - ``emergency_months_total``：保守口径（流动资产 ÷ 近 6 月总支出均值）
    - ``emergency_months_rigid``：极限生存口径（流动资产 ÷ 近 6 月刚性支出均值）
    - ``emergency_months``：与保守口径一致，保留旧字段兼容
    """
    if not snaps:
        return None

    total_asset = 0.0
    total_debt = 0.0
    liquid_asset = 0.0
    for s in snaps:
        cny = float(s["cny_amount"])
        if s["kind"] == "asset":
            total_asset += cny
            acct_low = str(s["account"]).lower()
            if not any(kw in acct_low for kw in ILLIQUID_KEYWORDS):
                liquid_asset += cny
        else:
            total_debt += cny

    net_worth = total_asset + total_debt
    pos_spends = [v for v in recent_spends if v > 0]
    avg_6m_spend = round(sum(pos_spends) / len(pos_spends), 2) if pos_spends else None
    em_total = (
        round(liquid_asset / avg_6m_spend, 2)
        if avg_6m_spend and avg_6m_spend > 0
        else None
    )

    pos_rigid = [v for v in (rigid_spends or []) if v > 0]
    avg_6m_rigid = round(sum(pos_rigid) / len(pos_rigid), 2) if pos_rigid else None
    em_rigid = (
        round(liquid_asset / avg_6m_rigid, 2)
        if avg_6m_rigid and avg_6m_rigid > 0
        else None
    )

    return {
        "snapshot_month": snapshot_month,
        "total_asset": round(total_asset, 2),
        "total_debt": round(abs(total_debt), 2),
        "net_worth": round(net_worth, 2),
        "liquid_asset": round(liquid_asset, 2),
        "avg_6m_spend": avg_6m_spend,
        "avg_6m_rigid_spend": avg_6m_rigid,
        "emergency_months": em_total,
        "emergency_months_total": em_total,
        "emergency_months_rigid": em_rigid,
    }


def summarize_transactions(
    month: str,
    txns: list[dict[str, Any]],
    budgets: dict[str, float],
    *,
    prev_spend: float = 0.0,
    prev_income: float = 0.0,
    hist_medians: dict[str, float] | None = None,
    net_worth: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """纯函数：聚合指定月份的完整财务摘要字典。"""
    m = month.strip()
    days = days_in_month(m)
    medians = hist_medians or {}

    income_total = 0.0
    expense_total = 0.0
    nature_totals: dict[str, float] = {
        NATURE_RIGID: 0.0,
        NATURE_FLEX: 0.0,
        NATURE_INVEST: 0.0,
    }
    cat1_totals: dict[str, float] = defaultdict(float)
    cat2_totals: dict[tuple[str, str], float] = defaultdict(float)
    food_total = 0.0
    small_freq_count = 0
    small_freq_total = 0.0
    credit_count = 0
    credit_total = 0.0
    spend_count = 0
    active_dates: set[str] = set()
    expense_items: list[dict[str, Any]] = []

    for t in txns:
        amt = float(t["amount"])
        if t["counts_in_income"]:
            income_total += amt
            active_dates.add(str(t["date"]))
        if t["counts_in_spend"]:
            expense_total += amt
            active_dates.add(str(t["date"]))
            c1 = str(t["cat1"] or "未分类")
            c2 = str(t["cat2"] or "")
            cat1_totals[c1] += amt
            if c2:
                cat2_totals[(c1, c2)] += amt
            nature_totals[classify_expense_nature(c1, c2)] += amt
            if c2 == "早午晚餐":
                food_total += amt

        if t["txn_type"] == "expense":
            spend_count += 1
            if 0 < amt < 20:
                small_freq_count += 1
                small_freq_total += amt
            acct = str(t["account"])
            if any(kw in acct for kw in CREDIT_KEYWORDS):
                credit_count += 1
                credit_total += amt
            expense_items.append({
                "date": t["date"],
                "cat1": t["cat1"],
                "cat2": t["cat2"],
                "account": acct,
                "amount": round(amt, 2),
                "note": t["note"],
            })

    income_total = round(income_total, 2)
    expense_total = round(expense_total, 2)
    net_saving = round(income_total - expense_total, 2)
    saving_rate = round(net_saving / income_total * 100, 1) if income_total > 0 else None

    by_nature: dict[str, dict[str, float]] = {}
    for k, v in nature_totals.items():
        val = round(v, 2)
        pct = round(val / expense_total * 100, 1) if expense_total > 0 else 0.0
        by_nature[k] = {"amount": val, "pct": pct}

    by_cat1: list[dict[str, Any]] = []
    for c1, amt in sorted(cat1_totals.items(), key=lambda x: x[1], reverse=True):
        val = round(amt, 2)
        b = budgets.get(c1)
        used_pct = round(val / b * 100, 1) if b and b > 0 else None
        by_cat1.append({
            "cat1": c1,
            "amount": val,
            "pct": round(val / expense_total * 100, 1) if expense_total > 0 else 0.0,
            "budget": b,
            "budget_used_pct": used_pct,
        })

    by_cat2_top = [
        {"cat1": c1, "cat2": c2, "amount": round(amt, 2)}
        for (c1, c2), amt in sorted(cat2_totals.items(), key=lambda x: x[1], reverse=True)[:10]
    ]
    top_expenses = sorted(expense_items, key=lambda x: x["amount"], reverse=True)[:10]

    pm = prev_month(m)
    mom_diff = {
        "prev_month": pm,
        "income_diff": round(income_total - prev_income, 2) if prev_income > 0 else None,
        "expense_diff": round(expense_total - prev_spend, 2) if prev_spend > 0 else None,
    }

    drift_alerts: list[dict[str, Any]] = []
    for item in by_cat1:
        c1 = str(item["cat1"])
        amt = float(item["amount"])
        med = medians.get(c1)
        if med is not None and med > 0 and amt > med * 1.3 and amt > 200:
            drift_alerts.append({
                "cat1": c1,
                "amount": amt,
                "median_6m": med,
                "ratio": round(amt / med, 2),
                "diff": round(amt - med, 2),
            })

    total_budget = budgets.get("_TOTAL_")
    budget_total_used_pct = (
        round(expense_total / total_budget * 100, 1)
        if total_budget and total_budget > 0
        else None
    )

    return {
        "month": m,
        "days_in_month": days,
        "income_total": income_total,
        "expense_total": expense_total,
        "net_saving": net_saving,
        "saving_rate": saving_rate,
        "total_budget": total_budget,
        "budget_total_used_pct": budget_total_used_pct,
        "by_nature": by_nature,
        "by_cat1": by_cat1,
        "by_cat2_top": by_cat2_top,
        "top_expenses": top_expenses,
        "daily_food_avg": round(food_total / days, 2) if days > 0 else 0.0,
        "small_freq_count": small_freq_count,
        "small_freq_total": round(small_freq_total, 2),
        "credit_ratio": {
            "count": credit_count,
            "total": round(credit_total, 2),
            "count_pct": round(credit_count / spend_count * 100, 1) if spend_count > 0 else 0.0,
            "amount_pct": round(credit_total / expense_total * 100, 1) if expense_total > 0 else 0.0,
        },
        "active_days": len(active_dates),
        "completeness_pct": round(len(active_dates) / days * 100, 1) if days > 0 else 0.0,
        "mom_diff": mom_diff,
        "drift_alerts": drift_alerts,
        "net_worth": net_worth,
    }


def summarize_cross_insights(
    month: str,
    txns: list[dict[str, Any]],
    daily_reviews: list[tuple[str, float | None, float | None]],
    learn_minutes: float | None,
    training_count: int | None,
) -> dict[str, Any]:
    """纯函数：计算财务流水与每日复盘/学习/训练的交叉统计。"""
    m = month.strip()
    flex_by_date: dict[str, float] = defaultdict(float)
    late_count = 0
    late_total = 0.0
    late_dates: set[str] = set()
    learn_spend = 0.0
    fitness_spend = 0.0

    for t in txns:
        amt = float(t["amount"])
        if t["counts_in_spend"]:
            c1 = str(t["cat1"] or "")
            c2 = str(t["cat2"] or "")
            if classify_expense_nature(c1, c2) == NATURE_FLEX:
                flex_by_date[str(t["date"])] += amt
            if c1 == "学习进修":
                learn_spend += amt
            if c1 == "休闲娱乐" and c2 == "运动健身":
                fitness_spend += amt
        if t["txn_type"] == "expense":
            hr = t["hour"]
            if hr is not None and (int(hr) >= 23 or int(hr) < 5):
                late_count += 1
                late_total += amt
                late_dates.add(str(t["date"]))

    scored: list[tuple[str, float]] = []
    sleep_by_date: dict[str, float] = {}
    for d_str, sys_score, sleep_h in daily_reviews:
        if sys_score is not None:
            scored.append((d_str, float(sys_score)))
        if sleep_h is not None:
            sleep_by_date[d_str] = float(sleep_h)

    mood_spend: dict[str, Any] = {"available": False}
    if scored:
        med_score = float(statistics.median(s for _, s in scored))
        low_vals = [flex_by_date.get(d, 0.0) for d, s in scored if s < med_score]
        high_vals = [flex_by_date.get(d, 0.0) for d, s in scored if s >= med_score]
        mood_spend = {
            "available": True,
            "median_score": round(med_score, 2),
            "low_days": len(low_vals),
            "low_day_flex_avg": round(sum(low_vals) / len(low_vals), 2) if low_vals else None,
            "high_days": len(high_vals),
            "high_day_flex_avg": round(sum(high_vals) / len(high_vals), 2) if high_vals else None,
        }

    late_sleeps = [sleep_by_date[d] for d in late_dates if d in sleep_by_date]
    late_night: dict[str, Any] = {
        "count": late_count,
        "total": round(late_total, 2),
        "days": len(late_dates),
        "avg_sleep_h": round(sum(late_sleeps) / len(late_sleeps), 2) if late_sleeps else None,
    }

    roi = {
        "learn_spend": round(learn_spend, 2),
        "learn_minutes": learn_minutes,
        "learn_cost_per_hour": (
            round(learn_spend / (learn_minutes / 60.0), 2)
            if learn_minutes and learn_minutes > 0
            else None
        ),
        "fitness_spend": round(fitness_spend, 2),
        "training_count": training_count,
        "cost_per_session": (
            round(fitness_spend / training_count, 2)
            if training_count and training_count > 0
            else None
        ),
    }

    available = bool(mood_spend["available"] or learn_minutes is not None or training_count is not None)
    return {
        "month": m,
        "available": available,
        "mood_spend": mood_spend,
        "late_night": late_night,
        "roi": roi,
    }
