"""跨通道客观记录数据类（截图 / 导出文件 / 手填共用）。

零 I/O：纯枚举与不可变数据类；导入通道与 vision 通道最终都归一为 ``Record``。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

RecordValue = float | int | str

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class SourceKind(str, Enum):
    """客观字段来源（冲突合并优先级见 ``source_priority``）。"""

    SCREENSHOT = "screenshot"
    EXPORT_FILE = "export_file"
    MANUAL = "manual"


def clamp_confidence(value: float) -> float:
    """将置信度钳到 ``[0, 1]``；非有限数视为 0。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    if v != v or v in (float("inf"), float("-inf")):  # NaN / ±
        return 0.0
    if v < 0.0:
        return 0.0
    if v > 1.0:
        return 1.0
    return v


@dataclass(frozen=True)
class Record:
    """一条客观字段观测。

    ``field`` 使用契约/库字段名（如 ``sleep_h`` / ``phone_h`` / ``饮食热量_kcal``）。
    ``confidence`` 必须在 ``[0, 1]``；构造时自动钳位。
    """

    date: str
    field: str
    value: RecordValue
    unit: str | None
    source_kind: SourceKind
    source_name: str
    confidence: float
    is_estimated: bool = False
    is_partial: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.date, str) or not _DATE_RE.match(self.date):
            raise ValueError(f"Record.date 须为 YYYY-MM-DD，收到 {self.date!r}")
        if not isinstance(self.field, str) or not self.field.strip():
            raise ValueError("Record.field 不得为空")
        if not isinstance(self.value, (float, int, str)):
            raise TypeError(
                f"Record.value 须为 float|int|str，收到 {type(self.value).__name__}"
            )
        if self.unit is not None and not isinstance(self.unit, str):
            raise TypeError("Record.unit 须为 str | None")
        if not isinstance(self.source_kind, SourceKind):
            raise TypeError("Record.source_kind 须为 SourceKind")
        if not isinstance(self.source_name, str) or not self.source_name.strip():
            raise ValueError("Record.source_name 不得为空")
        object.__setattr__(self, "confidence", clamp_confidence(self.confidence))
        object.__setattr__(self, "is_estimated", bool(self.is_estimated))
        object.__setattr__(self, "is_partial", bool(self.is_partial))
