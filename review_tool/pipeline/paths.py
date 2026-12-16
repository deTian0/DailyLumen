"""学习路径目录扫描：读 ``02-课程体系.md``、合并主题目录、脚手架。

依赖 core.curriculum（纯规则）+ 包根 config；禁止依赖 reports。
真实路径默认在 ``local/学习路径/``（gitignore）；测试一律用临时目录。
"""
from __future__ import annotations

import os
import shutil
from datetime import date
from typing import Any

from ..config import BASE_DIR, LEARNING_PATHS_DIR, LEARNING_TOPICS
from ..core.curriculum import (
    catalog_entry,
    parse_curriculum,
    progress,
    validate_curriculum,
)

CURRICULUM_FILENAME = "02-课程体系.md"
DEFAULT_TEMPLATES_DIR = os.path.join(BASE_DIR, "templates", "learning-path")


def _resolve_root(root: str | None) -> str:
    return root if root is not None else LEARNING_PATHS_DIR


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _curriculum_path(dirpath: str) -> str:
    return os.path.join(dirpath, CURRICULUM_FILENAME)


def load_paths(root: str | None = None) -> list[dict]:
    """扫描子目录中的 ``02-课程体系.md``；根不存在返回 ``[]``。"""
    base = _resolve_root(root)
    if not os.path.isdir(base):
        return []
    out: list[dict] = []
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    for name in names:
        dirpath = os.path.join(base, name)
        if not os.path.isdir(dirpath):
            continue
        cpath = _curriculum_path(dirpath)
        if not os.path.isfile(cpath):
            continue
        try:
            text = _read_text(cpath)
        except OSError:
            continue
        cur = parse_curriculum(text)
        meta = cur.get("meta") or {}
        key = str(meta.get("path") or "").strip() or name
        entry: dict[str, Any] = {
            "key": key,
            "dir": dirpath,
            "curriculum_path": cpath,
            "meta": meta,
            "modules": cur.get("modules") or [],
            "warnings": list(cur.get("warnings") or []),
            "progress": progress(cur),
            "curriculum": cur,
        }
        out.append(entry)
    return out


def load_path(key: str, root: str | None = None) -> dict | None:
    """按 path 主键或目录名取单条；找不到返回 None。"""
    needle = str(key or "").strip()
    if not needle:
        return None
    for item in load_paths(root):
        if item.get("key") == needle:
            return item
        dir_name = os.path.basename(item.get("dir") or "")
        if dir_name == needle:
            return item
    return None


def topic_catalog(root: str | None = None) -> list[dict]:
    """所有路径的 ``{key, label, aliases}`` 目录条目。"""
    out: list[dict] = []
    seen: set[str] = set()
    for item in load_paths(root):
        entry = catalog_entry(item.get("meta") or {})
        if entry is None:
            continue
        if entry["key"] in seen:
            continue
        seen.add(entry["key"])
        out.append(entry)
    return out


def merged_learning_topics(root: str | None = None) -> list[dict]:
    """合并静态 ``LEARNING_TOPICS`` 与路径目录；**静态优先**。

    同 key 或同 alias（大小写不敏感）时保留静态项，不覆盖。
    """
    static = list(LEARNING_TOPICS or [])
    reserved_keys: set[str] = set()
    reserved_aliases: set[str] = set()
    for t in static:
        k = str(t.get("key") or "").strip()
        if k:
            reserved_keys.add(k)
        for a in t.get("aliases") or []:
            s = str(a).strip().lower()
            if s:
                reserved_aliases.add(s)
        label = str(t.get("label") or "").strip().lower()
        if label:
            reserved_aliases.add(label)

    out = list(static)
    for entry in topic_catalog(root):
        key = entry["key"]
        if key in reserved_keys:
            continue
        aliases = [str(a).strip() for a in (entry.get("aliases") or []) if str(a).strip()]
        label = str(entry.get("label") or key).strip()
        conflict = False
        for a in aliases + ([label] if label else []):
            if a.lower() in reserved_aliases:
                conflict = True
                break
        if conflict:
            continue
        reserved_keys.add(key)
        for a in aliases:
            reserved_aliases.add(a.lower())
        if label:
            reserved_aliases.add(label.lower())
        out.append({"key": key, "label": label, "aliases": aliases})
    return out


