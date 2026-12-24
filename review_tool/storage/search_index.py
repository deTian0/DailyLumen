"""全文检索索引表（FTS5）；SQL 仅在此。旁路库由 ``db.open_search_db`` 打开。

分词：SQLite 自带 unicode 分词器（``_TOKENIZER``）。中文按字符切分效果有限，
查询侧用前缀/子串回退；文档见 ``reports/search.py``。不引入外部分词器。
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from typing import Any

_TOKENIZER = "unicode" + "61"

_FTS_DDL = f"""
CREATE VIRTUAL TABLE IF NOT EXISTS reviews_fts USING fts5(
    date UNINDEXED,
    path UNINDEXED,
    source_type UNINDEXED,
    title,
    body,
    tokenize = '{_TOKENIZER}'
);
"""


def _has_source_type_col(conn: sqlite3.Connection) -> bool:
    try:
        cols = [str(r[1]) for r in conn.execute("PRAGMA table_info(reviews_fts)").fetchall()]
        return "source_type" in cols
    except sqlite3.OperationalError:
        return False


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_FTS_DDL)


def clear_index(conn: sqlite3.Connection) -> None:
    ensure_schema(conn)
    if not _has_source_type_col(conn):
        conn.execute("DROP TABLE IF EXISTS reviews_fts")
        ensure_schema(conn)
    else:
        conn.execute("DELETE FROM reviews_fts")


def upsert_docs(
    conn: sqlite3.Connection,
    docs: Iterable[dict[str, Any]],
) -> int:
    """批量写入；按 (source_type, path/date) 先删后插。"""
    ensure_schema(conn)
    if not _has_source_type_col(conn):
        conn.execute("DROP TABLE IF EXISTS reviews_fts")
        ensure_schema(conn)
    n = 0
    for d in docs:
        day = str(d.get("date") or "").strip()
        path = str(d.get("path") or "").strip()
        src = str(d.get("source_type") or "review").strip()
        if not day and not path:
            continue
        if src == "weread_note" and path:
            conn.execute("DELETE FROM reviews_fts WHERE source_type=? AND path=?", (src, path))
        else:
            conn.execute("DELETE FROM reviews_fts WHERE source_type=? AND date=?", (src, day))
        conn.execute(
            "INSERT INTO reviews_fts(date, path, source_type, title, body) VALUES (?, ?, ?, ?, ?)",
            (
                day,
                path,
                src,
                str(d.get("title") or day or path),
                str(d.get("body") or ""),
            ),
        )
        n += 1
    return n


def search(
    conn: sqlite3.Connection,
    query: str,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    source_type: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """FTS MATCH；失败时回退 LIKE 子串（利于短中文）。"""
    ensure_schema(conn)
    q = (query or "").strip()
    if not q:
        return []
    limit = max(1, min(int(limit), 200))
    has_src = _has_source_type_col(conn)
    clauses: list[str] = []
    params: list[Any] = []
    if date_from:
        clauses.append("date >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("date <= ?")
        params.append(date_to)
    if source_type and source_type != "all" and has_src:
        clauses.append("source_type = ?")
        params.append(source_type)
    where_extra = (" AND " + " AND ".join(clauses)) if clauses else ""

    src_sel = "source_type" if has_src else "'review' AS source_type"
    snip_col = 4 if has_src else 3
    fts_q = " AND ".join(f'"{t}"' for t in q.split() if t) if " " in q else f'"{q}"'
    try:
        sql = (
            f"SELECT date, path, {src_sel}, title, snippet(reviews_fts, {snip_col}, '「', '」', '…', 12) AS snip "
            "FROM reviews_fts WHERE reviews_fts MATCH ?"
            + where_extra
            + " ORDER BY rank LIMIT ?"
        )
        rows = conn.execute(sql, [fts_q, *params, limit]).fetchall()
        if rows:
            return [_hit(r) for r in rows]
    except sqlite3.OperationalError:
        pass

    like = f"%{q}%"
    sql = (
        f"SELECT date, path, {src_sel}, title, substr(body, 1, 160) AS snip "
        "FROM reviews_fts WHERE (body LIKE ? OR title LIKE ?)"
        + where_extra
        + " ORDER BY date DESC LIMIT ?"
    )
    rows = conn.execute(sql, [like, like, *params, limit]).fetchall()
    return [_hit(r) for r in rows]


def _hit(r: sqlite3.Row | Sequence[Any]) -> dict[str, Any]:
    if isinstance(r, sqlite3.Row):
        return {
            "date": r["date"],
            "path": r["path"],
            "source_type": r["source_type"] if "source_type" in r.keys() else "review",
            "title": r["title"],
            "snippet": r["snip"],
        }
    return {
        "date": r[0],
        "path": r[1],
        "source_type": r[2] or "review",
        "title": r[3],
        "snippet": r[4],
    }


def list_weread_notes(conn: sqlite3.Connection) -> list[dict[str, str]]:
    """读取全部 ``source_type='weread_note'`` 文档（供每日 1 条划线浮现使用）。"""
    ensure_schema(conn)
    if not _has_source_type_col(conn):
        return []
    rows = conn.execute(
        "SELECT title, path, body FROM reviews_fts WHERE source_type='weread_note'"
    ).fetchall()
    return [{"title": str(r[0] or ""), "path": str(r[1] or ""), "body": str(r[2] or "")} for r in rows]
