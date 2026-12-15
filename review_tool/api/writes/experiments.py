"""H1/H3：采纳实验 / 最小目标集（WriteFlow 两段式）。

- ``experiment_adopt``：把一条提案写入 ``experiments`` 为 proposed，可选立即 confirm→active
- ``minimal_plan_adopt``：仅返回确认记录（本地偏好/日志型），不改评分
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from ..queries import QueryError, _check_date
from .base import TokenStore, plan_out, register, today


def plan_experiment_adopt(
    tokens: TokenStore,
    proposal: dict[str, Any] | None,
    *,
    activate: bool = False,
    day: str | None = None,
) -> dict[str, Any]:
    day = _check_date(day or today())
    prop = dict(proposal or {})
    title = str(prop.get("title") or "").strip()
    metric = str(prop.get("metric") or "").strip()
    if not title or not metric:
        raise QueryError(400, "bad_proposal", "实验提案需要 title 与 metric")
    start = str(prop.get("start_date") or day)
    end = str(prop.get("end_date") or (date.fromisoformat(start) + timedelta(days=20)).isoformat())
    payload = {
        "date": day,
        "title": title,
        "metric": metric,
        "target": prop.get("target"),
        "direction": str(prop.get("direction") or "up"),
        "start_date": start,
        "end_date": end,
        "activate": bool(activate),
        "rationale": prop.get("rationale"),
    }
    return plan_out(
        tokens,
        "experiment_adopt",
        payload,
        preview={
            "title": title,
            "metric": metric,
            "direction": payload["direction"],
            "start_date": start,
            "end_date": end,
            "will_activate": bool(activate),
            "note": "确认后写入 experiments；默认 proposed，勾选激活才变 active",
        },
        cli=f'python -m review_tool  # experiment_adopt {metric}',
    )


def plan_minimal_plan_adopt(
    tokens: TokenStore,
    goals: list[dict[str, Any]] | None,
    *,
    day: str | None = None,
    reasons: list[str] | None = None,
) -> dict[str, Any]:
    day = _check_date(day or today())
    gs = list(goals or [])
    if not gs:
        raise QueryError(400, "empty_goals", "没有可采纳的最小目标")
    payload = {"date": day, "day": day, "goals": gs, "reasons": list(reasons or [])}
    return plan_out(
        tokens,
        "minimal_plan_adopt",
        payload,
        preview={
            "day": day,
            "goals": gs,
            "reasons": payload["reasons"],
            "note": "确认后仅记录采纳（不改评分 / 不写 promises）",
        },
        cli=f'python -m review_tool  # minimal_plan_adopt {day}',
    )


@register("experiment_adopt", needs=("db_path",))
def _apply_experiment_adopt(payload: dict[str, Any], *, db_path=None, **_kw) -> dict[str, Any]:
    from ...storage.db import get_conn
    from ...storage.experiments_repo import confirm_activate, insert_proposed

    conn = get_conn(db_path)
    try:
        eid = insert_proposed(conn, payload)
        activated = False
        if payload.get("activate"):
            confirm_activate(conn, eid)
            activated = True
        conn.commit()
        return {
            "id": eid,
            "status": "active" if activated else "proposed",
            "activated": activated,
        }
    finally:
        conn.close()


@register("minimal_plan_adopt", needs=())
def _apply_minimal_plan_adopt(payload: dict[str, Any], **_kw) -> dict[str, Any]:
    # 轻量：回传已确认的目标集（前端可本地记忆）；不写 DB，避免扩 schema
    return {
        "day": payload.get("day"),
        "adopted": True,
        "goals": payload.get("goals") or [],
        "reasons": payload.get("reasons") or [],
    }
