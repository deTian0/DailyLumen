"""个人财务仓库层（SQL 仅在此；禁止依赖 integrations 层）。

负责：
- 财务流水导入预览（只读）与单事务窗口替换入库（复用 ``import_log``）
- 保留 ``fin_txn_overrides`` 人工覆盖标注
- 月末账户余额快照 ``fin_balance_snapshots`` 与分类预算 ``fin_budgets`` CRUD
- 读取数据并调用 ``core.finance`` 纯函数计算月度摘要与交叉洞察
"""
from __future__ import annotations

import sqlite3
import statistics
from collections import defaultdict
from datetime import datetime
from typing import Any

from ..core.finance import (
    compute_net_worth_dict,
    prev_month,
    summarize_cross_insights,
    summarize_transactions,
)
from .source_repo import is_file_imported, log_import

_IMPORTER_NAME = "suishouji_xlsx"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _summarize_by_type(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    counts: dict[str, int] = defaultdict(int)
    amounts: dict[str, float] = defaultdict(float)
    for r in rows:
        t = str(r["txn_type"])
        counts[t] += 1
        amounts[t] += float(r["amount"])
    return {
        t: {"count": counts[t], "amount": round(amounts[t], 2)}
        for t in sorted(counts)
    }


def preview_suishouji_rows(
    conn: sqlite3.Connection,
    *,
    file_hash: str,
    file_name: str,
    parsed: list[dict[str, Any]],
    source: str = "suishouji",
) -> dict[str, Any]:
    """只读预览随手记导入影响范围，不修改数据库。"""
    already_imported = is_file_imported(conn, file_hash)

    if not parsed:
        return {
            "file_name": file_name,
            "file_hash": file_hash,
            "already_imported": already_imported,
            "total_rows": 0,
            "by_type": {},
            "date_range": (None, None),
            "to_insert": 0,
            "to_delete": 0,
            "unchanged": 0,
            "overrides_preserved": 0,
        }

    dates = [str(r["date"]) for r in parsed]
    min_date, max_date = min(dates), max(dates)
    new_hashes = {str(r["txn_hash"]) for r in parsed}

    existing_rows = conn.execute(
        "SELECT txn_hash FROM fin_transactions WHERE source=? AND date>=? AND date<=?",
        (source, min_date, max_date),
    ).fetchall()
    existing_hashes = {str(r[0]) for r in existing_rows}

    to_insert = len(new_hashes - existing_hashes)
    to_delete = len(existing_hashes - new_hashes)
    unchanged = len(new_hashes & existing_hashes)

    overrides_preserved = 0
    if new_hashes:
        placeholders = ",".join("?" * len(new_hashes))
        row = conn.execute(
            f"SELECT COUNT(*) FROM fin_txn_overrides WHERE txn_hash IN ({placeholders})",
            tuple(new_hashes),
        ).fetchone()
        overrides_preserved = int(row[0]) if row else 0

    return {
        "file_name": file_name,
        "file_hash": file_hash,
        "already_imported": already_imported,
        "total_rows": len(parsed),
        "by_type": _summarize_by_type(parsed),
        "date_range": (min_date, max_date),
        "to_insert": to_insert,
        "to_delete": to_delete,
        "unchanged": unchanged,
        "overrides_preserved": overrides_preserved,
    }


def apply_suishouji_rows(
    conn: sqlite3.Connection,
    *,
    file_hash: str,
    file_name: str,
    parsed: list[dict[str, Any]],
    source: str = "suishouji",
    force: bool = False,
) -> dict[str, Any]:
    """按日期窗口单事务替换入库随手记解析结果；重复文件默认跳过。"""
    if not force and is_file_imported(conn, file_hash):
        return {
            "status": "skipped_duplicate",
            "file_name": file_name,
            "file_hash": file_hash,
            "record_count": 0,
            "deleted": 0,
            "date_range": (None, None),
        }

    if not parsed:
        log_import(
            conn,
            file_hash=file_hash,
            file_name=file_name,
            importer=_IMPORTER_NAME,
            status="ok",
            record_count=0,
        )
        return {
            "status": "ok",
            "file_name": file_name,
            "file_hash": file_hash,
            "record_count": 0,
            "deleted": 0,
            "date_range": (None, None),
        }

    dates = [str(r["date"]) for r in parsed]
    min_date, max_date = min(dates), max(dates)

    log_import(
        conn,
        file_hash=file_hash,
        file_name=file_name,
        importer=_IMPORTER_NAME,
        status="ok",
        record_count=len(parsed),
    )
    id_row = conn.execute(
        "SELECT id FROM import_log WHERE file_hash=?",
        (file_hash,),
    ).fetchone()
    import_id = int(id_row[0]) if id_row else None

    cur = conn.execute(
        "DELETE FROM fin_transactions WHERE source=? AND date>=? AND date<=?",
        (source, min_date, max_date),
    )
    deleted = int(cur.rowcount or 0)

    conn.executemany(
        "INSERT INTO fin_transactions("
        "txn_hash, source, txn_type, occurred_at, date, month, hour, "
        "cat1, cat2, account, account_to, currency, amount, "
        "merchant, project, recorder, note, "
        "counts_in_spend, counts_in_income, import_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                r["txn_hash"], r["source"], r["txn_type"], r["occurred_at"],
                r["date"], r["month"], r["hour"],
                r["cat1"], r["cat2"], r["account"], r["account_to"],
                r["currency"], r["amount"],
                r["merchant"], r["project"], r["recorder"], r["note"],
                r["counts_in_spend"], r["counts_in_income"], import_id,
            )
            for r in parsed
        ],
    )
    return {
        "status": "ok",
        "file_name": file_name,
        "file_hash": file_hash,
        "record_count": len(parsed),
        "deleted": deleted,
        "date_range": (min_date, max_date),
        "by_type": _summarize_by_type(parsed),
        "import_id": import_id,
    }


