"""通用 Health Connect / 健康类 CSV（可配置列映射）。

不硬编码个人设备列名：调用方传入 ``column_map``，或使用公开通用默认。
支持 UTF-8 BOM、中文表头、常见日期格式。
"""
from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path

from ...core.records import Record, SourceKind
from .registry import default_registry

# 通用公开列名 → Record.field（可被配置覆盖）
DEFAULT_CSV_COLUMN_MAP: dict[str, str] = {
    "date": "date",
    "Date": "date",
    "日期": "date",
    "start_time": "date",
    "Start time": "date",
    "sleep_h": "sleep_h",
    "Sleep duration (hours)": "sleep_h",
    "睡眠时长": "sleep_h",
    "睡眠时长(小时)": "sleep_h",
    "steps": "steps",
    "Steps": "steps",
    "步数": "steps",
    "phone_h": "phone_h",
    "Screen time (hours)": "phone_h",
    "屏幕使用时长": "phone_h",
    "heart_rate": "heart_rate",
    "Heart rate (avg)": "heart_rate",
    "平均心率": "heart_rate",
    "resting_hr": "resting_hr",
    "Resting heart rate": "resting_hr",
    "静息心率": "resting_hr",
}

_UNIT_HINTS: dict[str, str | None] = {
    "sleep_h": "h",
    "phone_h": "h",
    "steps": None,
    "heart_rate": "bpm",
    "resting_hr": "bpm",
}

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%d/%m/%Y",
    "%m/%d/%Y",
)


class HealthConnectCsvImporter:
    """通用 CSV：首行表头 + 列映射。"""

    name = "health_connect_csv"

    def __init__(self, column_map: Mapping[str, str] | None = None) -> None:
        self.column_map = dict(column_map or DEFAULT_CSV_COLUMN_MAP)

    def sniff(self, path: Path, head: bytes) -> bool:
        if path.suffix.lower() != ".csv":
            return False
        # 排除明显非文本
        if b"\x00" in head[:64]:
            return False
        text = _decode_head(head)
        first = text.splitlines()[0] if text.strip() else ""
        # 至少有一个可映射表头，或含逗号的表头行
        headers = next(csv.reader([first])) if first else []
        if any(h.strip() in self.column_map for h in headers):
            return True
        # 宽松：看起来像 CSV 且文件名提示健康导出
        name = path.name.lower()
        return "," in first and any(
            k in name for k in ("health", "connect", "fitness", "sleep", "steps", "导出")
        )

    def parse(self, path: Path) -> Iterable[Record]:
        raw = path.read_bytes()
        text = _decode_body(raw)
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValueError("CSV 无表头")
        # 规范化表头空白
        fieldnames = [((h or "").strip()) for h in reader.fieldnames]
        missing_date = not any(
            self.column_map.get(h) == "date" for h in fieldnames
        )
        if missing_date:
            raise ValueError("CSV 缺少日期列（请在 column_map 中配置 date）")

        out: list[Record] = []
        for i, row in enumerate(reader, start=2):
            # DictReader 键是原始 fieldnames；用 strip 后的映射
            norm = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            mapped: dict[str, str] = {}
            for col, val in norm.items():
                field = self.column_map.get(col)
                if field is None or val == "":
                    continue
                mapped[field] = val
            if "date" not in mapped:
                continue  # 空行
            day = _parse_date(mapped.pop("date"))
            if day is None:
                raise ValueError(f"第 {i} 行日期无法解析: {norm!r}")
            for field, val in mapped.items():
                num = _maybe_number(val)
                out.append(Record(
                    date=day,
                    field=field,
                    value=num if num is not None else val,
                    unit=_UNIT_HINTS.get(field),
                    source_kind=SourceKind.EXPORT_FILE,
                    source_name=path.name,
                    confidence=1.0,
                ))
        return out


def _decode_head(head: bytes) -> str:
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    for enc in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return head.decode(enc)
        except UnicodeDecodeError:
            continue
    return head.decode("utf-8", errors="replace")


def _decode_body(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _parse_date(text: str) -> str | None:
    s = text.strip()
    if not s:
        return None
    # 已是 ISO 日期前缀
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _maybe_number(text: str) -> float | int | None:
    t = text.replace(",", "").strip()
    try:
        if re.fullmatch(r"-?\d+", t):
            return int(t)
        return float(t)
    except ValueError:
        return None


def register(registry=None) -> HealthConnectCsvImporter:
    imp = HealthConnectCsvImporter()
    (registry or default_registry()).register(imp)
    return imp


try:
    register()
except ValueError:
    pass
