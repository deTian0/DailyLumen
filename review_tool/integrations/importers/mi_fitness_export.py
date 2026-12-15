"""小米运动 / Zepp Life 类导出 CSV（可配置列映射）。

**待真实导出包校验**：默认 ``column_map`` 仅收录公开资料常见的通用表头
（日期 / 步数 / 睡眠时长 / 心率等），**不**内置个人设备私有列名。
获得脱敏样例后，再补正式映射与夹具，勿在本模块硬编码用户私有表头。

调用方可传入自定义 ``column_map`` 覆盖默认。支持 UTF-8 BOM、中文表头、
常见日期格式；亦可 sniff 文件名中的 mi / xiaomi / zepp / 小米运动 等提示。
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

# 公开资料可确认的通用表头 → Record.field（可被配置覆盖）
# 真实 Mi Fitness / Zepp 导出包列名需脱敏样例后再定稿。
DEFAULT_MI_COLUMN_MAP: dict[str, str] = {
    "date": "date",
    "Date": "date",
    "日期": "date",
    "time": "date",
    "Time": "date",
    "sleep_h": "sleep_h",
    "Sleep": "sleep_h",
    "Sleep duration": "sleep_h",
    "Sleep duration (hours)": "sleep_h",
    "睡眠": "sleep_h",
    "睡眠时长": "sleep_h",
    "睡眠时长(小时)": "sleep_h",
    "steps": "steps",
    "Steps": "steps",
    "步数": "steps",
    "deep_sleep_pct": "deep_sleep_pct",
    "Deep sleep %": "deep_sleep_pct",
    "深睡占比": "deep_sleep_pct",
    "heart_rate": "heart_rate",
    "Heart rate": "heart_rate",
    "Heart rate (avg)": "heart_rate",
    "平均心率": "heart_rate",
    "心率": "heart_rate",
    "resting_hr": "resting_hr",
    "Resting heart rate": "resting_hr",
    "静息心率": "resting_hr",
}

_UNIT_HINTS: dict[str, str | None] = {
    "sleep_h": "h",
    "steps": None,
    "deep_sleep_pct": "%",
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

# 文件名提示：优先识别为 Mi / Zepp 导出（注册顺序应早于通用 health_connect_csv）
_NAME_HINTS = (
    "mi_fitness",
    "mi-fitness",
    "mifitness",
    "xiaomi",
    "zepp",
    "huami",
    "小米运动",
    "运动健康",
)


class MiFitnessExportImporter:
    """小米运动 / Zepp Life 风格 CSV：表头映射 + 文件名提示 sniff。"""

    name = "mi_fitness_export"

    def __init__(self, column_map: Mapping[str, str] | None = None) -> None:
        self.column_map = dict(column_map or DEFAULT_MI_COLUMN_MAP)

    def sniff(self, path: Path, head: bytes) -> bool:
        if path.suffix.lower() != ".csv":
            return False
        if b"\x00" in head[:64]:
            return False
        name = path.name.lower()
        # 无 mi/zepp 等文件名提示时不抢通用 health_connect_csv
        if not any(k in name for k in _NAME_HINTS):
            return False
        text = _decode_head(head)
        first = text.splitlines()[0] if text.strip() else ""
        return "," in first or "\t" in first

    def parse(self, path: Path) -> Iterable[Record]:
        raw = path.read_bytes()
        text = _decode_body(raw)
        # 兼容偶发 Tab 分隔
        dialect = csv.excel
        if "\t" in text.splitlines()[0] and text.splitlines()[0].count("\t") >= text.splitlines()[0].count(","):
            dialect = csv.excel_tab
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        if not reader.fieldnames:
            raise ValueError("CSV 无表头")
        fieldnames = [((h or "").strip()) for h in reader.fieldnames]
        missing_date = not any(self.column_map.get(h) == "date" for h in fieldnames)
        if missing_date:
            raise ValueError("CSV 缺少日期列（请在 column_map 中配置 date；待真实 Mi 导出包校验）")

        out: list[Record] = []
        for i, row in enumerate(reader, start=2):
            norm = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
            mapped: dict[str, str] = {}
            for col, val in norm.items():
                field = self.column_map.get(col)
                if field is None or val == "":
                    continue
                mapped[field] = val
            if "date" not in mapped:
                continue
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


def register(registry=None) -> MiFitnessExportImporter:
    imp = MiFitnessExportImporter()
    (registry or default_registry()).register(imp)
    return imp


try:
    register()
except ValueError:
    pass
