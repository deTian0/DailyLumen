"""data_sources / import_log 读写（SQL 仅在此）。"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from ..core.records import Record, SourceKind


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def upsert_sources(
    conn: sqlite3.Connection,
    records: Sequence[Record],
    *,
    raw_hash: str | None = None,
    meta: dict[str, Any] | None = None,
    imported_at: str | None = None,
) -> int:
    """按 (date, field, source_kind) 覆盖写入来源行；返回写入条数。

    同日同字段同来源先删后插，避免重复行；不同来源并存，由上层按优先级合并。
    """
    if not records:
        return 0
    ts = imported_at or _now()
    meta_json = json.dumps(meta, ensure_ascii=False) if meta else None
    n = 0
    for rec in records:
        if rec.field == "date":
            continue
        conn.execute(
            "DELETE FROM data_sources WHERE date=? AND field=? AND source_kind=?",
            (rec.date, rec.field, rec.source_kind.value),
        )
        conn.execute(
            "INSERT INTO data_sources("
            "date, field, source_kind, source_name, confidence, "
            "is_estimated, is_partial, raw_hash, imported_at, meta_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rec.date,
                rec.field,
                rec.source_kind.value,
                rec.source_name,
                rec.confidence,
                1 if rec.is_estimated else 0,
                1 if rec.is_partial else 0,
                raw_hash,
                ts,
                meta_json,
            ),
        )
        n += 1
    return n


def get_sources(
    conn: sqlite3.Connection,
    date: str,
    *,
    field: str | None = None,
) -> list[dict[str, Any]]:
    """返回某日来源行（dict）；可按 field 过滤。"""
    if field:
        rows = conn.execute(
            "SELECT * FROM data_sources WHERE date=? AND field=? "
            "ORDER BY field, source_kind, id",
            (date, field),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM data_sources WHERE date=? ORDER BY field, source_kind, id",
            (date,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_sources_range(
    conn: sqlite3.Connection,
    start: str,
    end: str,
    *,
    fields: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """返回 [start, end] 闭区间内来源行；可按 fields 过滤。"""
    if fields:
        placeholders = ",".join("?" * len(fields))
        rows = conn.execute(
            f"SELECT * FROM data_sources WHERE date>=? AND date<=? "
            f"AND field IN ({placeholders}) "
            "ORDER BY date, field, source_kind, id",
            (start, end, *fields),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM data_sources WHERE date>=? AND date<=? "
            "ORDER BY date, field, source_kind, id",
            (start, end),
        ).fetchall()
    return [dict(r) for r in rows]


def is_file_imported(conn: sqlite3.Connection, file_hash: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM import_log WHERE file_hash=? AND status='ok' LIMIT 1",
        (file_hash,),
    ).fetchone()
    return row is not None


def log_import(
    conn: sqlite3.Connection,
    *,
    file_hash: str,
    file_name: str,
    importer: str,
    status: str,
    record_count: int | None = None,
    error: str | None = None,
    imported_at: str | None = None,
) -> None:
    """写入 / 覆盖 import_log（file_hash UNIQUE）。"""
    if status not in {"ok", "failed", "skipped"}:
        raise ValueError(f"import_log.status 非法: {status}")
    ts = imported_at or _now()
    conn.execute(
        "INSERT INTO import_log("
        "file_hash, file_name, importer, status, record_count, imported_at, error) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(file_hash) DO UPDATE SET "
        "file_name=excluded.file_name, importer=excluded.importer, "
        "status=excluded.status, record_count=excluded.record_count, "
        "imported_at=excluded.imported_at, error=excluded.error",
        (file_hash, file_name, importer, status, record_count, ts, error),
    )


def records_from_source_rows(rows: Iterable[dict[str, Any]]) -> list[Record]:
    """把 data_sources 行还原为 Record（不含 value；value 仍在 daily_reviews/md）。"""
    out: list[Record] = []
    for r in rows:
        out.append(
            Record(
                date=str(r["date"]),
                field=str(r["field"]),
                value="",  # 来源表不存值
                unit=None,
                source_kind=SourceKind(str(r["source_kind"])),
                source_name=str(r["source_name"]),
                confidence=float(r["confidence"] or 0),
                is_estimated=bool(r["is_estimated"]),
                is_partial=bool(r["is_partial"]),
            )
        )
    return out