def upsert_balance_snapshot(
    conn: sqlite3.Connection,
    *,
    month: str,
    account: str,
    kind: str,
    balance: float,
    currency: str = "CNY",
    cny_amount: float | None = None,
    note: str = "",
) -> dict[str, Any]:
    """录入/更新月末账户余额快照。

    约定：``asset`` 余额为正（>=0）；``debt`` 统一规范为负数（<=0），
    因此净资产可直接 ``SUM(cny_amount)``。
    """
    m = month.strip()
    acct = account.strip()
    k = kind.strip()
    if k not in ("asset", "debt"):
        raise ValueError(f"非法 kind: {kind}（须为 asset 或 debt）")
    bal = round(float(balance), 2)
    if k == "debt" and bal > 0:
        bal = -bal
    cny = round(float(cny_amount), 2) if cny_amount is not None else bal
    if k == "debt" and cny > 0:
        cny = -cny
    ts = _now()
    conn.execute(
        "INSERT INTO fin_balance_snapshots("
        "month, account, kind, currency, balance, cny_amount, note, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(month, account) DO UPDATE SET "
        "kind=excluded.kind, currency=excluded.currency, "
        "balance=excluded.balance, cny_amount=excluded.cny_amount, "
        "note=excluded.note, updated_at=excluded.updated_at",
        (m, acct, k, currency.strip() or "CNY", bal, cny, note.strip(), ts),
    )
    return {
        "month": m,
        "account": acct,
        "kind": k,
        "currency": currency.strip() or "CNY",
        "balance": bal,
        "cny_amount": cny,
        "note": note.strip(),
        "updated_at": ts,
    }


def list_balance_snapshots(
    conn: sqlite3.Connection,
    *,
    month: str | None = None,
) -> list[dict[str, Any]]:
    """查询指定月或最新一个月的余额快照。"""
    target_month = month.strip() if month else None
    if not target_month:
        row = conn.execute("SELECT MAX(month) FROM fin_balance_snapshots").fetchone()
        target_month = str(row[0]) if row and row[0] else None
    if not target_month:
        return []
    rows = conn.execute(
        "SELECT month, account, kind, currency, balance, cny_amount, note, updated_at "
        "FROM fin_balance_snapshots WHERE month=? ORDER BY kind ASC, account ASC",
        (target_month,),
    ).fetchall()
    keys = ("month", "account", "kind", "currency", "balance", "cny_amount", "note", "updated_at")
    return [dict(zip(keys, r, strict=True)) for r in rows]


def upsert_budget(
    conn: sqlite3.Connection,
    *,
    month: str,
    cat1: str,
    amount: float,
) -> dict[str, Any]:
    """设置/更新某月（或 ``default``）分类预算；``cat1='_TOTAL_'`` 表示月总支出预算。"""
    m = month.strip()
    c = cat1.strip()
    amt = round(float(amount), 2)
    if amt < 0:
        raise ValueError("预算金额不能为负数")
    ts = _now()
    conn.execute(
        "INSERT INTO fin_budgets(month, cat1, amount, updated_at) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(month, cat1) DO UPDATE SET "
        "amount=excluded.amount, updated_at=excluded.updated_at",
        (m, c, amt, ts),
    )
    return {"month": m, "cat1": c, "amount": amt, "updated_at": ts}


