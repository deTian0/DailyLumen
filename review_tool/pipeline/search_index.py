"""重建 ``local/search.db``：扫描复盘 md + daily_reviews.summary。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config import GENERATED_DIR, LOCAL_DIR, SEARCH_DB_PATH
from ..storage import search_index as si
from ..storage.db import get_conn, open_search_db


def iter_weread_note_docs(notes_dir: str | None = None) -> list[dict[str, Any]]:
    """扫描 ``local/微信读书笔记/*.md``，作为 ``source_type='weread_note'`` 纳入检索。"""
    root = Path(notes_dir or (Path(LOCAL_DIR) / "微信读书笔记"))
    if not root.is_dir():
        return []
    docs: list[dict[str, Any]] = []
    for p in sorted(root.glob("*.md")):
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        title = next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), p.stem)
        docs.append({
            "date": "",
            "path": str(p),
            "source_type": "weread_note",
            "title": title,
            "body": text,
        })
    return docs


def iter_review_docs(
    *,
    reviews_dir: str | None = None,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    root = Path(reviews_dir or GENERATED_DIR)
    by_date: dict[str, dict[str, Any]] = {}
    if root.is_dir():
        for p in sorted(root.rglob("*.md")):
            # 跳过草稿
            if "草稿" in p.name or p.name.endswith("-草稿.md"):
                continue
            day = p.stem[:10]
            if len(day) == 10 and day[4] == "-" and day[7] == "-":
                try:
                    text = p.read_text(encoding="utf-8")
                except OSError:
                    continue
                title = next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), day)
                by_date[day] = {
                    "date": day,
                    "path": str(p),
                    "source_type": "review",
                    "title": title,
                    "body": text,
                }
    # 补 summary（无 md 时）
    try:
        conn = get_conn(db_path)
    except Exception:
        conn = None
    if conn is not None:
        try:
            for r in conn.execute(
                "SELECT date, summary, raw_path FROM daily_reviews "
                "WHERE summary IS NOT NULL AND summary != ''"
            ):
                day = str(r[0])
                if day in by_date:
                    by_date[day]["body"] = by_date[day]["body"] + "\n" + str(r[1])
                else:
                    by_date[day] = {
                        "date": day,
                        "path": str(r[2] or ""),
                        "source_type": "review",
                        "title": day,
                        "body": str(r[1]),
                    }
        finally:
            conn.close()
    return [by_date[k] for k in sorted(by_date)]


def rebuild_search_index(
    *,
    search_db_path: str | None = None,
    reviews_dir: str | None = None,
    notes_dir: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    review_docs = iter_review_docs(reviews_dir=reviews_dir, db_path=db_path)
    note_docs = iter_weread_note_docs(notes_dir=notes_dir)
    docs = [*review_docs, *note_docs]
    path = search_db_path or SEARCH_DB_PATH
    conn = open_search_db(path)
    try:
        si.clear_index(conn)
        n = si.upsert_docs(conn, docs)
        conn.commit()
        return {
            "path": path,
            "docs": n,
            "reviews": len(review_docs),
            "weread_notes": len(note_docs),
        }
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    import sys

    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print("用法: python -m review_tool search --rebuild")
        print("      python -m review_tool search <关键词> [--from YYYY-MM-DD] [--to YYYY-MM-DD]")
        return 0
    if argv and argv[0] == "--rebuild":
        info = rebuild_search_index()
        print(f"已重建检索库: {info['path']} · {info['docs']} 篇")
        return 0
    print("查询请用: python -m review_tool search <关键词>", file=sys.stderr)
    print("本模块仅负责 --rebuild；CLI 路由指向 reports.search。", file=sys.stderr)
    return 2
