"""个人财务仓库层（SQL 仅在此；禁止依赖 integrations 层）。

负责：
- 财务流水导入预览（只读）与单事务窗口替换入库（复用 ``import_log``）
- 保留 ``fin_txn_overrides`` 人工覆盖标注
- 月末账户余额快照 ``fin_balance_snapshots`` 与分类预算 ``fin_budgets`` CRUD
- 读取数据并调用 ``core.finance`` 纯函数计算月度摘要与交叉洞察
"""
from __future__ import annotations

import re
import sqlite3
import statistics
from collections import defaultdict
from datetime import datetime
from typing import Any

from ..core.finance import (
    NATURE_RIGID,
    classify_expense_nature,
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


def list_raw_budgets(conn: sqlite3.Connection, month: str) -> dict[str, float]:
    """查询指定月（或 ``default``）原始预算行（不含回退合并）。"""
    rows = conn.execute(
        "SELECT cat1, amount FROM fin_budgets WHERE month=?",
        (month.strip(),),
    ).fetchall()
    return {str(r[0]): round(float(r[1]), 2) for r in rows}


def get_effective_budgets(conn: sqlite3.Connection, month: str) -> dict[str, float]:
    """获取某月生效的预算映射：当月未设置的分类回退到 ``month='default'``。"""
    out: dict[str, float] = {}
    for m in ("default", month.strip()):
        out.update(list_raw_budgets(conn, m))
    return out


def _recent_6m_spends(conn: sqlite3.Connection, end_month: str) -> tuple[list[float], list[float]]:
    """返回截至 ``end_month`` 的近 6 个月 ``(total_spends, rigid_spends)``。"""
    if not _table_exists(conn, "fin_transactions"):
        return [], []
    win_months: list[str] = [end_month]
    cur = end_month
    for _ in range(5):
        cur = prev_month(cur)
        win_months.append(cur)
    ph = ",".join("?" * len(win_months))
    tx_rows = conn.execute(
        "SELECT t.month, COALESCE(o.cat1, t.cat1), COALESCE(o.cat2, t.cat2), t.amount "
        "FROM fin_transactions t "
        "LEFT JOIN fin_txn_overrides o ON o.txn_hash = t.txn_hash "
        f"WHERE t.counts_in_spend=1 AND t.month IN ({ph})",
        tuple(win_months),
    ).fetchall()
    rigid_by_m: dict[str, float] = defaultdict(float)
    all_by_m: dict[str, float] = defaultdict(float)
    for tr in tx_rows:
        m_k = str(tr[0])
        c1 = str(tr[1] or "")
        c2 = str(tr[2] or "")
        amt = float(tr[3] or 0.0)
        all_by_m[m_k] += amt
        if classify_expense_nature(c1, c2) == NATURE_RIGID:
            rigid_by_m[m_k] += amt
    return (
        [v for v in all_by_m.values() if v > 0],
        [v for v in rigid_by_m.values() if v > 0],
    )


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
    recent_spends, rigid_spends = _recent_6m_spends(conn, m)
    nw = compute_net_worth_dict(snaps, snap_month, recent_spends, rigid_spends=rigid_spends)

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


# ---------------------------------------------------------------------------
# F5 / F4 / F3：年度账单与订阅断舍离 / 净资产与应急金曲线 / 饮食花费 vs 健康
# ---------------------------------------------------------------------------

_SUB_KEYWORDS_RE = re.compile(
    r"订阅|会员|VIP|Plus|Pro|iCloud|音乐|视频|网盘|ChatGPT|Cursor|Claude|Spotify|Netflix|YouTube",
    re.IGNORECASE,
)

_DIET_MEAL_CAT2 = {"早午晚餐", "早餐", "午餐", "晚餐", "正餐", "外卖", "食堂", "聚餐"}
_DIET_DRINK_SNACK_KW = ("饮品", "咖啡", "奶茶", "饮料", "水果", "零食", "甜点", "茶饮", "酒水")


def _normalize_sub_name(merchant: str, note: str, cat2: str) -> str:
    """把同一订阅/会员的多笔流水归并到易读名称（清洗内嵌换行，防打断 Markdown 列表）。"""
    raw = re.sub(r"\s+", " ", (merchant or note or cat2 or "未知订阅")).strip()
    # 去掉日期/订单号类尾巴，保持短名
    cleaned = re.sub(r"[\s\-_/]*\d{4,}[^\s]*", "", raw).strip()
    if len(cleaned) > 28:
        cleaned = cleaned[:28].rstrip()
    return cleaned or raw[:28]


def list_available_years(conn: sqlite3.Connection) -> list[int]:
    """返回库中存在财务流水的年份（降序）。"""
    if not _table_exists(conn, "fin_transactions"):
        return []
    rows = conn.execute(
        "SELECT DISTINCT substr(month, 1, 4) FROM fin_transactions ORDER BY 1 DESC"
    ).fetchall()
    out: list[int] = []
    for r in rows:
        if r[0] and str(r[0]).isdigit():
            out.append(int(r[0]))
    return out


def compute_annual_summary(conn: sqlite3.Connection, year: int) -> dict[str, Any]:
    """F5：年度 12 个月收支总览、订阅/会员排行、小额高频漏水、Top 10 分类。"""
    y = int(year)
    y_prefix = f"{y:04d}-"

    if not _table_exists(conn, "fin_transactions"):
        return {
            "year": y,
            "available": False,
            "income_total": 0.0,
            "expense_total": 0.0,
            "net_saving": 0.0,
            "saving_rate": None,
            "months": [],
            "subscriptions": [],
            "subscriptions_total": 0.0,
            "small_freq_count": 0,
            "small_freq_total": 0.0,
            "top_categories": [],
        }

    rows = conn.execute(
        "SELECT t.date, t.month, t.txn_type, "
        "COALESCE(o.cat1, t.cat1) AS eff_cat1, "
        "COALESCE(o.cat2, t.cat2) AS eff_cat2, "
        "t.amount, t.merchant, t.note, "
        "t.counts_in_spend, t.counts_in_income "
        "FROM fin_transactions t "
        "LEFT JOIN fin_txn_overrides o ON o.txn_hash = t.txn_hash "
        "WHERE t.month LIKE ? "
        "ORDER BY t.date ASC",
        (f"{y_prefix}%",),
    ).fetchall()

    month_inc: dict[str, float] = defaultdict(float)
    month_exp: dict[str, float] = defaultdict(float)
    cat_totals: dict[str, float] = defaultdict(float)
    sub_groups: dict[str, dict[str, Any]] = {}
    small_freq_count = 0
    small_freq_total = 0.0
    income_total = 0.0
    expense_total = 0.0

    for r in rows:
        d_str = str(r[0] or "")
        m_str = str(r[1] or "")
        txn_type = str(r[2] or "")
        c1 = str(r[3] or "未分类")
        c2 = str(r[4] or "")
        amt = float(r[5] or 0.0)
        merchant = str(r[6] or "")
        note = str(r[7] or "")
        in_spend = bool(r[8])
        in_income = bool(r[9])

        if in_income:
            income_total += amt
            month_inc[m_str] += amt
        if in_spend:
            expense_total += amt
            month_exp[m_str] += amt
            cat_label = f"{c1}>{c2}" if c2 else c1
            cat_totals[cat_label] += amt

        if txn_type == "expense" and amt > 0:
            if amt < 20:
                small_freq_count += 1
                small_freq_total += amt
            haystack = f"{c2} {merchant} {note}"
            if _SUB_KEYWORDS_RE.search(haystack):
                name = _normalize_sub_name(merchant, note, c2)
                g = sub_groups.setdefault(name, {
                    "name": name,
                    "cat": f"{c1}>{c2}" if c2 else c1,
                    "count": 0,
                    "total": 0.0,
                    "last_date": d_str,
                    "avg_amount": 0.0,
                })
                g["count"] += 1
                g["total"] += amt
                if d_str >= g["last_date"]:
                    g["last_date"] = d_str

    income_total = round(income_total, 2)
    expense_total = round(expense_total, 2)
    net_saving = round(income_total - expense_total, 2)
    saving_rate = round(net_saving / income_total * 100, 1) if income_total > 0 else None

    months: list[dict[str, Any]] = []
    for mo in range(1, 13):
        key = f"{y:04d}-{mo:02d}"
        inc = round(month_inc.get(key, 0.0), 2)
        exp = round(month_exp.get(key, 0.0), 2)
        net = round(inc - exp, 2)
        sr = round(net / inc * 100, 1) if inc > 0 else None
        months.append({
            "month": key,
            "income": inc,
            "expense": exp,
            "net_saving": net,
            "saving_rate": sr,
        })

    subscriptions: list[dict[str, Any]] = []
    for g in sub_groups.values():
        total = round(g["total"], 2)
        cnt = int(g["count"])
        subscriptions.append({
            **g,
            "total": total,
            "avg_amount": round(total / cnt, 2) if cnt > 0 else 0.0,
        })
    subscriptions.sort(key=lambda x: (-x["total"], -x["count"]))
    subs_total = round(sum(s["total"] for s in subscriptions), 2)

    top_categories = [
        {
            "category": k,
            "amount": round(v, 2),
            "pct": round(v / expense_total * 100, 1) if expense_total > 0 else 0.0,
        }
        for k, v in sorted(cat_totals.items(), key=lambda x: x[1], reverse=True)[:10]
    ]

    return {
        "year": y,
        "available": bool(rows),
        "txn_count": len(rows),
        "income_total": income_total,
        "expense_total": expense_total,
        "net_saving": net_saving,
        "saving_rate": saving_rate,
        "months": months,
        "subscriptions": subscriptions[:30],
        "subscriptions_total": subs_total,
        "small_freq_count": small_freq_count,
        "small_freq_total": round(small_freq_total, 2),
        "top_categories": top_categories,
    }


def compute_networth_series(
    conn: sqlite3.Connection,
    *,
    months: int = 12,
    target_months: int = 6,
) -> dict[str, Any]:
    """F4：净资产 & 应急金月度曲线（按 ``fin_balance_snapshots.month`` 升序）。"""
    tm = max(1, int(target_months))
    if not _table_exists(conn, "fin_balance_snapshots"):
        return {
            "available": False,
            "target_months": tm,
            "items": [],
            "latest": None,
        }

    m_rows = conn.execute(
        "SELECT DISTINCT month FROM fin_balance_snapshots ORDER BY month DESC LIMIT ?",
        (max(1, int(months)),),
    ).fetchall()
    sel_months = sorted(str(r[0]) for r in m_rows if r[0])
    if not sel_months:
        return {
            "available": False,
            "target_months": tm,
            "items": [],
            "latest": None,
        }

    items: list[dict[str, Any]] = []
    prev_nw: float | None = None

    for sm in sel_months:
        snaps = list_balance_snapshots(conn, month=sm)
        total_spends, rigid_spends = _recent_6m_spends(conn, sm)
        nw = compute_net_worth_dict(snaps, sm, total_spends, rigid_spends=rigid_spends)
        if not nw:
            continue
        cur_nw = float(nw["net_worth"])
        mom_delta = round(cur_nw - prev_nw, 2) if prev_nw is not None else None
        prev_nw = cur_nw

        avg_total = nw.get("avg_6m_spend")
        avg_rigid = nw.get("avg_6m_rigid_spend")
        liquid = float(nw["liquid_asset"])
        target_amt_total = round(float(avg_total) * tm, 2) if avg_total else None
        target_amt_rigid = round(float(avg_rigid) * tm, 2) if avg_rigid else None
        target_amt = target_amt_total if target_amt_total is not None else target_amt_rigid
        emergency_gap = round(target_amt - liquid, 2) if target_amt is not None else None

        items.append({
            "month": sm,
            "total_asset": nw["total_asset"],
            "total_debt": nw["total_debt"],
            "net_worth": cur_nw,
            "mom_delta": mom_delta,
            "liquid_asset": liquid,
            "avg_6m_spend": avg_total,
            "avg_6m_rigid_spend": avg_rigid,
            "emergency_months": nw["emergency_months_total"],
            "emergency_months_total": nw["emergency_months_total"],
            "emergency_months_rigid": nw["emergency_months_rigid"],
            "emergency_target_months": tm,
            "emergency_target_amount": target_amt,
            "emergency_gap": emergency_gap,
        })

    return {
        "available": bool(items),
        "target_months": tm,
        "items": items,
        "latest": items[-1] if items else None,
    }


def compute_diet_cost_health(
    conn: sqlite3.Connection,
    *,
    months: int = 3,
    protein_target: float | None = None,
) -> dict[str, Any]:
    """F3：饮食花费 vs 饮食健康交叉（正餐/饮品占比、高/低花费日蛋白对比、元/g 蛋白）。"""
    if not (_table_exists(conn, "fin_transactions") and _table_exists(conn, "daily_reviews")):
        return {"available": False, "months": int(months), "note": "缺少财务流水或复盘表"}

    latest_m = latest_transaction_month(conn)
    if not latest_m:
        return {"available": False, "months": int(months), "note": "暂无财务流水"}

    win_months: list[str] = [latest_m]
    cur = latest_m
    for _ in range(max(1, int(months)) - 1):
        cur = prev_month(cur)
        win_months.append(cur)
    ph = ",".join("?" * len(win_months))

    rows = conn.execute(
        "SELECT t.date, COALESCE(o.cat1, t.cat1), COALESCE(o.cat2, t.cat2), "
        "t.amount, t.note, d.diet_kcal, d.protein_g "
        "FROM fin_transactions t "
        "LEFT JOIN fin_txn_overrides o ON o.txn_hash = t.txn_hash "
        "INNER JOIN daily_reviews d ON d.date = t.date "
        f"WHERE t.counts_in_spend=1 AND t.month IN ({ph}) "
        "AND (COALESCE(o.cat1, t.cat1)='食品酒水' "
        "     OR COALESCE(o.cat2, t.cat2) LIKE '%餐%' "
        "     OR COALESCE(o.cat2, t.cat2) LIKE '%饮%' "
        "     OR COALESCE(o.cat2, t.cat2) LIKE '%咖啡%' "
        "     OR COALESCE(o.cat2, t.cat2) LIKE '%零食%' "
        "     OR COALESCE(o.cat2, t.cat2) LIKE '%水果%')",
        tuple(win_months),
    ).fetchall()

    if not rows:
        return {
            "available": False,
            "months": int(months),
            "window": [min(win_months), max(win_months)],
            "note": "近窗内无可与 daily_reviews 匹配的餐饮流水",
        }

    meal_total = 0.0
    drink_snack_total = 0.0
    other_food_total = 0.0
    spend_by_date: dict[str, float] = defaultdict(float)
    diet_by_date: dict[str, tuple[float | None, float | None]] = {}

    for r in rows:
        d_str = str(r[0])
        c2 = str(r[2] or "")
        amt = float(r[3] or 0.0)
        note = str(r[4] or "")
        kcal = float(r[5]) if r[5] is not None else None
        protein = float(r[6]) if r[6] is not None else None

        spend_by_date[d_str] += amt
        diet_by_date[d_str] = (kcal, protein)

        if any(kw in c2 or kw in note for kw in _DIET_DRINK_SNACK_KW):
            drink_snack_total += amt
        elif c2 in _DIET_MEAL_CAT2 or "餐" in c2:
            meal_total += amt
        else:
            other_food_total += amt

    total_food = meal_total + drink_snack_total + other_food_total
    meal_pct = round(meal_total / total_food * 100, 1) if total_food > 0 else 0.0
    drink_snack_pct = round(drink_snack_total / total_food * 100, 1) if total_food > 0 else 0.0

    # 蛋白性价比（元/g）
    protein_cost_pairs = [
        (spend_by_date[d], diet_by_date[d][1])
        for d in spend_by_date
        if diet_by_date[d][1] is not None and float(diet_by_date[d][1] or 0) > 0
    ]
    total_prot_spend = sum(s for s, _ in protein_cost_pairs)
    total_prot_g = sum(float(p) for _, p in protein_cost_pairs if p is not None)
    cost_per_protein_g = round(total_prot_spend / total_prot_g, 3) if total_prot_g > 0 else None

    # 高/低饮食花费日对比（Top 25% vs Bottom 25%）
    sorted_days = sorted(spend_by_date.items(), key=lambda x: x[1])
    k = max(1, len(sorted_days) // 4)
    low_days = sorted_days[:k]
    high_days = sorted_days[-k:]

    def _group_stats(group: list[tuple[str, float]]) -> dict[str, Any]:
        spends = [s for _, s in group]
        kcals = [float(k) for d, _ in group if (k := diet_by_date[d][0]) is not None]
        prots = [float(p) for d, _ in group if (p := diet_by_date[d][1]) is not None]
        hit_rate = None
        if protein_target and prots:
            hits = sum(1 for p in prots if p >= protein_target)
            hit_rate = round(hits / len(prots) * 100, 1)
        return {
            "days": len(group),
            "avg_spend": round(statistics.fmean(spends), 2) if spends else None,
            "avg_kcal": round(statistics.fmean(kcals), 0) if kcals else None,
            "avg_protein_g": round(statistics.fmean(prots), 1) if prots else None,
            "protein_hit_rate_pct": hit_rate,
        }

    return {
        "available": True,
        "months": int(months),
        "window": [min(win_months), max(win_months)],
        "matched_days": len(spend_by_date),
        "total_food_spend": round(total_food, 2),
        "meal_total": round(meal_total, 2),
        "meal_pct": meal_pct,
        "drink_snack_total": round(drink_snack_total, 2),
        "drink_snack_pct": drink_snack_pct,
        "other_food_total": round(other_food_total, 2),
        "cost_per_protein_g": cost_per_protein_g,
        "protein_target_g": protein_target,
        "high_spend_days": _group_stats(high_days),
        "low_spend_days": _group_stats(low_days),
    }
