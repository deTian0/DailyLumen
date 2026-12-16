"""learning_cards / card_reviews 读写（SQL 仅在此）。

正文权威在 md；本仓库管复习状态。删卡 → ``archived=1``，保留 card_reviews。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from ..core.cards import RATINGS, apply_rating, initial_state

_CARD_COLS = (
    "card_key", "path_key", "unit_id", "question", "answer", "source_file",
    "stage", "due_date", "last_reviewed", "streak", "lapses", "archived",
    "updated_at",
)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _row_to_card(r: sqlite3.Row | tuple) -> dict[str, Any]:
    if isinstance(r, sqlite3.Row):
        return {k: r[k] for k in _CARD_COLS}
    return dict(zip(_CARD_COLS, r, strict=True))


def get_card(conn: sqlite3.Connection, card_key: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT " + ", ".join(_CARD_COLS) + " FROM learning_cards WHERE card_key=?",
        (card_key,),
    ).fetchone()
    return _row_to_card(row) if row is not None else None


def upsert_card(
    conn: sqlite3.Connection,
    card: dict[str, Any],
    *,
    as_of: str | None = None,
    preserve_review_state: bool = True,
) -> dict[str, Any]:
    """插入或更新卡片正文；默认可保留已有 stage/due/streak/lapses。

    新卡用 ``initial_state(as_of)``；已归档卡再次出现时解除 archived。
    """
    key = str(card.get("card_key") or "").strip()
    if not key:
        raise ValueError("learning_cards 需要 card_key")
    path_key = str(card.get("path_key") or "").strip()
    unit_id = str(card.get("unit_id") or "").strip()
    question = str(card.get("question") or "").strip()
    answer = str(card.get("answer") or "")
    source_file = str(card.get("source_file") or "")
    if not path_key or not unit_id or not question:
        raise ValueError("learning_cards 需要 path_key/unit_id/question")

    existing = get_card(conn, key)
    day = (as_of or datetime.now().strftime("%Y-%m-%d"))[:10]
    ts = _now()

    if existing is None:
        init = initial_state(as_of=day)
        stage = int(card.get("stage", init["stage"]))
        due_date = str(card.get("due_date") or init["due_date"])
        last_reviewed = card.get("last_reviewed", init["last_reviewed"])
        streak = int(card.get("streak", init["streak"]))
        lapses = int(card.get("lapses", init["lapses"]))
    elif preserve_review_state:
        stage = int(existing["stage"])
        due_date = str(existing["due_date"])
        last_reviewed = existing["last_reviewed"]
        streak = int(existing["streak"])
        lapses = int(existing["lapses"])
    else:
        stage = int(card.get("stage", existing["stage"]))
        due_date = str(card.get("due_date") or existing["due_date"])
        last_reviewed = card.get("last_reviewed", existing["last_reviewed"])
        streak = int(card.get("streak", existing["streak"]))
        lapses = int(card.get("lapses", existing["lapses"]))

    conn.execute(
        "INSERT INTO learning_cards("
        "card_key, path_key, unit_id, question, answer, source_file, "
        "stage, due_date, last_reviewed, streak, lapses, archived, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?) "
        "ON CONFLICT(card_key) DO UPDATE SET "
        "path_key=excluded.path_key, unit_id=excluded.unit_id, "
        "question=excluded.question, answer=excluded.answer, "
        "source_file=excluded.source_file, "
        "stage=excluded.stage, due_date=excluded.due_date, "
        "last_reviewed=excluded.last_reviewed, streak=excluded.streak, "
        "lapses=excluded.lapses, archived=0, updated_at=excluded.updated_at",
        (
            key, path_key, unit_id, question, answer, source_file,
            stage, due_date, last_reviewed, streak, lapses, ts,
        ),
    )
    got = get_card(conn, key)
    assert got is not None
    return got


def archive_missing(
    conn: sqlite3.Connection,
    path_key: str,
    present_keys: set[str],
) -> int:
    """将某路径下不在 ``present_keys`` 的未归档卡标为 archived；返回归档数。"""
    pk = str(path_key or "").strip()
    if not pk:
        return 0
    rows = conn.execute(
        "SELECT card_key FROM learning_cards "
        "WHERE path_key=? AND archived=0",
        (pk,),
    ).fetchall()
    n = 0
    ts = _now()
    for r in rows:
        key = r[0] if not isinstance(r, sqlite3.Row) else r["card_key"]
        if key in present_keys:
            continue
        conn.execute(
            "UPDATE learning_cards SET archived=1, updated_at=? WHERE card_key=?",
            (ts, key),
        )
        n += 1
    return n


def list_due(
    conn: sqlite3.Connection,
    *,
    path_key: str | None = None,
    as_of: str | None = None,
    include_archived: bool = False,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """到期（due_date ≤ as_of）且未归档的卡片，按 due_date、card_key 排序。"""
    day = (as_of or datetime.now().strftime("%Y-%m-%d"))[:10]
    sql = (
        "SELECT " + ", ".join(_CARD_COLS) + " FROM learning_cards "
        "WHERE due_date<=?"
    )
    params: list[Any] = [day]
    if not include_archived:
        sql += " AND archived=0"
    if path_key:
        sql += " AND path_key=?"
        params.append(str(path_key).strip())
    sql += " ORDER BY due_date ASC, card_key ASC"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(int(limit))
    rows = conn.execute(sql, params).fetchall()
    return [_row_to_card(r) for r in rows]


def count_due(
    conn: sqlite3.Connection,
    *,
    path_key: str | None = None,
    as_of: str | None = None,
) -> int:
    day = (as_of or datetime.now().strftime("%Y-%m-%d"))[:10]
    sql = "SELECT COUNT(*) FROM learning_cards WHERE due_date<=? AND archived=0"
    params: list[Any] = [day]
    if path_key:
        sql += " AND path_key=?"
        params.append(str(path_key).strip())
    return int(conn.execute(sql, params).fetchone()[0])


def list_by_path(
    conn: sqlite3.Connection,
    path_key: str,
    *,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    sql = "SELECT " + ", ".join(_CARD_COLS) + " FROM learning_cards WHERE path_key=?"
    params: list[Any] = [str(path_key).strip()]
    if not include_archived:
        sql += " AND archived=0"
    sql += " ORDER BY unit_id, card_key"
    return [_row_to_card(r) for r in conn.execute(sql, params).fetchall()]


def review_card(
    conn: sqlite3.Connection,
    card_key: str,
    rating: str,
    *,
    reviewed_on: str | None = None,
    reviewed_at: str | None = None,
) -> dict[str, Any]:
    """翻卡评分：更新 learning_cards 并写入 card_reviews。"""
    r = str(rating or "").strip()
    if r not in RATINGS:
        raise ValueError(f"非法 rating: {rating}（须为 会/模糊/不会）")
    card = get_card(conn, card_key)
    if card is None:
        raise ValueError(f"卡片不存在: {card_key}")
    if int(card.get("archived") or 0):
        raise ValueError(f"卡片已归档: {card_key}")

    day = (reviewed_on or datetime.now().strftime("%Y-%m-%d"))[:10]
    ts = reviewed_at or _now()
    outcome = apply_rating(card, r, reviewed_on=day)

    conn.execute(
        "UPDATE learning_cards SET stage=?, due_date=?, last_reviewed=?, "
        "streak=?, lapses=?, updated_at=? WHERE card_key=?",
        (
            outcome["stage"],
            outcome["due_date"],
            outcome["last_reviewed"],
            outcome["streak"],
            outcome["lapses"],
            ts,
            card_key,
        ),
    )
    cur = conn.execute(
        "INSERT INTO card_reviews"
        "(card_key, reviewed_at, rating, prev_stage, next_stage) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            card_key,
            ts,
            outcome["rating"],
            outcome["prev_stage"],
            outcome["next_stage"],
        ),
    )
    updated = get_card(conn, card_key)
    assert updated is not None
    assert cur.lastrowid is not None
    return {
        "card": updated,
        "review_id": int(cur.lastrowid),
        "rating": outcome["rating"],
        "prev_stage": outcome["prev_stage"],
        "next_stage": outcome["next_stage"],
        "reviewed_at": ts,
    }


def list_reviews(
    conn: sqlite3.Connection,
    card_key: str,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    sql = (
        "SELECT id, card_key, reviewed_at, rating, prev_stage, next_stage "
        "FROM card_reviews WHERE card_key=? ORDER BY id DESC"
    )
    params: list[Any] = [card_key]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(int(limit))
    keys = ("id", "card_key", "reviewed_at", "rating", "prev_stage", "next_stage")
    out: list[dict[str, Any]] = []
    for r in conn.execute(sql, params).fetchall():
        if isinstance(r, sqlite3.Row):
            out.append({k: r[k] for k in keys})
        else:
            out.append(dict(zip(keys, r, strict=True)))
    return out
