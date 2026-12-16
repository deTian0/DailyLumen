"""微信读书划线 → 学习路径笔记幂等归档（LP-N3）。

默认 dry-run；``apply=True`` 时先备份再追加。鉴权/网络失败 soft-fail
（结构含 ``soft_fail=True``，CLI 仍以 rc=0 提示）。
绝不覆写手写段落——仅追加缺失 ``<!-- weread:<id> -->`` 块。
"""
from __future__ import annotations

import datetime as _dt
import os
import shutil
from typing import Any

from ..core.weread_archive import (
    append_highlights,
    existing_weread_ids,
    format_highlight_block,
    parse_material_table,
    safe_title,
)
from ..integrations.weread import CredError, WeReadError, client_from_settings
from .paths import load_path

MATERIAL_FILENAME = "选材表.md"
NOTES_DIRNAME = "笔记"
ARCHIVE_PREFIX = "微信读书摘录-"
SECTION_HEADING = "## 微信读书摘录"


def _backup_file(path: str, backup_dir: str | None) -> str:
    from ..config import LOCAL_DIR

    d = backup_dir or os.path.join(LOCAL_DIR, "backups", "weread")
    os.makedirs(d, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.basename(path)
    dst = os.path.join(d, f"{stamp}-{base}")
    shutil.copy2(path, dst)
    return dst


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(text.replace("\r\n", "\n").encode("utf-8"))


def _chapter_map(payload: dict) -> dict[Any, str]:
    out: dict[Any, str] = {}
    for ch in payload.get("chapters") or []:
        if not isinstance(ch, dict):
            continue
        uid = ch.get("chapterUid")
        title = (ch.get("title") or "").strip()
        if uid is not None and title:
            out[uid] = title
            try:
                out[int(uid)] = title
            except (TypeError, ValueError):
                pass
    return out


def _notebook_title_index(notebooks_payload: dict) -> dict[str, str]:
    """title.casefold() → bookId。"""
    idx: dict[str, str] = {}
    for item in notebooks_payload.get("books") or []:
        if not isinstance(item, dict):
            continue
        book = item.get("book") if isinstance(item.get("book"), dict) else item
        title = str((book or {}).get("title") or "").strip()
        bid = str(item.get("bookId") or (book or {}).get("bookId") or "").strip()
        if title and bid:
            idx[title.casefold()] = bid
    return idx


def _iter_all_notebooks(client: Any, *, page_size: int = 100) -> dict:
    """分页拉取 notebooks，合并 books；返回合成 payload。"""
    books: list = []
    last_sort = None
    total_note = 0
    total_book = 0
    while True:
        page = client.notebooks(count=page_size, last_sort=last_sort)
        chunk = list(page.get("books") or [])
        books.extend(chunk)
        total_note = int(page.get("totalNoteCount") or total_note or 0)
        total_book = int(page.get("totalBookCount") or total_book or 0)
        has_more = page.get("hasMore") in (1, "1", True)
        if not has_more or not chunk:
            break
        sort_val = chunk[-1].get("sort") if isinstance(chunk[-1], dict) else None
        if sort_val is None:
            break
        try:
            last_sort = int(sort_val)
        except (TypeError, ValueError):
            break
    return {
        "books": books,
        "totalBookCount": total_book or len(books),
        "totalNoteCount": total_note,
        "hasMore": 0,
    }


def _archive_path(path_dir: str, title: str) -> str:
    notes = os.path.join(path_dir, NOTES_DIRNAME)
    return os.path.join(notes, f"{ARCHIVE_PREFIX}{safe_title(title)}.md")


def _new_file_header(title: str, *, book_id: str | None = None) -> str:
    lines = [
        f"# 微信读书摘录 · {title}",
        "",
        "> 由 `path sync-weread` 幂等追加；手写内容请写在本段之外或本文件其他位置。",
        "",
    ]
    if book_id:
        lines.append(f"- bookId: `{book_id}`")
        lines.append("")
    lines.append(SECTION_HEADING)
    lines.append("")
    return "\n".join(lines)


def sync_path_weread(
    key: str,
    *,
    apply: bool = False,
    root: str | None = None,
    client: Any | None = None,
    backup_dir: str | None = None,
) -> dict[str, Any]:
    """同步一条学习路径的选材表书籍划线。

    ``client`` 可注入（测试）；缺省 ``client_from_settings()``。
    """
    needle = str(key or "").strip()
    out: dict[str, Any] = {
        "ok": True,
        "key": needle,
        "apply": bool(apply),
        "soft_fail": False,
        "message": "",
        "books": [],
        "new_total": 0,
        "written": False,
    }
    if not needle:
        out["ok"] = False
        out["message"] = "path key 不能为空"
        return out

    item = load_path(needle, root=root)
    if item is None:
        out["ok"] = False
        out["message"] = f"未找到路径: {needle}"
        return out

    path_dir = item.get("dir") or ""
    out["key"] = item.get("key") or needle
    out["dir"] = path_dir
    material_path = os.path.join(path_dir, MATERIAL_FILENAME)
    if not os.path.isfile(material_path):
        out["ok"] = False
        out["message"] = f"缺少选材表: {MATERIAL_FILENAME}"
        return out

    try:
        materials = parse_material_table(_read_text(material_path))
    except OSError as e:
        out["ok"] = False
        out["message"] = f"读取选材表失败: {e}"
        return out

    # de-dupe by title.casefold keeping first
    seen_titles: set[str] = set()
    books_plan: list[dict] = []
    for row in materials:
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        fold = title.casefold()
        if fold in seen_titles:
            continue
        seen_titles.add(fold)
        books_plan.append(row)

    if not books_plan:
        out["message"] = "选材表无可用书目"
        return out

    try:
        cli = client if client is not None else client_from_settings()
        nb_payload = _iter_all_notebooks(cli)
        title_idx = _notebook_title_index(nb_payload)
    except (CredError, WeReadError) as e:
        out["soft_fail"] = True
        out["message"] = f"微信读书不可用（soft-fail）: {e}"
        return out
    except Exception as e:  # noqa: BLE001 — soft-fail any network/auth surprise
        out["soft_fail"] = True
        out["message"] = f"微信读书异常（soft-fail）: {e}"
        return out

    new_total = 0
    any_written = False
    book_results: list[dict] = []

    for row in books_plan:
        title = str(row["title"]).strip()
        book_id = str(row.get("book_id") or "").strip() or None
        resolved_via = "material" if book_id else None
        if not book_id:
            book_id = title_idx.get(title.casefold())
            if book_id:
                resolved_via = "notebooks"

        entry: dict[str, Any] = {
            "title": title,
            "module_id": row.get("module_id") or "",
            "role": row.get("role") or "",
            "book_id": book_id,
            "resolved_via": resolved_via,
            "skipped": False,
            "skip_reason": "",
            "new": 0,
            "skipped_existing": 0,
            "file": None,
            "backup": None,
            "written": False,
        }

        if not book_id:
            entry["skipped"] = True
            entry["skip_reason"] = "notebooks 未匹配书名"
            book_results.append(entry)
            continue

        try:
            bl = cli.bookmarklist(book_id)
        except (CredError, WeReadError) as e:
            entry["skipped"] = True
            entry["skip_reason"] = f"划线拉取失败: {e}"
            book_results.append(entry)
            continue
        except Exception as e:  # noqa: BLE001
            entry["skipped"] = True
            entry["skip_reason"] = f"划线拉取异常: {e}"
            book_results.append(entry)
            continue

        chapters = _chapter_map(bl if isinstance(bl, dict) else {})
        updated = list((bl or {}).get("updated") or [])
        blocks: list[str] = []
        for bm in updated:
            if not isinstance(bm, dict):
                continue
            bid = str(bm.get("bookmarkId") or "").strip()
            mark = bm.get("markText") or ""
            if not bid:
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
                    str(mark),
                    chapter=chapter,
                    create_time=bm.get("createTime"),
                )
            )

        dest = _archive_path(path_dir, title)
        entry["file"] = dest
        if os.path.isfile(dest):
            try:
                current = _read_text(dest)
            except OSError as e:
                entry["skipped"] = True
                entry["skip_reason"] = f"读取摘录文件失败: {e}"
                book_results.append(entry)
                continue
            created_file = False
        else:
            current = _new_file_header(title, book_id=book_id)
            created_file = True

        before_ids = existing_weread_ids(current)
        new_text, info = append_highlights(
            current, blocks, section_heading=SECTION_HEADING
        )
        added = int(info.get("added") or 0)
        entry["new"] = added
        entry["skipped_existing"] = int(info.get("skipped") or 0)
        entry["ids_added"] = list(info.get("ids_added") or [])
        entry["file_created"] = created_file
        entry["existing_count"] = len(before_ids)
        new_total += added

        if apply and added > 0:
            try:
                if not created_file and os.path.isfile(dest):
                    # 段前正文必须仍是 new_text 前缀（append_highlights 契约）
                    prefix = current.rstrip("\n")
                    if prefix and not new_text.startswith(prefix):
                        entry["skipped"] = True
                        entry["skip_reason"] = "安全中止：追加后段前正文发生变化"
                        book_results.append(entry)
                        continue
                    entry["backup"] = _backup_file(dest, backup_dir)
                _write_text(dest, new_text)
                entry["written"] = True
                any_written = True
            except OSError as e:
                entry["skipped"] = True
                entry["skip_reason"] = f"写入失败: {e}"

        book_results.append(entry)

    out["books"] = book_results
    out["new_total"] = new_total
    out["written"] = any_written
    if not out["message"]:
        mode = "已写入" if (apply and any_written) else ("dry-run" if not apply else "无变更")
        out["message"] = f"{mode} · 新增划线 {new_total} 条 · 书目 {len(book_results)}"
    return out