KNOWLEDGE_MAP_FILENAME = "01-知识地图.md"
MATERIALS_FILENAME = "选材表.md"
WEEKLY_REVIEW_FILENAME = "周检.md"
DEFAULT_DOC_MAX_CHARS = 2400
DEFAULT_WEEKLY_SECTIONS = 3


def _truncate(text: str, max_chars: int) -> tuple[str, bool]:
    src = text or ""
    if max_chars <= 0 or len(src) <= max_chars:
        return src, False
    return src[:max_chars].rstrip() + "\n…（已截断）", True


def _last_markdown_sections(text: str, n: int) -> str:
    """取文末最多 n 个二级标题段（含标题行）；n≤0 返回全文。"""
    src = text or ""
    if n <= 0 or not src.strip():
        return src
    lines = src.splitlines(keepends=True)
    starts: list[int] = []
    for i, line in enumerate(lines):
        if line.startswith("## ") or line.startswith("##\t"):
            starts.append(i)
    if not starts:
        return src
    keep = starts[-n:]
    # preserve any prose before the first kept heading only if it is the doc start
    return "".join(lines[keep[0] :])


def load_path_docs(
    key: str,
    *,
    root: str | None = None,
    max_chars: int = DEFAULT_DOC_MAX_CHARS,
    weekly_sections: int = DEFAULT_WEEKLY_SECTIONS,
) -> dict | None:
    """只读加载知识地图 / 选材表 / 近期周检（截断）；路径不存在返回 None。"""
    item = load_path(key, root=root)
    if item is None:
        return None
    dirpath = item.get("dir") or ""
    meta = item.get("meta") or {}

    def _one(filename: str, *, last_sections: int | None = None) -> dict:
        path = os.path.join(dirpath, filename)
        present = os.path.isfile(path)
        text = ""
        truncated = False
        if present:
            try:
                raw = _read_text(path)
            except OSError:
                raw = ""
                present = False
            if last_sections is not None:
                raw = _last_markdown_sections(raw, last_sections)
            text, truncated = _truncate(raw, max_chars)
        return {
            "filename": filename,
            "present": present,
            "truncated": truncated,
            "text": text,
        }

    return {
        "key": item.get("key"),
        "label": meta.get("label") or item.get("key"),
        "dir": dirpath,
        "knowledge_map": _one(KNOWLEDGE_MAP_FILENAME),
        "materials": _one(MATERIALS_FILENAME),
        "weekly_reviews": _one(
            WEEKLY_REVIEW_FILENAME, last_sections=weekly_sections
        ),
    }


def scaffold_path(
    label: str,
    key: str,
    *,
    root: str | None = None,
    templates_dir: str | None = None,
    start: str | None = None,
) -> str:
    """从 ``templates/learning-path/`` 复制骨架并填 ``path``/``label``/``start``。

    目标目录已存在时抛 ``FileExistsError``，拒绝覆盖。
    返回新建主题目录的绝对路径。
    """
    label_s = str(label or "").strip()
    key_s = str(key or "").strip()
    if not label_s or not key_s:
        raise ValueError("label 与 key 均不能为空")
    base = _resolve_root(root)
    dest = os.path.join(base, key_s)
    if os.path.exists(dest):
        raise FileExistsError(dest)
    src = templates_dir if templates_dir is not None else DEFAULT_TEMPLATES_DIR
    if not os.path.isdir(src):
        raise FileNotFoundError(src)
    os.makedirs(base, exist_ok=True)
    shutil.copytree(src, dest)
    start_s = start or date.today().isoformat()
    # fill placeholders in copied tree
    for dirpath, _dirs, files in os.walk(dest):
        for fn in files:
            if not fn.endswith(".md"):
                continue
            path = os.path.join(dirpath, fn)
            try:
                text = _read_text(path)
            except OSError:
                continue
            new = (
                text.replace("{{path}}", key_s)
                .replace("{{label}}", label_s)
                .replace("{{start}}", start_s)
            )
            if new != text:
                with open(path, "wb") as f:
                    f.write(new.replace("\r\n", "\n").encode("utf-8"))
    # sanity: curriculum should parse
    cpath = _curriculum_path(dest)
    if os.path.isfile(cpath):
        cur = parse_curriculum(_read_text(cpath))
        # attach soft validation only; scaffold still succeeds
        _ = validate_curriculum(cur)
    return dest
