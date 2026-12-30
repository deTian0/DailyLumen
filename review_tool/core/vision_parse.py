"""把原始文本 / 模型 JSON 归一为 ``Record`` 列表（纯函数，零 I/O）。

时长中文、HH:MM、无年份月日补全、模板字段归一均在此完成。
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any

from .records import Record, SourceKind
from .vision_templates import TemplateSpec

_DURATION_RE = re.compile(
    r"(?:"
    r"(?P<h>\d+(?:\.\d+)?)\s*(?:小时|時|h|H)"
    r"(?:\s*(?P<m>\d+(?:\.\d+)?)\s*(?:分钟|分鐘|分|min|m|M))?"
    r"|"
    r"(?P<m_only>\d+(?:\.\d+)?)\s*(?:分钟|分鐘|分|min)"
    r")"
)
_HHMM_RE = re.compile(
    r"^(?P<h>\d{1,2})\s*[:：]\s*(?P<m>\d{1,2})$"
)
_CN_YMD_RE = re.compile(
    r"(?P<y>\d{4})\s*年\s*(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*日?"
)
_CN_MD_RE = re.compile(
    r"(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*日?"
)
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

# 模型 JSON 常用别名 → 模板英文字段名
_FIELD_ALIASES: dict[str, str] = {
    "睡眠时长_h": "sleep_h",
    "睡眠时长": "sleep_h",
    "sleep_hours": "sleep_h",
    "入睡时间": "bedtime",
    "起床时间": "wake_time",
    "深睡比例": "deep_sleep_pct",
    "深睡占比": "deep_sleep_pct",
    "清醒次数": "awake_count",
    "睡眠质量": "sleep_quality",
    "睡眠效率": "sleep_efficiency_pct",
    "睡眠效率_pct": "sleep_efficiency_pct",
    "入睡偏差_min": "bedtime_dev_min",
    "入睡规律性": "bedtime_dev_min",
    "入睡偏差": "bedtime_dev_min",
    "手机屏幕_h": "phone_h",
    "屏幕时长": "phone_h",
    "饮食热量_kcal": "diet_kcal",
    "热量": "diet_kcal",
    "calories": "diet_kcal",
    "kcal": "diet_kcal",
    "碳水_g": "carbs_g",
    "carbs": "carbs_g",
    "脂肪_g": "fat_g",
    "fat": "fat_g",
    "蛋白质_g": "protein_g",
    "protein": "protein_g",
    "日期": "date",
    "data_source": "source_device",
    "数据来源": "source_device",
}


_REGULARITY_RE = re.compile(
    r"(?P<dir>晚|早|迟)"
    r"\s*(?:"
    r"(?P<h>\d+(?:\.\d+)?)\s*(?:小时|小時|时|h|H)"
    r"(?:\s*(?P<hm>\d+(?:\.\d+)?)\s*(?:分钟|分鐘|分|min|m|M))?"
    r"|"
    r"(?P<m>\d+(?:\.\d+)?)\s*(?:分钟|分鐘|分|min|m|M)?"
    r")"
)


def parse_regularity_cn(text: str) -> int | None:
    """入睡规律性中文 → 有符号分钟（晚=正，早=负）。

    例：``晚15分钟`` → ``+15``；``早41分钟`` → ``-41``；
    ``晚 1 小时 5 分钟`` → ``+65``。标签如「较不规律」返回 None。
    """
    if text is None:
        return None
    s = str(text).strip().replace("　", " ")
    if not s:
        return None
    # 纯有符号整数（已归一）
    try:
        if re.fullmatch(r"[+-]?\d+", s):
            return int(s)
    except ValueError:
        pass
    m = _REGULARITY_RE.search(s)
    if not m:
        return None
    direction = m.group("dir")
    sign = -1 if direction == "早" else 1
    if m.group("h") is not None:
        hours = float(m.group("h"))
        minutes = float(m.group("hm") or 0)
        total = int(round(hours * 60.0 + minutes))
    else:
        total = int(round(float(m.group("m"))))
    return sign * total


def parse_duration_cn(text: str) -> float | None:
    """中文/混写时长 → 小时（保留最多 4 位小数）。

    例：``6小时4分钟`` → ``6.0667``；``2小时`` → ``2.0``；``90分钟`` → ``1.5``。
    """
    if text is None:
        return None
    s = str(text).strip().replace("　", " ")
    if not s:
        return None
    # 纯数字：按小时解释
    try:
        return round(float(s), 4)
    except ValueError:
        pass
    m = _DURATION_RE.search(s)
    if not m:
        return None
    if m.group("m_only") is not None:
        minutes = float(m.group("m_only"))
        return round(minutes / 60.0, 4)
    hours = float(m.group("h") or 0)
    minutes = float(m.group("m") or 0)
    return round(hours + minutes / 60.0, 4)


def parse_hhmm(text: str) -> str | None:
    """``01:22`` / ``1：22`` → 规范化 ``HH:MM``；非法返回 None。"""
    if text is None:
        return None
    s = str(text).strip()
    m = _HHMM_RE.match(s)
    if not m:
        return None
    h = int(m.group("h"))
    mi = int(m.group("m"))
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    return f"{h:02d}:{mi:02d}"


def complete_year(month: int, day: int, shot_date: str) -> str:
    """无年份的月日 → 最近一个不晚于截图日的该月日（跨年用上一年）。

    ``shot_date`` 为 ``YYYY-MM-DD``。
    """
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise ValueError(f"非法月日: {month}-{day}")
    shot = datetime.strptime(shot_date, "%Y-%m-%d").date()
    try:
        candidate = date(shot.year, month, day)
    except ValueError as exc:
        raise ValueError(f"非法月日: {month}-{day}") from exc
    if candidate > shot:
        candidate = date(shot.year - 1, month, day)
    return candidate.isoformat()


def parse_cn_date(text: str, *, shot_date: str | None = None) -> str | None:
    """``2026年12月2日`` / ``12月11日`` → ``YYYY-MM-DD``。"""
    if text is None:
        return None
    s = str(text).strip()
    m = _ISO_DATE_RE.match(s)
    if m:
        return s
    m = _CN_YMD_RE.search(s)
    if m:
        y, mo, d = int(m.group("y")), int(m.group("m")), int(m.group("d"))
        return date(y, mo, d).isoformat()
    m = _CN_MD_RE.search(s)
    if m:
        if not shot_date:
            return None
        return complete_year(int(m.group("m")), int(m.group("d")), shot_date)
    return None


def _coerce_value(raw: Any, field_type: str) -> Any | None:
    if raw is None or raw == "":
        return None
    if field_type == "duration_h":
        if isinstance(raw, (int, float)):
            return round(float(raw), 4)
        return parse_duration_cn(str(raw))
    if field_type == "hhmm":
        return parse_hhmm(str(raw))
    if field_type == "pct":
        if isinstance(raw, str):
            s = raw.strip().rstrip("%％")
            try:
                return float(s)
            except ValueError:
                return None
        return float(raw)
    if field_type == "regularity_min":
        if isinstance(raw, bool):
            return None
        if isinstance(raw, (int, float)):
            return int(raw)
        return parse_regularity_cn(str(raw))
    if field_type == "int":
        if isinstance(raw, str):
            s = raw.strip().rstrip("次")
            try:
                return int(float(s))
            except ValueError:
                return None
        return int(raw)
    if field_type == "float":
        return float(raw)
    return str(raw).strip()


def normalize_model_json(
    raw: Mapping[str, Any],
    template: TemplateSpec,
    *,
    shot_date: str,
    source_kind: SourceKind = SourceKind.SCREENSHOT,
    source_name: str = "vision",
    confidence: float = 0.8,
    default_date: str | None = None,
) -> list[Record]:
    """按模板把模型 JSON 归一为 ``Record`` 列表；未知键忽略。"""
    # 别名归一
    normalized: dict[str, Any] = {}
    for key, val in raw.items():
        if key.startswith("_"):
            continue
        canon = _FIELD_ALIASES.get(key, key)
        if canon in normalized and normalized[canon] not in (None, ""):
            continue
        normalized[canon] = val

    records: list[Record] = []
    date_val = default_date
    if "date" in normalized:
        parsed = parse_cn_date(str(normalized["date"]), shot_date=shot_date)
        if parsed:
            date_val = parsed
    if not date_val:
        date_val = shot_date

    for spec in template.fields:
        if spec.name == "date":
            records.append(
                Record(
                    date=date_val,
                    field="date",
                    value=date_val,
                    unit=None,
                    source_kind=source_kind,
                    source_name=source_name,
                    confidence=confidence,
                )
            )
            continue
        if spec.name not in normalized:
            continue
        coerced = _coerce_value(normalized[spec.name], spec.type)
        if coerced is None:
            continue
        records.append(
            Record(
                date=date_val,
                field=spec.name,
                value=coerced,
                unit=spec.unit,
                source_kind=source_kind,
                source_name=source_name,
                confidence=confidence,
                is_estimated=False,
                is_partial=False,
            )
        )
    return records


def estimate_wake_time(bedtime: str, sleep_h: float) -> str | None:
    """由入睡时间 + 总时长粗估起床时间（``HH:MM``）；调用方须标 ``is_estimated``。"""
    bt = parse_hhmm(bedtime)
    if bt is None or sleep_h is None or sleep_h <= 0:
        return None
    h, m = map(int, bt.split(":"))
    start = datetime(2000, 1, 1, h, m)
    end = start + timedelta(hours=float(sleep_h))
    return f"{end.hour:02d}:{end.minute:02d}"


def parse_app_usage_rows(raw: Any) -> list[dict[str, Any]]:
    """把 ``app_usage`` 字段解析为 ``[{app_name, minutes}]``；坏行跳过。

    接受 JSON 字符串或已是 list；分钟须为有限非负数字；空名跳过。
    """
    import json
    import math

    data = raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            data = json.loads(s)
        except (json.JSONDecodeError, TypeError):
            # normalize_model_json 对 list 值会落为 Python repr；宿主 structured 路径需兼容
            import ast
            try:
                data = ast.literal_eval(s)
            except (ValueError, SyntaxError, TypeError):
                return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("app_name") or item.get("name") or "").strip()
        if not name:
            continue
        raw_minutes = item.get("minutes")
        if raw_minutes is None:
            continue
        try:
            minutes = float(raw_minutes)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(minutes) or minutes < 0:
            continue
        if minutes > 1440:
            minutes = 1440.0
        out.append({"app_name": name, "minutes": round(minutes, 2)})
    return out