def get_effective_budgets(conn: sqlite3.Connection, month: str) -> dict[str, float]:
    """获取某月生效的预算映射：当月未设置的分类回退到 ``month='default'``。"""
    out: dict[str, float] = {}
    for m in ("default", month.strip()):
        rows = conn.execute(
            "SELECT cat1, amount FROM fin_budgets WHERE month=?",
            (m,),
        ).fetchall()
        for r in rows:
            out[str(r[0])] = round(float(r[1]), 2)
    return out


def upsert_override(
    conn: sqlite3.Connection,
    *,
    txn_hash: str,
    cat1: str | None = None,
    cat2: str | None = None,
    tag: str = "",
    note_extra: str = "",
) -> dict[str, Any]:
    """写入/更新单笔流水的人工覆盖标注（窗口替换重新导入时不丢失）。"""
    ts = _now()
    conn.execute(
        "INSERT INTO fin_txn_overrides(txn_hash, cat1, cat2, tag, note_extra, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(txn_hash) DO UPDATE SET "
        "cat1=excluded.cat1, cat2=excluded.cat2, "
        "tag=excluded.tag, note_extra=excluded.note_extra, "
        "updated_at=excluded.updated_at",
        (txn_hash, cat1, cat2, tag, note_extra, ts),
    )
    return {
        "txn_hash": txn_hash,
        "cat1": cat1,
        "cat2": cat2,
        "tag": tag,
        "note_extra": note_extra,
        "updated_at": ts,
    }


def latest_transaction_month(conn: sqlite3.Connection) -> str | None:
    """返回库中最新有流水记录的月份（YYYY-MM）。"""
    row = conn.execute("SELECT MAX(month) FROM fin_transactions").fetchone()
    return str(row[0]) if row and row[0] else None


def list_available_months(conn: sqlite3.Connection) -> list[str]:
    """返回库中存在流水的月份列表（降序 YYYY-MM）。"""
    rows = conn.execute(
        "SELECT DISTINCT month FROM fin_transactions ORDER BY month DESC"
    ).fetchall()
    return [str(r[0]) for r in rows if r[0]]


