"""周报草稿追加「下周实验 / 上周实验评估」（P7.3 / H1–H2）。

只写草稿段；标注待确认；不覆盖正式周总结、不自动激活实验。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..core.experiments import evaluate, recommend
from ..storage import experiments_repo as er


def _window_series(conn, metric: str, start: str, end: str) -> list[float]:
    """从 daily_reviews 取数值列；非表列（如 promise:*）返回空。"""
    if not metric or ":" in metric:
        return []
    # 仅允许简单标识符，防 SQL 注入
    if not metric.replace("_", "").isalnum():
        return []
    try:
        rows = conn.execute(
            f"SELECT {metric} FROM daily_reviews "
            f"WHERE date>=? AND date<=? AND {metric} IS NOT NULL ORDER BY date",
            (start, end),
        ).fetchall()
    except Exception:
        return []
    return [float(r[0]) for r in rows]


def build_experiment_signals(conn, *, start: str, end: str) -> dict[str, Any]:
    """为 recommend 拼装轻量信号（缺模块时跳过）。"""
    signals: dict[str, Any] = {}
    try:
        from .anomalies import collect_anomalies

        anom = collect_anomalies(conn, as_of=end) or {}
        signals["anomalies"] = list(anom.get("anomalies") or []) if isinstance(anom, dict) else []
    except Exception:
        signals["anomalies"] = []
    try:
        from .promise_alerts import detect_promise_miss_streaks

        signals["promise_miss_streaks"] = detect_promise_miss_streaks(conn) or []
    except Exception:
        signals["promise_miss_streaks"] = []
    try:
        from .data_completeness import assess_data_completeness

        signals["data_completeness"] = assess_data_completeness(
            conn, today=end, days=14,
        )
    except Exception:
        signals["data_completeness"] = {}
    return signals


def collect_week_experiments(
    conn,
    *,
    week_start: str,
    week_end: str,
) -> dict[str, Any]:
    """下周提案（未入库）+ 本周/上周 active·done 评估。"""
    history = list_experiments_safe(conn)
    signals = build_experiment_signals(conn, start=week_start, end=week_end)
    proposals = recommend(signals, history)

    # 评估：对 active/done 且窗口与本周有交集的实验
    evaluations: list[dict[str, Any]] = []
    for exp in history:
        if exp.get("status") not in {"active", "done"}:
            continue
        metric = str(exp.get("metric") or "")
        # before = start 前 21 天；after = 实验 start..min(end, week_end)
        try:
            start_d = datetime.strptime(str(exp["start_date"]), "%Y-%m-%d")
        except (KeyError, ValueError):
            continue
        before_end = (start_d - timedelta(days=1)).strftime("%Y-%m-%d")
        before_start = (start_d - timedelta(days=21)).strftime("%Y-%m-%d")
        after_end = str(exp.get("end_date") or week_end)
        if after_end > week_end:
            after_end = week_end
        before = _window_series(conn, metric, before_start, before_end)
        after = _window_series(conn, metric, str(exp["start_date"]), after_end)
        ev = evaluate(
            before,
            after,
            direction=str(exp.get("direction") or "up"),
            target=exp.get("target"),
        )
        evaluations.append({
            "id": exp.get("id"),
            "title": exp.get("title"),
            "metric": metric,
            "status": exp.get("status"),
            "evaluation": ev,
        })

    return {
        "proposals": proposals,
        "evaluations": evaluations,
        "pending_note": "待确认：以下实验不会自动生效，请在看板确认后写入。",
    }


def list_experiments_safe(conn) -> list[dict[str, Any]]:
    try:
        return er.list_experiments(conn)
    except Exception:
        return []


def render_week_experiments_md(data: dict[str, Any]) -> list[str]:
    """可追加到周报草稿的 markdown 行。"""
    L = [
        "",
        "## 十、行为实验（待确认）",
        "",
        f"> {data.get('pending_note', '待确认')}",
        "",
        "### 下周实验建议",
        "",
    ]
    props = data.get("proposals") or []
    if not props:
        L.append("_本周暂无新实验建议（信号不足或已达上限）。_")
    else:
        for i, p in enumerate(props, 1):
            tgt = p.get("target")
            tgt_s = f"，目标 {tgt}" if tgt is not None else ""
            L.append(
                f"{i}. **{p.get('title')}**"
                f"（指标 `{p.get('metric')}` / {p.get('direction')}{tgt_s}）"
            )
            if p.get("rationale"):
                L.append(f"   - 理由：{p['rationale']}")
    L += ["", "### 上周/进行中实验评估", ""]
    evs = data.get("evaluations") or []
    if not evs:
        L.append("_暂无进行中或已完成的实验可评估。_")
    else:
        for e in evs:
            ev = e.get("evaluation") or {}
            L.append(
                f"- **{e.get('title')}**（{e.get('status')}）："
                f"{ev.get('outcome', '—')}"
                f" · Δ={ev.get('delta')} · n={ev.get('before_n')}/{ev.get('after_n')}"
            )
    return L
