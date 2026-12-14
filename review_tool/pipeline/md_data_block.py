"""复盘 md ```data``` 块读写：读 / 合并 / 差异 / 写后回读校验。

从 ``vision_intake`` 抽出，供截图通道与导入通道共用。
⛔ 只动 md，不写库；写前调用方可自行做备份。
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any

from ..core.ai_draft import stamp_llm_pending
from ..core.llm_contract import CONTRACT_DATA_FIELDS, merge_data_block_fields

_DATA_BLOCK_RE = re.compile(r"(```data\s*\n)(.*?)(```)", re.S)


def extract_data_block_body(md_text: str) -> str:
    """取出 ```data``` 块正文；无则空串。"""
    m = _DATA_BLOCK_RE.search(md_text.replace("\r\n", "\n"))
    return m.group(2) if m else ""


def data_block_diff_lines(before_body: str, after_body: str) -> list[str]:
    """简单行级差异：列出将变化 / 新增的契约相关行（stdout 友好）。"""
    b_lines = {ln.strip() for ln in before_body.splitlines() if ln.strip()}
    a_lines = [ln for ln in after_body.splitlines() if ln.strip()]
    out: list[str] = []
    for ln in a_lines:
        s = ln.strip()
        if s not in b_lines and any(s.startswith(k) for k in CONTRACT_DATA_FIELDS):
            out.append(f"+ {s}")
        elif s not in b_lines:
            # 日期/星期等
            if s.startswith(("日期", "星期")):
                continue
            if ":" in s or "：" in s:
                out.append(f"+ {s}")
    # 被改值：同 key 不同值
    b_map: dict[str, str] = {}
    for ln in before_body.splitlines():
        for key in CONTRACT_DATA_FIELDS:
            if ln.strip().startswith(key):
                b_map[key] = ln.strip()
    for ln in after_body.splitlines():
        for key in CONTRACT_DATA_FIELDS:
            s = ln.strip()
            if s.startswith(key) and key in b_map and b_map[key] != s:
                if f"+ {s}" not in out:
                    out.append(f"~ {b_map[key]}  →  {s}")
    return out


def write_data_block_fields(path: str, fields: Mapping[str, Any]) -> dict[str, Any]:
    """字段合并进 md ```data``` 块 + 打「待人审」标记；写后回读校验。

    CLI ``llm-vision`` / ``llm-day --write`` 与 Web 读图写入共用
    （PRE-08：Web 不另写 ``open(..., "w")``）。⛔ 只动 md，不写库（规则 9/13）。
    返回 ``changed`` / ``written`` / ``before_block`` / ``after_block`` / ``diff_lines``。
    """
    if not os.path.isfile(path):
        raise FileNotFoundError(f"找不到复盘 md：{path}")
    with open(path, encoding="utf-8") as f:
        original = f.read()
    updated = stamp_llm_pending(merge_data_block_fields(original, fields))
    changed = updated.replace("\r\n", "\n") != original.replace("\r\n", "\n")
    out: dict[str, Any] = {
        "changed": changed,
        "written": False,
        "before_block": extract_data_block_body(original),
        "after_block": extract_data_block_body(updated),
    }
    out["diff_lines"] = data_block_diff_lines(out["before_block"], out["after_block"])
    if not changed:
        return out
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(updated)
    with open(path, encoding="utf-8") as f:
        got = f.read()
    if got.replace("\r\n", "\n") != updated.replace("\r\n", "\n"):
        raise OSError(f"写盘回读不一致: {path}")
    out["written"] = True
    return out


__all__ = [
    "data_block_diff_lines",
    "extract_data_block_body",
    "write_data_block_fields",
]
