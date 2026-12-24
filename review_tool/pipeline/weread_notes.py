"""A5 · 微信读书全量笔记导出（幂等输出到 ``local/微信读书笔记/<书名>.md``）。

用法:
    python -m review_tool weread-notes --export [--out local/微信读书笔记] [--delay 0.15]
"""
from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from typing import Any

from ..config import LOCAL_DIR
from ..core.weread_archive import (
    append_highlights,
    format_highlight_block,
    safe_title,
)
from ..integrations.weread import CredError, WeReadError, client_from_settings
from .weread_archive import SECTION_HEADING, _chapter_map, _iter_all_notebooks, _read_text, _write_text

DEFAULT_NOTES_DIR = os.path.join(LOCAL_DIR, "微信读书笔记")


def _new_book_header(title: str, *, book_id: str, author: str = "") -> str:
    lines = [
        f"# {title}",
        "",
        f"> 微信读书全量笔记导出 · bookId: `{book_id}`" + (f" · 作者：{author}" if author else ""),
        "",
        SECTION_HEADING,
        "",
    ]
    return "\n".join(lines)


def export_all_weread_notes(
    *,
    out_dir: str | None = None,
    client: Any | None = None,
    delay_s: float = 0.15,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """拉取全部笔记本并逐本幂等导出划线到 ``<out_dir>/<书名>.md``。"""
    target_dir = out_dir or DEFAULT_NOTES_DIR
    os.makedirs(target_dir, exist_ok=True)
    out: dict[str, Any] = {
        "ok": True,
        "soft_fail": False,
        "out_dir": target_dir,
        "books_total": 0,
        "books_exported": 0,
        "notes_added": 0,
        "books": [],
        "message": "",
    }
    try:
        cli = client if client is not None else client_from_settings()
        nb_payload = _iter_all_notebooks(cli)
    except (CredError, WeReadError) as e:
        out["soft_fail"] = True
        out["message"] = f"微信读书不可用（soft-fail）: {e}"
        return out
    except Exception as e:  # noqa: BLE001
        out["soft_fail"] = True
        out["message"] = f"微信读书异常（soft-fail）: {e}"
        return out

    books = list(nb_payload.get("books") or [])
    out["books_total"] = len(books)

    for idx, item in enumerate(books):
        if not isinstance(item, dict):
            continue
        book = item.get("book") if isinstance(item.get("book"), dict) else item
        title = str((book or {}).get("title") or "").strip()
        author = str((book or {}).get("author") or "").strip()
        book_id = str(item.get("bookId") or (book or {}).get("bookId") or "").strip()
        if not book_id or not title:
            continue

        if idx > 0 and delay_s > 0:
            sleep_fn(delay_s)

        try:
            bl = cli.bookmarklist(book_id)
        except Exception as e:  # noqa: BLE001
            out["books"].append({
                "title": title,
                "book_id": book_id,
                "skipped": True,
                "reason": str(e),
                "added": 0,
            })
            continue

        chapters = _chapter_map(bl if isinstance(bl, dict) else {})
        updated = list((bl or {}).get("updated") or [])
        blocks: list[str] = []
        for bm in updated:
            if not isinstance(bm, dict):
                continue
            bid = str(bm.get("bookmarkId") or "").strip()
            mark = str(bm.get("markText") or "")
            if not bid or not mark:
                continue
            ch_uid = bm.get("chapterUid")
            chapter = chapters.get(ch_uid) if ch_uid is not None else None
            if chapter is None and ch_uid is not None:
                try:
                    chapter = chapters.get(int(ch_uid))
                except (TypeError, ValueError):
                    chapter = None
            blocks.append(
                format_highlight_block(
                    bid,
                    mark,
                    chapter=chapter,
                    create_time=bm.get("createTime"),
                )
            )

        if not blocks:
            out["books"].append({
                "title": title,
                "book_id": book_id,
                "skipped": True,
                "reason": "无划线",
                "added": 0,
            })
            continue

        dest = os.path.join(target_dir, f"{safe_title(title)}.md")
        current = _read_text(dest) if os.path.isfile(dest) else _new_book_header(
            title, book_id=book_id, author=author
        )
        new_text, info = append_highlights(current, blocks, section_heading=SECTION_HEADING)
        added = int(info.get("added") or 0)
        if added > 0 or not os.path.isfile(dest):
            _write_text(dest, new_text)
        out["books_exported"] += 1
        out["notes_added"] += added
        out["books"].append({
            "title": title,
            "book_id": book_id,
            "file": dest,
            "added": added,
            "skipped_existing": int(info.get("skipped") or 0),
        })

    out["message"] = (
        f"导出完成：书目 {out['books_exported']}/{out['books_total']} 本，"
        f"新增划线 {out['notes_added']} 条 → {target_dir}"
    )
    return out


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or any(a in ("-h", "--help") for a in argv):
        print("用法: python -m review_tool weread-notes --export [--out DIR] [--delay 0.15] [--json]")
        return 0
    if "--export" not in argv:
        print("请指定 --export 以导出全量微信读书笔记。", file=sys.stderr)
        return 2
    out_dir: str | None = None
    delay_s = 0.15
    as_json = "--json" in argv
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--out" and i + 1 < len(argv):
            out_dir = argv[i + 1]
            i += 1
        elif a == "--delay" and i + 1 < len(argv):
            delay_s = float(argv[i + 1])
            i += 1
        i += 1

    res = export_all_weread_notes(out_dir=out_dir, delay_s=delay_s)
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(res["message"])
    return 0
