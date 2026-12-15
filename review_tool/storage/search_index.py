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
    title,
    body,
    tokenize = '{_TOKENIZER}'
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_FTS_DDL)


def clear_index(conn: sqlite3.Connection) -> None:
    ensure_schema(conn)
    conn.execute("DELETE FROM reviews_fts")


def upsert_docs(
    conn: sqlite3.Connection,
    docs: Iterable[dict[str, Any]],
) -> int:
    """批量写入；同 date 先删后插。"""
    ensure_schema(conn)
    n = 0
    for d in docs:
        day = str(d.get("date") or "").strip()
        if not day:
            continue
        conn.execute("DELETE FROM reviews_fts WHERE date=?", (day,))
        conn.execute(
            "INSERT INTO reviews_fts(date, path, title, body) VALUES (?, ?, ?, ?)",
            (
                day,
                str(d.get("path") or ""),
                str(d.get("title") or day),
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
    limit: int = 50,
) -> list[dict[str, Any]]:
    """FTS MATCH；失败时回退 LIKE 子串（利于短中文）。"""
    ensure_schema(conn)
    q = (query or "").strip()
    if not q:
        return []
    limit = max(1, min(int(limit), 200))
    clauses: list[str] = []
    params: list[Any] = []
    if date_from:
        clauses.append("date >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("date <= ?")
        params.append(date_to)
    where_extra = (" AND " + " AND ".join(clauses)) if clauses else ""

    fts_q = " AND ".join(f'"{t}"' for t in q.split() if t) if " " in q else f'"{q}"'
    try:
        sql = (
            "SELECT date, path, title, snippet(reviews_fts, 3, '「', '」', '…', 12) AS snip "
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
        "SELECT date, path, title, substr(body, 1, 160) AS snip "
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
            "title": r["title"],
            "snippet": r["snip"],
        }
    return {"date": r[0], "path": r[1], "title": r[2], "snippet": r[3]}
