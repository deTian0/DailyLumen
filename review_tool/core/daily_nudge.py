"""Phase B2 · 每日 1 条动态洞察选择器（纯规则层，零 I/O）。

优先级队列（命中第一条即止，严禁信息过载、不改四维评分）：
1. 财务预算使用率 ≥ 85% 或存在漂移预警分类
2. 今天是历史上低状态 / 违约率最高的星期几（且有明显共现因素）
3. 昨日精力为「低」或系统分 < 6.0 时，给出 A1 状态开关 Top 1 阈值
"""
from __future__ import annotations

from datetime import date
from typing import Any


def select_daily_nudge(
    *,
    today_iso: str,
    finance_summary: dict[str, Any] | None = None,
    patterns: dict[str, Any] | None = None,
    levers: dict[str, Any] | None = None,
    yesterday_energy: str | None = None,
    yesterday_system_score: float | None = None,
) -> dict[str, Any] | None:
    """从现有洞察产物中挑选最多 1 条今日最值得注意的行动提示。"""
    # 1. 预算 / 漂移预警
    if finance_summary:
        used_pct = finance_summary.get("budget_total_used_pct")
        if used_pct is not None and float(used_pct) >= 85.0:
            return {
                "kind": "finance_budget",
                "title": f"本月总预算已用 {float(used_pct):.0f}%",
                "detail": "控制非刚性消费，优先保障正餐与必要支出。",
                "action_href": "#/finance?tab=overview",
                "source": "finance.monthly",
            }
        drifts = finance_summary.get("drift_alerts") or []
        if drifts:
            top = drifts[0]
            return {
                "kind": "finance_drift",
                "title": f"消费漂移预警：「{top['cat1']}」达近 6 月中位数 {top['ratio']}×",
                "detail": f"本月已支出 ¥{float(top['amount']):,.0f}（中位数 ¥{float(top['median_6m']):,.0f}）。",
                "action_href": "#/finance?tab=overview",
                "source": "finance.monthly",
            }

    # 2. 高频违约 / 低状态星期预警
    if patterns and patterns.get("weekday_dist"):
        try:
            wd = date.fromisoformat(today_iso).weekday()
        except ValueError:
            wd = -1
        dist = [
            w for w in patterns["weekday_dist"]
            if (w.get("low_state_days", 0) + w.get("missed_promises", 0)) > 0
        ]
        if dist and wd >= 0:
            dist.sort(
                key=lambda x: (
                    -(x.get("low_state_days", 0) + x.get("missed_promises", 0)),
                    -x.get("low_state_rate_pct", 0),
                )
            )
            top_wd = dist[0]
            if int(top_wd.get("weekday", -1)) == wd:
                co = patterns.get("cooccurrence") or []
                co_hint = (
                    f"留意高频伴随因素：「{co[0]['label']}」（{co[0]['rate_pct']:.0f}%）"
                    if co and co[0].get("count", 0) > 0
                    else "今晚早点收工，保持节奏。"
                )
                return {
                    "kind": "weekday_risk",
                    "title": f"今天是历史上最容易掉线的{top_wd['label']}",
                    "detail": co_hint,
                    "action_href": "#/life?tab=promises",
                    "source": "themes.patterns",
                }

    # 3. 昨日低状态恢复杠杆
    is_yday_low = (
        str(yesterday_energy or "").strip() == "低"
        or (yesterday_system_score is not None and float(yesterday_system_score) < 6.0)
    )
    if is_yday_low and levers and (levers.get("top_levers") or []):
        lv = levers["top_levers"][0]
        return {
            "kind": "recovery_lever",
            "title": f"昨日状态偏低 · 今日优先守住「{lv['label']}」",
            "detail": f"建议阈值：{lv['suggestion']}（高状态中位 {lv['high_median_display']}）。",
            "action_href": "#/analytics",
            "source": "levers",
        }

    return None
