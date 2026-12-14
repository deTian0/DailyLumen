"""B4: 复盘 Markdown ↔ SQLite 数据库差异检测（只读，不自动覆盖）。"""
from __future__ import annotations

import os
from typing import Any

from ..pipeline.ingest import iter_markdown
from ..pipeline.parse import parse_file

_COMPARE_FIELDS: tuple[str, ...] = (
    "sleep_h",
    "sleep_quality",
    "bedtime",
    "exercise_min",
    "diet_kcal",
    "phone_h",
    "deepwork_h",
    "learn_h",
    "life_h",
    "carbs_g",
    "fat_g",
    "protein_g",
    "meals_count",
    "training_day",
    "breakfast_on_time",
    "summary",
)

_FLOAT_FIELDS = frozenset({"sleep_h", "phone_h", "deepwork_h", "learn_h", "life_h"})


def _values_equal(field: str, md_val: Any, db_val: Any) -> bool:
    if md_val is None and db_val is None:
        return True
    if md_val is None or db_val is None:
        return False
    if field in _FLOAT_FIELDS:
        try:
            return abs(float(md_val) - float(db_val)) < 1e-3
        except (TypeError, ValueError):
            return False
    if field == "summary":
        return str(md_val).strip() == str(db_val).strip()
    return md_val == db_val


def detect_md_db_drift(
    conn,
    input_dir: str,
    *,
    limit: int = 30,
) -> list[dict[str, Any]]:
    """对比复盘 Markdown 与 SQLite ``daily_reviews`` 的结构化字段差异（只读）。

    仅检查已入库且存在对应 md 文件的日期；``limit > 0`` 时仅扫最近 ``limit`` 份文件。
    """
    if not input_dir or not os.path.isdir(input_dir):
        return []
    paths = iter_markdown(input_dir)
    if limit > 0 and len(paths) > limit:
        paths = paths[-limit:]

    rows_by_date = {
        str(r["date"]): dict(r)
        for r in conn.execute("SELECT * FROM daily_reviews").fetchall()
    }
    if not rows_by_date:
        return []

    drifts: list[dict[str, Any]] = []
    for path in paths:
        try:
            parsed = parse_file(path)
        except OSError:
            continue
        day = parsed.get("date")
        if not day or day not in rows_by_date:
            continue
        db_row = rows_by_date[day]
        diffs: list[dict[str, Any]] = []
        for field in _COMPARE_FIELDS:
            md_val = parsed.get(field)
            db_val = db_row.get(field)
            # 运动时长由描述折算/训练日补0时，md 原字段为空是合法的，不算漂移
            if field == "exercise_min" and md_val is None and db_row.get("exercise_src") in ("derived", "zero"):
                continue
            # 训练日未在 md 手填、由离线兜底推导时跳过空值假阳性
            if field == "training_day" and md_val is None and db_val is not None:
                continue
            if not _values_equal(field, md_val, db_val):
                diffs.append({"field": field, "md": md_val, "db": db_val})
        if diffs:
            drifts.append({
                "date": day,
                "path": path,
                "diffs": diffs,
                "fix_cmd": f"python -m review_tool ingest {path} --overwrite",
            })
    return drifts
