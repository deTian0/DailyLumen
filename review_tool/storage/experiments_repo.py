"""experiments 表读写（SQL 仅在此）。DB 权威；确认后才 active。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

from ..core.experiments import EXPERIMENT_MAX_ACTIVE

_STATUSES = frozenset({"proposed", "active", "done", "cancelled"})
_DIRECTIONS = frozenset({"up", "down", "reach"})


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def insert_proposed(
    conn: sqlite3.Connection,
    row: dict[str, Any],
) -> int:
    """写入一条 ``proposed`` 实验；返回 id。不自动激活。"""
    title = str(row.get("title") or "").strip()
    metric = str(row.get("metric") or "").strip()
    direction = str(row.get("direction") or "up").lower()
    start_date = str(row.get("start_date") or "").strip()
    end_date = str(row.get("end_date") or "").strip()
    if not title or not metric or not start_date or not end_date:
        raise ValueError("experiments 需要 title/metric/start_date/end_date")
    if direction not in _DIRECTIONS:
        raise ValueError(f"非法 direction: {direction}")
    cur = conn.execute(
        "INSERT INTO experiments("
        "title, metric, target, direction, start_date, end_date, "
        "status, result_json, created_at, confirmed_at) "
        "VALUES (?, ?, ?, ?, ?, ?, 'proposed', NULL, ?, NULL)",
        (
            title,
            metric,
            row.get("target"),
            direction,
            start_date,
            end_date,
            _now(),
        ),
    )
    lastrowid = cur.lastrowid
    if lastrowid is None:
        raise RuntimeError("insert experiments: missing lastrowid")
    return int(lastrowid)


def count_active(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM experiments WHERE status='active'"
    ).fetchone()
    return int(row[0] if row else 0)


def confirm_activate(
    conn: sqlite3.Connection,
    experiment_id: int,
    *,
    max_active: int = EXPERIMENT_MAX_ACTIVE,
) -> dict[str, Any]:
    """将 ``proposed`` 升为 ``active``；超过上限则拒绝。"""
    row = conn.execute(
        "SELECT id, status FROM experiments WHERE id=?",
        (experiment_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"实验不存在: {experiment_id}")
    if str(row[1]) != "proposed":
        raise ValueError(f"仅 proposed 可确认激活，当前 status={row[1]}")
    if count_active(conn) >= max_active:
        raise ValueError(f"同时进行的实验已达上限 {max_active}")
    ts = _now()
    conn.execute(
        "UPDATE experiments SET status='active', confirmed_at=? WHERE id=?",
        (ts, experiment_id),
    )
    return {"id": experiment_id, "status": "active", "confirmed_at": ts}


def list_experiments(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        if status not in _STATUSES:
            raise ValueError(f"非法 status: {status}")
        rows = conn.execute(
            "SELECT id, title, metric, target, direction, start_date, end_date, "
            "status, result_json, created_at, confirmed_at "
            "FROM experiments WHERE status=? ORDER BY id",
            (status,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, title, metric, target, direction, start_date, end_date, "
            "status, result_json, created_at, confirmed_at "
            "FROM experiments ORDER BY id"
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def list_active(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return list_experiments(conn, status="active")


def finalize_result(
    conn: sqlite3.Connection,
    experiment_id: int,
    result: dict[str, Any],
    *,
    status: str = "done",
) -> dict[str, Any]:
    """写入评估结果并收口状态（done/cancelled）。"""
    if status not in {"done", "cancelled"}:
        raise ValueError("finalize status 只能是 done/cancelled")
    row = conn.execute(
        "SELECT id, status FROM experiments WHERE id=?",
        (experiment_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"实验不存在: {experiment_id}")
    payload = json.dumps(result, ensure_ascii=False)
    conn.execute(
        "UPDATE experiments SET status=?, result_json=? WHERE id=?",
        (status, payload, experiment_id),
    )
    return {"id": experiment_id, "status": status, "result": result}


def _row_to_dict(r: sqlite3.Row | tuple) -> dict[str, Any]:
    keys = (
        "id", "title", "metric", "target", "direction",
        "start_date", "end_date", "status", "result_json",
        "created_at", "confirmed_at",
    )
    if isinstance(r, sqlite3.Row):
        d = {k: r[k] for k in keys}
    else:
        d = dict(zip(keys, r, strict=True))
    raw = d.get("result_json")
    if isinstance(raw, str) and raw:
        try:
            d["result"] = json.loads(raw)
        except json.JSONDecodeError:
            d["result"] = None
    else:
        d["result"] = None
    return d
