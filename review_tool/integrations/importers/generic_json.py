"""通用 JSON 记录文件导入（可配置字段映射）。

接受：
- 单个 object：``{"date": "...", "sleep_h": 7, ...}``
- 列表：``[{...}, ...]``
- 包一层：``{"records": [...]}``

映射把输入键 → ``Record.field``；未映射键忽略。
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from ...core.records import Record, SourceKind
from .registry import default_registry

# 公开、通用的默认别名（不含个人设备专用列名）
DEFAULT_JSON_FIELD_MAP: dict[str, str] = {
    "date": "date",
    "日期": "date",
    "sleep_h": "sleep_h",
    "睡眠时长_h": "sleep_h",
    "sleep_hours": "sleep_h",
    "phone_h": "phone_h",
    "手机屏幕_h": "phone_h",
    "diet_kcal": "diet_kcal",
    "饮食热量_kcal": "diet_kcal",
    "calories": "diet_kcal",
    "steps": "steps",
    "步数": "steps",
    "weight_kg": "weight_kg",
    "体重_kg": "weight_kg",
}

_UNIT_HINTS: dict[str, str | None] = {
    "sleep_h": "h",
    "phone_h": "h",
    "diet_kcal": "kcal",
    "steps": None,
    "weight_kg": "kg",
}


class GenericJsonImporter:
    """``*.json`` 通用记录。"""

    name = "generic_json"

    def __init__(self, field_map: Mapping[str, str] | None = None) -> None:
        self.field_map = dict(field_map or DEFAULT_JSON_FIELD_MAP)

    def sniff(self, path: Path, head: bytes) -> bool:
        if path.suffix.lower() != ".json":
            return False
        s = head.lstrip(b"\xef\xbb\xbf \t\r\n")
        return s.startswith((b"{", b"["))

    def parse(self, path: Path) -> Iterable[Record]:
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError(f"JSON 解析失败: {e}") from e
        rows = _as_rows(data)
        out: list[Record] = []
        for i, row in enumerate(rows):
            if not isinstance(row, Mapping):
                raise ValueError(f"records[{i}] 须为 object")
            out.extend(self._row_to_records(row, source_name=path.name))
        return out

    def _row_to_records(self, row: Mapping[str, Any], *, source_name: str) -> list[Record]:
        mapped: dict[str, Any] = {}
        for k, v in row.items():
            key = str(k).strip()
            field = self.field_map.get(key) or self.field_map.get(key.lower())
            if field is None or v in (None, ""):
                continue
            mapped[field] = v
        day = mapped.pop("date", None)
        if day is None:
            raise ValueError(f"缺少 date/日期 字段: {source_name}")
        day_s = str(day).strip()[:10]
        recs: list[Record] = []
        for field, val in mapped.items():
            if field == "date":
                continue
            coerced: float | int | str
            if isinstance(val, bool):
                coerced = str(val)
            elif isinstance(val, (int, float)):
                coerced = val
            else:
                coerced = str(val).strip()
            recs.append(Record(
                date=day_s,
                field=field,
                value=coerced,
                unit=_UNIT_HINTS.get(field),
                source_kind=SourceKind.EXPORT_FILE,
                source_name=source_name,
                confidence=1.0,
            ))
        return recs


def _as_rows(data: Any) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, Mapping):
        if "records" in data and isinstance(data["records"], list):
            return list(data["records"])
        return [data]
    raise ValueError("JSON 根须为 object 或 array")


def register(registry=None) -> GenericJsonImporter:
    imp = GenericJsonImporter()
    (registry or default_registry()).register(imp)
    return imp


# 模块导入时登记到默认表
try:
    register()
except ValueError:
    pass  # 重复注册（热重载）
