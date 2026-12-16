"""微信读书划线归档纯规则：选材表解析、摘录块格式化、幂等追加。

零 I/O：禁止 os / pathlib / sqlite3 / shutil / subprocess / glob。
坏输入尽量容错，不抛异常（调用方负责 I/O 与网络）。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

_MARKER_RE = re.compile(r"<!--\s*weread:([^\s>]+)\s*-->")
_BOOK_ID_RE = re.compile(
    r"(?:bookId[=:/]|/web/(?:reader|bookDetail)/?)([0-9A-Za-z_-]{6,})",
    re.I,
)
_BARE_ID_RE = re.compile(r"^[0-9A-Za-z_-]{6,}$")
_UNSAFE_FN = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_EMPTY_HINTS = frozenset(
    {
        "",
        "-",
        "—",
        "未查",
        "未核实",
        "无",
        "n/a",
        "na",
        "none",
        "待填",
        "（待填）",
        "(待填)",
    }
)


def _cell(raw: str | None) -> str:
    return (raw or "").strip().strip("`")


def _is_empty_hint(s: str) -> bool:
    t = _cell(s)
    return (not t) or t.casefold() in {x.casefold() for x in _EMPTY_HINTS}


def _table_col(key: str, cells: list[str], hmap: dict[str, int]) -> str:
    i = hmap.get(key)
    if i is None or i >= len(cells):
        return ""
    return _cell(cells[i])


def extract_book_id(*candidates: str | None) -> str | None:
    """从链接 / 微信读书列等候选中提取 bookId；无则 None。"""
    for raw in candidates:
        text = _cell(raw)
        if _is_empty_hint(text):
            continue
        m = _BOOK_ID_RE.search(text)
        if m:
            return m.group(1)
        # 纯 id（排除中文描述）
        if _BARE_ID_RE.match(text) and not any("一" <= ch <= "鿿" for ch in text):
            return text
    return None


def safe_title(title: str) -> str:
    """文件名安全化：去掉非法路径字符，压缩空白。"""
    text = _UNSAFE_FN.sub("_", (title or "").strip())
    text = re.sub(r"\s+", " ", text).strip(" ._")
    return text or "untitled"


def parse_material_table(text: str) -> list[dict]:
    """解析 ``选材表.md`` 表格行 → ``{module_id, role, title, weread_hint, link, book_id}``。

    期望表头含：模块 / 角色 / 材料 / … / 链接 / … / 微信读书 / …
    无表头或无材料列时返回 ``[]``。永不抛异常。
    """
    src = text or ""
    rows: list[dict] = []
    header_map: dict[str, int] | None = None

    def _norm_header(h: str) -> str:
        t = _cell(h).replace(" ", "").lower()
        t = t.replace("／", "/")
        return t

    for raw in src.splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        parts = [p.strip() for p in line.strip("|").split("|")]
        if not parts:
            continue
        # separator row
        if all(re.fullmatch(r":?-{3,}:?", p or "-") for p in parts):
            continue
        if header_map is None:
            norms = [_norm_header(p) for p in parts]
            # require 材料 or title-like
            idx = {}
            for i, n in enumerate(norms):
                if n in ("模块", "module", "module_id") or n.startswith("模块"):
                    idx["module_id"] = i
                elif n in ("角色", "role"):
                    idx["role"] = i
                elif n in ("材料", "书名", "title", "material") or "材料" in n:
                    idx["title"] = i
                elif n in ("链接", "link", "url") or n.startswith("链接"):
                    idx["link"] = i
                elif "微信读书" in n or n in ("weread", "weread_hint"):
                    idx["weread_hint"] = i
            if "title" not in idx:
                # not our table
                continue
            header_map = idx
            continue

        title = _table_col("title", parts, header_map)
        if _is_empty_hint(title):
            continue
        link = _table_col("link", parts, header_map)
        hint = _table_col("weread_hint", parts, header_map)
        rows.append(
            {
                "module_id": _table_col("module_id", parts, header_map),
                "role": _table_col("role", parts, header_map),
                "title": title,
                "weread_hint": hint,
                "link": link,
                "book_id": extract_book_id(hint, link),
            }
        )
    return rows


def _fmt_time(create_time: int | float | str | None) -> str | None:
    if create_time is None or create_time == "":
        return None
    try:
        ts = int(float(create_time))
    except (TypeError, ValueError):
        return str(create_time)
    # Heuristic: seconds vs ms
    if ts > 10_000_000_000:
        ts //= 1000
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return str(create_time)


def format_highlight_block(
    bookmark_id: str,
    mark_text: str,
    *,
    chapter: str | None = None,
    create_time: int | float | str | None = None,
) -> str:
    """格式化单条划线块，含幂等标记 ``<!-- weread:<id> -->``。"""
    bid = _cell(bookmark_id) or "unknown"
    body = (mark_text or "").strip() or "（空划线）"
    # quote each line
    quoted = "\n".join(f"> {ln}" if ln else ">" for ln in body.splitlines())
    lines = [f"<!-- weread:{bid} -->", quoted]
    meta_bits: list[str] = []
    ch = _cell(chapter)
    if ch:
        meta_bits.append(f"章节：{ch}")
    day = _fmt_time(create_time)
    if day:
        meta_bits.append(f"时间：{day}")
    if meta_bits:
        lines.append("")
        lines.append("- " + " · ".join(meta_bits))
    lines.append("")
    return "\n".join(lines)


def existing_weread_ids(text: str) -> set[str]:
    """扫描正文中已有的 ``<!-- weread:... -->`` 标记。"""
    return {m.group(1) for m in _MARKER_RE.finditer(text or "")}


def _find_section_span(
    lines: list[str], section_heading: str
) -> tuple[int, int] | None:
    """返回 ``(heading_idx, end_idx_exclusive)``；无则 None。

    ``end`` 为下一同级 ``## `` 标题行（不含），或 len(lines)。
    """
    want = (section_heading or "").strip()
    if not want:
        return None
    start = None
    for i, raw in enumerate(lines):
        if raw.strip() == want:
            start = i
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        s = lines[j].strip()
        if s.startswith("## ") or s == "##":
            end = j
            break
    return start, end


def append_highlights(
    text: str,
    blocks: list[str],
    *,
    section_heading: str = "## 微信读书摘录",
) -> tuple[str, dict]:
    """在 ``section_heading`` 段末幂等追加缺失划线块；缺段则在文末创建。

    **永不改动段前正文**。``blocks`` 应为已含 ``<!-- weread:id -->`` 的完整块。
    返回 ``(new_text, {added, skipped, section_created, ids_added})``。
    """
    src = text if text is not None else ""
    # Preserve whether original ended with newline when rewriting
    lines = src.splitlines()
    had_trailing_nl = src.endswith("\n") if src else True

    existing = existing_weread_ids(src)
    to_add: list[str] = []
    ids_added: list[str] = []
    skipped = 0
    for block in blocks or []:
        b = (block or "").strip("\n")
        if not b:
            skipped += 1
            continue
        ids = existing_weread_ids(b)
        if not ids:
            # no marker → still append once (caller responsibility)
            to_add.append(b)
            continue
        if ids & existing:
            skipped += 1
            continue
        to_add.append(b)
        for i in ids:
            ids_added.append(i)
            existing.add(i)

    info = {
        "added": len(to_add),
        "skipped": skipped,
        "section_created": False,
        "ids_added": ids_added,
    }
    if not to_add:
        return src, info

    span = _find_section_span(lines, section_heading)
    chunk = "\n\n".join(to_add)
    if span is None:
        info["section_created"] = True
        # ensure blank line before new section
        new_lines = list(lines)
        while new_lines and new_lines[-1] == "":
            new_lines.pop()
        if new_lines:
            new_lines.append("")
        new_lines.append(section_heading.strip())
        new_lines.append("")
        new_lines.extend(chunk.splitlines())
        new_lines.append("")
        out = "\n".join(new_lines)
        if had_trailing_nl or True:
            out = out if out.endswith("\n") else out + "\n"
        return out, info

    start, end = span
    # Insert before end (next ##), after existing section body
    head = lines[:end]
    tail = lines[end:]
    # trim trailing blanks inside section for clean join, then restore one blank
    while head and head[-1] == "":
        head.pop()
    head.append("")
    head.extend(chunk.splitlines())
    head.append("")
    new_lines = head + tail
    out = "\n".join(new_lines)
    if had_trailing_nl or out:
        out = out if out.endswith("\n") else out + "\n"
    return out, info
