"""卡片翻卡写操作（LP-N2）。仅 ``serve --enable-write`` 时可用。"""
from __future__ import annotations

from typing import Any

from ..queries import QueryError


def review_card(
    card_key: str,
    rating: str,
    *,
    db_path: str | None = None,
    reviewed_on: str | None = None,
) -> dict[str, Any]:
    """对 ``card_key`` 写入一次评分；卡不存在 → 404。"""
    from ...storage import cards_repo
    from ...storage.db import open_db

    key = str(card_key or "").strip()
    if not key:
        raise QueryError(400, "bad_request", "card_key 不能为空")
    try:
        with open_db(db_path) as conn:
            out = cards_repo.review_card(
                conn, key, rating, reviewed_on=reviewed_on
            )
            conn.commit()
    except ValueError as e:
        msg = str(e)
        if "不存在" in msg:
            raise QueryError(404, "not_found", msg) from e
        if "归档" in msg:
            raise QueryError(409, "archived", msg) from e
        raise QueryError(400, "bad_request", msg) from e
    return {
        "ok": True,
        "card_key": key,
        "rating": out["rating"],
        "prev_stage": out["prev_stage"],
        "next_stage": out["next_stage"],
        "reviewed_at": out["reviewed_at"],
        "review_id": out["review_id"],
        "card": out["card"],
    }
