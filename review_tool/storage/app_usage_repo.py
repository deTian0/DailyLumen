"""app_usage 读写与聚合（SQL 仅在此）。"""
from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Any


def replace_app_usage(
    conn: sqlite3.Connection,
    date: str,
    rows: Sequence[dict[str, Any]],
    source_kind: str,
) -> dict[str, int]:
    """按 (date, source_kind) 整体替换应用时长行。

    - ``is_partial=1`` 的写入**不会**删除已有完整（is_partial=0）数据；
      若库中已有完整数据且本次为 partial，则跳过写入并返回 skipped。
    - 同为 partial 或完整数据互相覆盖。
    """
    if source_kind not in {"screenshot", "export_file", "manual"}:
        raise ValueError(f"非法 source_kind: {source_kind}")
    incoming_partial = any(bool(r.get("is_partial")) for r in rows) if rows else False
    existing = conn.execute(
        "SELECT is_partial FROM app_usage WHERE date=? AND source_kind=? LIMIT 1",
        (date, source_kind),
    ).fetchone()
    if existing is not None and int(existing[0]) == 0 and incoming_partial:
        return {"deleted": 0, "inserted": 0, "skipped": len(rows)}

    cur = conn.execute(
        "DELETE FROM app_usage WHERE date=? AND source_kind=?",
        (date, source_kind),
    )
    deleted = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    accepted: list[tuple] = []
    for r in rows:
        name = str(r.get("app_name") or "").strip()
        if not name:
            continue
        minutes = float(r["minutes"])
        accepted.append(
            (
                date,
                name,
                minutes,
                r.get("category"),
                source_kind,
                1 if r.get("is_partial") else 0,
            )
        )
    if accepted:
        conn.executemany(
            "INSERT INTO app_usage("
            "date, app_name, minutes, category, source_kind, is_partial) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            accepted,
        )
    return {"deleted": deleted, "inserted": len(accepted), "skipped": 0}


def range_summary(
    conn: sqlite3.Connection,
    start: str,
    end: str,
    *,
    by: str = "category",
) -> list[dict[str, Any]]:
    """按类别或应用名聚合 ``[start, end]`` 的分钟数。"""
    if by not in {"category", "app_name"}:
        raise ValueError("by 只能是 category 或 app_name")
    col = "COALESCE(category, '其它')" if by == "category" else "app_name"
    sql = (
        f"SELECT {col} AS key, SUM(minutes) AS minutes, COUNT(*) AS rows "
        f"FROM app_usage WHERE date >= ? AND date <= ? "
        f"GROUP BY {col} ORDER BY minutes DESC"
    )
    return [
        {"key": r[0], "minutes": float(r[1] or 0), "rows": int(r[2])}
        for r in conn.execute(sql, (start, end)).fetchall()
    ]


def load_app_usage(
    conn: sqlite3.Connection,
    *,
    date: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[str] = []
    if date is not None:
        clauses.append("date = ?")
        params.append(date)
    else:
        if start is not None:
            clauses.append("date >= ?")
            params.append(start)
        if end is not None:
            clauses.append("date <= ?")
            params.append(end)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM app_usage {where} ORDER BY date, minutes DESC, app_name",
        params,
    ).fetchall()
    return [dict(r) for r in rows]
