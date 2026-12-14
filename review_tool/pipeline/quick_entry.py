"""D2: 一句话快速录入编排（预览→确认写 md 数据块，不绕过人工确认）。"""
from __future__ import annotations

import datetime
import os
import sys
from typing import Any

from ..core.llm_contract import merge_data_block_fields
from ..core.quick_entry import parse_quick_entry
from ..pipeline.keepstrong_sync import review_md_path
from ..pipeline.vision_intake import data_block_diff_lines, extract_data_block_body, write_data_block_fields

USAGE = "quick-entry TEXT [--date YYYY-MM-DD] [--md PATH] [--write]"


def preview_quick_entry(text: str, day: str, *, md_path: str | None = None) -> dict[str, Any]:
    parsed = parse_quick_entry(text)
    path = md_path or review_md_path(day)
    diff_lines: list[str] = []
    changed = False
    md_exists = os.path.isfile(path)
    if md_exists and parsed["fields"]:
        with open(path, encoding="utf-8") as f:
            original = f.read()
        before = extract_data_block_body(original)
        merged = merge_data_block_fields(original, parsed["fields"])
        after = extract_data_block_body(merged)
        diff_lines = data_block_diff_lines(before, after)
        changed = merged.replace("\r\n", "\n") != original.replace("\r\n", "\n")
    return {
        "day": day,
        "md_path": path,
        "md_exists": md_exists,
        "fields": parsed["fields"],
        "warnings": parsed["warnings"],
        "ambiguous": parsed["ambiguous"],
        "changed": changed,
        "diff_lines": diff_lines,
    }


def apply_quick_entry(text: str, day: str, *, md_path: str | None = None) -> dict[str, Any]:
    prev = preview_quick_entry(text, day, md_path=md_path)
    if not prev["md_exists"]:
        raise FileNotFoundError(f"找不到复盘 md：{prev['md_path']}")
    if not prev["fields"]:
        return {**prev, "written": False}
    w = write_data_block_fields(prev["md_path"], prev["fields"])
    return {**prev, "written": bool(w.get("written")), "changed": bool(w.get("changed"))}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {USAGE}")
        print("解析一句话复盘为结构化字段预览；加 --write 才写入当日 md 数据块。")
        return 0
    do_write = False
    day = datetime.date.today().isoformat()
    md_path: str | None = None
    parts: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--write":
            do_write = True
        elif a == "--date" and i + 1 < len(argv):
            day, i = argv[i + 1], i + 1
        elif a == "--md" and i + 1 < len(argv):
            md_path, i = argv[i + 1], i + 1
        else:
            parts.append(a)
        i += 1
    text = " ".join(parts).strip()
    if do_write:
        res = apply_quick_entry(text, day, md_path=md_path)
        print(f"[written={res['written']}] {res['md_path']} 字段={res['fields']}")
        return 0
    res = preview_quick_entry(text, day, md_path=md_path)
    print(f"[preview] day={res['day']} fields={res['fields']}")
    for w in res["warnings"]:
        print(f"  ! {w}")
    for ln in res["diff_lines"]:
        print(f"  {ln}")
    return 0