def list_finance_imports(
    conn: sqlite3.Connection,
    *,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """查询最近 ``limit`` 条随手记导入日志。"""
    if not _table_exists(conn, "import_log"):
        return []
    rows = conn.execute(
        "SELECT id, file_name, file_hash, status, record_count, imported_at "
        "FROM import_log WHERE importer=? ORDER BY id DESC LIMIT ?",
        (_IMPORTER_NAME, int(limit)),
    ).fetchall()
    keys = ("id", "file_name", "file_hash", "status", "record_count", "imported_at")
    return [dict(zip(keys, r, strict=True)) for r in rows]


def compute_monthly_trend(
    conn: sqlite3.Connection,
    *,
    months: int = 12,
    end_month: str | None = None,
) -> list[dict[str, Any]]:
    """以 ``end_month``（默认最新月）为终点，向前取最近 ``months`` 个有数据月份（升序返回）。"""
    target_end = end_month.strip() if end_month else latest_transaction_month(conn)
    if not target_end:
        return []

    rows = conn.execute(
        "SELECT month, "
        "COALESCE(SUM(CASE WHEN counts_in_income=1 THEN amount ELSE 0 END), 0.0), "
        "COALESCE(SUM(CASE WHEN counts_in_spend=1 THEN amount ELSE 0 END), 0.0) "
        "FROM fin_transactions WHERE month<=? "
        "GROUP BY month ORDER BY month DESC LIMIT ?",
        (target_end, int(months)),
    ).fetchall()
    if not rows:
        return []

    sel_months = [str(r[0]) for r in rows]
    nw_map: dict[str, float] = {}
    if _table_exists(conn, "fin_balance_snapshots") and sel_months:
        ph = ",".join("?" * len(sel_months))
        nw_rows = conn.execute(
            f"SELECT month, SUM(cny_amount) FROM fin_balance_snapshots "
            f"WHERE month IN ({ph}) GROUP BY month",
            tuple(sel_months),
        ).fetchall()
        nw_map = {str(r[0]): round(float(r[1] or 0.0), 2) for r in nw_rows}

    out: list[dict[str, Any]] = []
    for r in reversed(rows):
        m = str(r[0])
        inc = round(float(r[1] or 0.0), 2)
        exp = round(float(r[2] or 0.0), 2)
        net = round(inc - exp, 2)
        sr = round(net / inc * 100, 1) if inc > 0 else None
        out.append({
            "month": m,
            "income": inc,
            "expense": exp,
            "net_saving": net,
            "saving_rate": sr,
            "net_worth": nw_map.get(m),
        })
    return out


def query_transactions(
    conn: sqlite3.Connection,
    *,
    month: str,
    cat1: str | None = None,
    txn_type: str | None = None,
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """查询某月流水明细（含人工覆盖标注与分页）。"""
    where: list[str] = ["t.month = ?"]
    params: list[Any] = [month.strip()]

    if cat1:
        where.append("COALESCE(o.cat1, t.cat1) = ?")
        params.append(cat1.strip())

    if txn_type:
        tt = txn_type.strip()
        if tt == "adjust":
            where.append("t.txn_type IN ('balance_adj', 'debt_adj')")
        else:
            where.append("t.txn_type = ?")
            params.append(tt)

    if q and q.strip():
        like = f"%{q.strip()}%"
        where.append(
            "(t.note LIKE ? OR t.merchant LIKE ? OR COALESCE(o.cat1, t.cat1) LIKE ? "
            "OR COALESCE(o.cat2, t.cat2) LIKE ? OR t.account LIKE ? OR COALESCE(o.tag, '') LIKE ?)"
        )
        params.extend([like, like, like, like, like, like])

    where_sql = " AND ".join(where)
    base_from = (
        "FROM fin_transactions t "
        "LEFT JOIN fin_txn_overrides o ON o.txn_hash = t.txn_hash "
        f"WHERE {where_sql}"
    )

    total_row = conn.execute(f"SELECT COUNT(*) {base_from}", tuple(params)).fetchone()
    total = int(total_row[0]) if total_row else 0

    rows = conn.execute(
        "SELECT t.txn_hash, t.txn_type, t.occurred_at, t.date, t.month, t.hour, "
        "COALESCE(o.cat1, t.cat1), COALESCE(o.cat2, t.cat2), "
        "t.cat1, t.cat2, t.account, t.account_to, t.currency, t.amount, "
        "t.merchant, t.project, t.note, "
        "COALESCE(o.tag, ''), COALESCE(o.note_extra, ''), "
        "CASE WHEN o.txn_hash IS NOT NULL THEN 1 ELSE 0 END "
        f"{base_from} ORDER BY t.occurred_at DESC, t.id DESC LIMIT ? OFFSET ?",
        (*params, int(limit), int(offset)),
    ).fetchall()

    items: list[dict[str, Any]] = []
    for r in rows:
        items.append({
            "txn_hash": str(r[0]),
            "txn_type": str(r[1]),
            "occurred_at": str(r[2]),
            "date": str(r[3]),
            "month": str(r[4]),
            "hour": int(r[5]) if r[5] is not None else None,
            "cat1": str(r[6] or ""),
            "cat2": str(r[7] or ""),
            "raw_cat1": str(r[8] or ""),
            "raw_cat2": str(r[9] or ""),
            "account": str(r[10] or ""),
            "account_to": str(r[11] or ""),
            "currency": str(r[12] or "CNY"),
            "amount": round(float(r[13] or 0.0), 2),
            "merchant": str(r[14] or ""),
            "project": str(r[15] or ""),
            "note": str(r[16] or ""),
            "tag": str(r[17] or ""),
            "note_extra": str(r[18] or ""),
            "has_override": bool(r[19]),
        })

    return {
        "total": total,
        "limit": int(limit),
        "offset": int(offset),
        "items": items,
    }


def _load_effective_txns(conn: sqlite3.Connection, month: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT t.txn_hash, t.txn_type, t.occurred_at, t.date, t.month, t.hour, "
        "COALESCE(o.cat1, t.cat1) AS eff_cat1, COALESCE(o.cat2, t.cat2) AS eff_cat2, "
        "t.account, t.account_to, t.amount, t.merchant, t.note, "
        "t.counts_in_spend, t.counts_in_income "
        "FROM fin_transactions t "
        "LEFT JOIN fin_txn_overrides o ON o.txn_hash = t.txn_hash "
        "WHERE t.month = ? "
        "ORDER BY t.occurred_at DESC",
        (month,),
    ).fetchall()
    keys = (
        "txn_hash", "txn_type", "occurred_at", "date", "month", "hour",
        "cat1", "cat2", "account", "account_to", "amount", "merchant", "note",
        "counts_in_spend", "counts_in_income",
    )
    return [dict(zip(keys, r, strict=True)) for r in rows]


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def compute_monthly_summary(conn: sqlite3.Connection, month: str) -> dict[str, Any]:
    """查询指定月份的流水/预算/历史基线/快照并调用纯计算汇总。"""
    m = month.strip()
    txns = _load_effective_txns(conn, m)
    budgets = get_effective_budgets(conn, m)

    pm = prev_month(m)
    pm_row = conn.execute(
        "SELECT "
        "COALESCE(SUM(CASE WHEN counts_in_spend=1 THEN amount ELSE 0 END), 0.0), "
        "COALESCE(SUM(CASE WHEN counts_in_income=1 THEN amount ELSE 0 END), 0.0) "
        "FROM fin_transactions WHERE month=?",
        (pm,),
    ).fetchone()
    prev_spend = round(float(pm_row[0] or 0.0), 2)
    prev_income = round(float(pm_row[1] or 0.0), 2)

    months: list[str] = []
    cur = m
    for _ in range(6):
        cur = prev_month(cur)
        months.append(cur)
    placeholders = ",".join("?" * len(months))
    hist_rows = conn.execute(
        "SELECT t.month, COALESCE(o.cat1, t.cat1) AS eff_cat1, SUM(t.amount) "
        "FROM fin_transactions t "
        "LEFT JOIN fin_txn_overrides o ON o.txn_hash = t.txn_hash "
        f"WHERE t.counts_in_spend=1 AND t.month IN ({placeholders}) "
        "GROUP BY t.month, eff_cat1",
        tuple(months),
    ).fetchall()
    by_cat: dict[str, list[float]] = defaultdict(list)
    for r in hist_rows:
        amt = float(r[2] or 0.0)
        if amt > 0:
            by_cat[str(r[1])].append(amt)
    hist_medians = {c: round(float(statistics.median(v)), 2) for c, v in by_cat.items() if v}

    snaps = list_balance_snapshots(conn, month=m)
    snap_month = m
    if not snaps:
        snaps = list_balance_snapshots(conn, month=pm)
        snap_month = pm
    avg_rows = conn.execute(
        "SELECT month, SUM(amount) FROM fin_transactions "
        "WHERE counts_in_spend=1 AND month<=? "
        "GROUP BY month ORDER BY month DESC LIMIT 6",
        (m,),
    ).fetchall()
    recent_spends = [float(r[1] or 0.0) for r in avg_rows]
    nw = compute_net_worth_dict(snaps, snap_month, recent_spends)

    return summarize_transactions(
        m,
        txns,
        budgets,
        prev_spend=prev_spend,
        prev_income=prev_income,
        hist_medians=hist_medians,
        net_worth=nw,
    )


def compute_cross_insights(conn: sqlite3.Connection, month: str) -> dict[str, Any]:
    """读取流水与复盘/学习/训练表并调用纯函数计算交叉统计。"""
    m = month.strip()
    txns = _load_effective_txns(conn, m)

    daily_reviews: list[tuple[str, float | None, float | None]] = []
    if _table_exists(conn, "daily_reviews"):
        dr_rows = conn.execute(
            "SELECT date, system_score, sleep_h FROM daily_reviews WHERE month=?",
            (m,),
        ).fetchall()
        daily_reviews = [
            (
                str(r[0]),
                float(r[1]) if r[1] is not None else None,
                float(r[2]) if r[2] is not None else None,
            )
            for r in dr_rows
        ]

    learn_minutes: float | None = None
    if _table_exists(conn, "learning_logs"):
        row = conn.execute(
            "SELECT COALESCE(SUM(minutes), 0.0) FROM learning_logs WHERE date LIKE ?",
            (f"{m}-%",),
        ).fetchone()
        if row and float(row[0] or 0.0) > 0:
            learn_minutes = round(float(row[0]), 1)

    training_count: int | None = None
    if _table_exists(conn, "training_sessions"):
        row = conn.execute(
            "SELECT COUNT(*) FROM training_sessions WHERE date LIKE ?",
            (f"{m}-%",),
        ).fetchone()
        if row and int(row[0] or 0) > 0:
            training_count = int(row[0])

    return summarize_cross_insights(m, txns, daily_reviews, learn_minutes, training_count)
