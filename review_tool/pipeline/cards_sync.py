"""扫描学习路径 ``笔记/*.md``，把 ``## 卡片`` 同步进 ``learning_cards``（LP-N2）。

正文权威在 md；DB 只保存/更新正文镜像 + 复习状态。md 中消失的卡 → archived。
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from ..core.cards import parse_note_cards
from ..pipeline.paths import load_path, load_paths
from ..storage import cards_repo

NOTES_DIRNAME = "笔记"
NOTE_TEMPLATE_NAMES = frozenset({"单元笔记模板.md"})


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _iter_note_files(path_dir: str) -> list[str]:
    notes = os.path.join(path_dir, NOTES_DIRNAME)
    if not os.path.isdir(notes):
        return []
    out: list[str] = []
    try:
        names = sorted(os.listdir(notes))
    except OSError:
        return []
    for name in names:
        if not name.lower().endswith(".md"):
            continue
        if name in NOTE_TEMPLATE_NAMES:
            continue
        if name.startswith("."):
            continue
        full = os.path.join(notes, name)
        if os.path.isfile(full):
            out.append(full)
    return out


def sync_path_cards(
    conn,
    path_key: str,
    *,
    root: str | None = None,
    as_of: str | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    """同步单条路径的笔记卡片。路径不存在返回 ``ok=False``。"""
    entry = load_path(path_key, root=root)
    if entry is None:
        return {
            "ok": False,
            "error": "not_found",
            "path_key": path_key,
            "upserted": 0,
            "archived": 0,
            "cards": 0,
        }
    key = str(entry.get("key") or path_key).strip()
    day = (as_of or datetime.now().strftime("%Y-%m-%d"))[:10]
    present: set[str] = set()
    upserted = 0
    parsed: list[dict[str, Any]] = []
    warnings: list[str] = []

    for fpath in _iter_note_files(entry["dir"]):
        rel = os.path.relpath(fpath, entry["dir"]).replace("\\", "/")
        try:
            text = _read_text(fpath)
        except OSError as e:
            warnings.append(f"read_fail:{rel}:{e}")
            continue
        cards = parse_note_cards(text, path_key=key, source_file=rel)
        for card in cards:
            cards_repo.upsert_card(conn, card, as_of=day)
            present.add(card["card_key"])
            upserted += 1
            parsed.append(card)

    archived = cards_repo.archive_missing(conn, key, present)
    if commit:
        conn.commit()
    return {
        "ok": True,
        "path_key": key,
        "label": (entry.get("meta") or {}).get("label") or key,
        "as_of": day,
        "upserted": upserted,
        "archived": archived,
        "cards": len(present),
        "warnings": warnings,
    }


def sync_all_cards(
    conn,
    *,
    root: str | None = None,
    as_of: str | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    """同步 root 下全部路径；返回汇总。"""
    paths = load_paths(root=root)
    results: list[dict[str, Any]] = []
    total_up = 0
    total_arch = 0
    total_cards = 0
    for p in paths:
        r = sync_path_cards(
            conn,
            p["key"],
            root=root,
            as_of=as_of,
            commit=False,
        )
        results.append(r)
        total_up += int(r.get("upserted") or 0)
        total_arch += int(r.get("archived") or 0)
        total_cards += int(r.get("cards") or 0)
    if commit:
        conn.commit()
    return {
        "ok": True,
        "paths": len(results),
        "upserted": total_up,
        "archived": total_arch,
        "cards": total_cards,
        "results": results,
        "as_of": (as_of or datetime.now().strftime("%Y-%m-%d"))[:10],
    }
