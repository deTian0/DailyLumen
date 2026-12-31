"""照片信息资产与细粒度生理/有氧/体成分明细的 SQLite 持久化层（v21）。

包含四张表的幂等写入与查询：
- ``screen_hourly``   ：小时级屏幕使用分布
- ``cardio_rides``    ：骑行 / 通勤有氧订单明细
- ``inbody_reports``  ：InBody 专业体成分全量指标（标量 + JSON 节段/阻抗）
- ``media_assets``    ：历史归档照片资产台账（按 ``extracted_ver`` 支持扩字段增量回溯）
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

from .schema_defs import (
    CARDIO_RIDES_COLUMNS,
    INBODY_REPORTS_COLUMNS,
    MEDIA_ASSETS_COLUMNS,
)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _as_json(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    return json.dumps(val, ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------------------
# screen_hourly
# ---------------------------------------------------------------------------

def upsert_screen_hourly(
    conn: sqlite3.Connection,
    date_str: str,
    rows: list[dict[str, Any]],
    *,
    source_kind: str = "screenshot",
) -> int:
    """幂等写入某日的小时级屏幕使用分布；返回写入条数。"""
    if not date_str:
        raise ValueError("upsert_screen_hourly 需要 date")
    written = 0
    for row in rows or []:
        if "hour" not in row or row["hour"] is None:
            continue
        hour = int(row["hour"])
        minutes = float(row.get("minutes") or 0)
        sk = str(row.get("source_kind") or source_kind)
        conn.execute(
            """
            INSERT INTO screen_hourly (date, hour, minutes, source_kind)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(date, hour, source_kind) DO UPDATE SET
                minutes = excluded.minutes
            """,
            (date_str, hour, minutes, sk),
        )
        written += 1
    return written


def load_screen_hourly(
    conn: sqlite3.Connection,
    *,
    date: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> list[sqlite3.Row]:
    """按 ``(date, hour)`` 升序返回小时级屏幕分布。"""
    clauses: list[str] = []
    params: list[Any] = []
    if date is not None:
        clauses.append("date = ?")
        params.append(date)
    if start is not None:
        clauses.append("date >= ?")
        params.append(start)
    if end is not None:
        clauses.append("date <= ?")
        params.append(end)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(
        f"SELECT * FROM screen_hourly {where} ORDER BY date, hour, source_kind",
        params,
    ).fetchall()


# ---------------------------------------------------------------------------
# cardio_rides
# ---------------------------------------------------------------------------

def make_ride_key(row: dict[str, Any]) -> str:
    """为单次骑行生成稳定幂等主键：显式 ride_key > raw_hash > (date, started_at, platform)。"""
    if row.get("ride_key"):
        return str(row["ride_key"]).strip()
    if row.get("raw_hash"):
        return f"hash:{str(row['raw_hash']).strip()}"
    date_str = str(row.get("date") or "").strip()
    started = str(row.get("started_at") or "na").strip()
    platform = str(row.get("platform") or "meituan").strip()
    return f"{date_str}|{started}|{platform}"


def upsert_cardio_ride(
    conn: sqlite3.Connection,
    row: dict[str, Any],
    *,
    overwrite: bool = False,
) -> str:
    """幂等写入一条骑行 / 有氧记录；返回最终 ride_key。"""
    date_str = str(row.get("date") or "").strip()
    if not date_str:
        raise ValueError("upsert_cardio_ride 需要 date")
    ride_key = make_ride_key(row)
    payload = {
        "ride_key": ride_key,
        "date": date_str,
        "started_at": row.get("started_at"),
        "duration_sec": row.get("duration_sec"),
        "distance_km": row.get("distance_km"),
        "kcal": row.get("kcal"),
        "carbon_g": row.get("carbon_g"),
        "saved_yuan": row.get("saved_yuan"),
        "platform": row.get("platform") or "meituan",
        "route_hint": row.get("route_hint"),
        "raw_hash": row.get("raw_hash"),
        "note": row.get("note"),
    }
    cols = CARDIO_RIDES_COLUMNS
    placeholders = ", ".join("?" for _ in cols)
    if overwrite:
        updates = ", ".join(f"{c} = excluded.{c}" for c in cols if c != "ride_key")
    else:
        updates = ", ".join(
            f"{c} = COALESCE(excluded.{c}, cardio_rides.{c})"
            for c in cols
            if c != "ride_key"
        )
    conn.execute(
        f"INSERT INTO cardio_rides ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT(ride_key) DO UPDATE SET {updates}",
        [payload[c] for c in cols],
    )
    return ride_key


def load_cardio_rides(
    conn: sqlite3.Connection,
    *,
    date: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> list[sqlite3.Row]:
    """按日期与出发时间升序返回骑行/有氧明细。"""
    clauses: list[str] = []
    params: list[Any] = []
    if date is not None:
        clauses.append("date = ?")
        params.append(date)
    if start is not None:
        clauses.append("date >= ?")
        params.append(start)
    if end is not None:
        clauses.append("date <= ?")
        params.append(end)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(
        f"SELECT * FROM cardio_rides {where} ORDER BY date, started_at, ride_key",
        params,
    ).fetchall()


# ---------------------------------------------------------------------------
# inbody_reports
# ---------------------------------------------------------------------------

def upsert_inbody_report(
    conn: sqlite3.Connection,
    row: dict[str, Any],
    *,
    overwrite: bool = False,
) -> str:
    """幂等写入一份 InBody 报告（主键 measured_at）；返回 measured_at。"""
    measured_at = str(row.get("measured_at") or "").strip()
    date_str = str(row.get("date") or "").strip()
    if not measured_at and date_str:
        measured_at = date_str
    if not measured_at:
        raise ValueError("upsert_inbody_report 需要 measured_at 或 date")
    if not date_str:
        date_str = measured_at[:10]

    payload: dict[str, Any] = {c: row.get(c) for c in INBODY_REPORTS_COLUMNS}
    payload["measured_at"] = measured_at
    payload["date"] = date_str
    for jcol in ("segments_json", "impedance_json", "assessment_json", "images_json", "raw_json"):
        payload[jcol] = _as_json(payload.get(jcol))

    cols = INBODY_REPORTS_COLUMNS
    placeholders = ", ".join("?" for _ in cols)
    if overwrite:
        updates = ", ".join(f"{c} = excluded.{c}" for c in cols if c != "measured_at")
    else:
        updates = ", ".join(
            f"{c} = COALESCE(excluded.{c}, inbody_reports.{c})"
            for c in cols
            if c != "measured_at"
        )
    conn.execute(
        f"INSERT INTO inbody_reports ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT(measured_at) DO UPDATE SET {updates}",
        [payload[c] for c in cols],
    )
    return measured_at


def load_inbody_reports(
    conn: sqlite3.Connection,
    *,
    start: str | None = None,
    end: str | None = None,
) -> list[sqlite3.Row]:
    """按测量时间升序返回 InBody 报告列表。"""
    clauses: list[str] = []
    params: list[Any] = []
    if start is not None:
        clauses.append("date >= ?")
        params.append(start)
    if end is not None:
        clauses.append("date <= ?")
        params.append(end)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(
        f"SELECT * FROM inbody_reports {where} ORDER BY measured_at",
        params,
    ).fetchall()


# ---------------------------------------------------------------------------
# media_assets
# ---------------------------------------------------------------------------

def upsert_media_asset(
    conn: sqlite3.Connection,
    row: dict[str, Any],
    *,
    overwrite_category: bool = False,
) -> str:
    """幂等写入/更新一张照片资产台账（主键 md5）。

    保护语义（避免重跑 ``sync-index`` 冲掉人工/AI 标注）：
    - ``biz_date`` / ``note`` 走 COALESCE；
    - ``extracted_ver`` 取 ``MAX(旧值, 新值)``（只进不退）；
    - ``category`` 默认仅在旧值为空或 ``unknown`` 或 ``current_*`` 时覆盖；
      传 ``overwrite_category=True`` 可显式纠正分类（如修正误标的 ``inbody_land``）。
    """
    md5 = str(row.get("md5") or "").strip().lower()
    if not md5:
        raise ValueError("upsert_media_asset 需要 md5")
    archive_path = str(row.get("archive_path") or "").strip()
    if not archive_path:
        raise ValueError("upsert_media_asset 需要 archive_path")

    extracted_ver = int(row.get("extracted_ver") or 0)
    extracted_at = row.get("extracted_at")
    if extracted_ver > 0 and not extracted_at:
        extracted_at = _now_iso()

    payload = {
        "md5": md5,
        "archive_date": row.get("archive_date") or None,
        "biz_date": row.get("biz_date") or None,
        "category": str(row.get("category") or "unknown").strip() or "unknown",
        "source": row.get("source") or None,
        "captured_at": row.get("captured_at") or None,
        "orig_path": row.get("orig_path") or None,
        "archive_path": archive_path,
        "size_kb": row.get("size_kb"),
        "extracted_ver": extracted_ver,
        "extracted_at": extracted_at,
        "note": row.get("note") or None,
    }
    cols = MEDIA_ASSETS_COLUMNS
    placeholders = ", ".join("?" for _ in cols)
    cat_expr = (
        "excluded.category"
        if overwrite_category
        else (
            "CASE WHEN media_assets.category IS NULL "
            "OR media_assets.category IN ('', 'unknown') "
            "OR media_assets.category LIKE 'current_%' "
            "THEN excluded.category ELSE media_assets.category END"
        )
    )
    conn.execute(
        f"""
        INSERT INTO media_assets ({', '.join(cols)}) VALUES ({placeholders})
        ON CONFLICT(md5) DO UPDATE SET
            archive_date  = COALESCE(excluded.archive_date, media_assets.archive_date),
            biz_date      = COALESCE(excluded.biz_date, media_assets.biz_date),
            category      = {cat_expr},
            source        = COALESCE(excluded.source, media_assets.source),
            captured_at   = COALESCE(excluded.captured_at, media_assets.captured_at),
            orig_path     = COALESCE(excluded.orig_path, media_assets.orig_path),
            archive_path  = excluded.archive_path,
            size_kb       = COALESCE(excluded.size_kb, media_assets.size_kb),
            extracted_ver = MAX(media_assets.extracted_ver, excluded.extracted_ver),
            extracted_at  = CASE
                WHEN excluded.extracted_ver > media_assets.extracted_ver
                THEN COALESCE(excluded.extracted_at, media_assets.extracted_at)
                ELSE media_assets.extracted_at
            END,
            note          = COALESCE(excluded.note, media_assets.note)
        """,
        [payload[c] for c in cols],
    )
    return md5


def mark_media_extracted(
    conn: sqlite3.Connection,
    md5: str,
    *,
    extracted_ver: int,
    biz_date: str | None = None,
    category: str | None = None,
    note: str | None = None,
) -> bool:
    """按 md5 标记照片已提取完成（并可选更新 biz_date / 纠正 category）。返回是否命中行。"""
    key = str(md5 or "").strip().lower()
    if not key:
        return False
    cur = conn.execute(
        """
        UPDATE media_assets
        SET extracted_ver = MAX(extracted_ver, ?),
            extracted_at  = ?,
            biz_date      = COALESCE(?, biz_date),
            category      = COALESCE(?, category),
            note          = COALESCE(?, note)
        WHERE md5 = ?
        """,
        (int(extracted_ver), _now_iso(), biz_date, category, note, key),
    )
    return bool(cur.rowcount and cur.rowcount > 0)


def load_media_assets(
    conn: sqlite3.Connection,
    *,
    pending_below_ver: int | None = None,
    category: str | None = None,
    since: str | None = None,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    """查询照片资产台账（支持按未提取版本、分类、起始日期过滤）。"""
    clauses: list[str] = []
    params: list[Any] = []
    if pending_below_ver is not None:
        clauses.append("extracted_ver < ?")
        params.append(int(pending_below_ver))
    if category:
        clauses.append("category = ?")
        params.append(category)
    if since:
        clauses.append(
            "(COALESCE(biz_date, substr(captured_at, 1, 10), substr(archive_date, 1, 10), '') >= ?)"
        )
        params.append(since)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        f"SELECT * FROM media_assets {where} "
        "ORDER BY COALESCE(biz_date, captured_at, archive_date, '') DESC, archive_path"
    )
    if limit is not None and limit > 0:
        sql += " LIMIT ?"
        params.append(int(limit))
    return conn.execute(sql, params).fetchall()


def media_status_summary(
    conn: sqlite3.Connection,
    *,
    target_ver: int,
) -> dict[str, Any]:
    """汇总照片资产台账进度与各明细表当前行数。"""
    total = conn.execute("SELECT COUNT(*) FROM media_assets").fetchone()[0]
    done = conn.execute(
        "SELECT COUNT(*) FROM media_assets WHERE extracted_ver >= ?",
        (int(target_ver),),
    ).fetchone()[0]
    by_cat = [
        {
            "category": r[0],
            "total": r[1],
            "done": r[2],
            "pending": r[1] - r[2],
        }
        for r in conn.execute(
            """
            SELECT category,
                   COUNT(*) AS total,
                   SUM(CASE WHEN extracted_ver >= ? THEN 1 ELSE 0 END) AS done
            FROM media_assets
            GROUP BY category
            ORDER BY total DESC, category
            """,
            (int(target_ver),),
        ).fetchall()
    ]
    tables = {}
    for tbl in ("screen_hourly", "cardio_rides", "inbody_reports", "app_usage", "nutrition_items"):
        try:
            tables[tbl] = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        except sqlite3.OperationalError:
            tables[tbl] = 0
    return {
        "target_ver": int(target_ver),
        "media_total": total,
        "media_done": done,
        "media_pending": total - done,
        "by_category": by_cat,
        "table_counts": tables,
    }
