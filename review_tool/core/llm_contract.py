"""LLM / 宿主读图与写评价的结构化契约（纯规则，零 I/O）。

字段名对齐 ``docs/LLM能力拆分草案.md`` §4 与 intake 数据块清单；
供 deepseek Vision / workbuddy 宿主自检共用，不发网络请求。

体脂口径（v1.56.0）：``体脂率`` 为**可选**字段——无体脂秤/设备时允许空；
⛔ 禁止臆造或估算体脂。缺测不影响归一 / 写 md / 四维评分。
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

# C6：提示词与输出 schema 版本号（每次改提示词或字段口径须递增并过 tests/fixtures/llm/ 回归）
CONTRACT_SCHEMA_VERSION = "1.2"
PROMPT_VERSIONS: dict[str, str] = {
    "vision_auto": "v1.2",
    "vision_diet": "v1.1",
    "vision_sleep": "v1.2",
    "vision_screen": "v1.0",
    "daily_review": "v1.1",
    "report_polish": "v1.0",
}


def contract_meta(task: str) -> dict[str, str]:
    """返回指定 LLM 任务的提示词版本与输出 schema 版本，供 llm_runlog 记录。"""
    return {
        "prompt_version": PROMPT_VERSIONS.get(task, "v1.0"),
        "schema_version": CONTRACT_SCHEMA_VERSION,
    }

# 通道 A：素材 → md 数据块（读图优先关注）
DIET_FIELDS = (
    "饮食热量_kcal",
    "碳水_g",
    "脂肪_g",
    "蛋白质_g",
    "三餐情况",
    "早餐按时",
)
BODY_FIELDS = (
    "体重_kg",
    "体脂率",
    "腰围_cm",
)
SLEEP_FIELDS = (
    "睡眠时长_h",
    "睡眠质量",
    "入睡时间",
)
# v12 睡眠结构 + 主观状态扩展：只记录 + 趋势，不参与四维评分、不催填
# v18 增睡眠效率 / 入睡偏差（同源，不评分不催填）
SLEEP_DETAIL_FIELDS = (
    "起床时间",
    "午睡_min",
    "深睡比例",
    "清醒次数",
    "睡眠效率_pct",
    "入睡偏差_min",
)
WELLBEING_FIELDS = (
    "精力",
    "心情",
)
ACTIVITY_FIELDS = (
    "手机屏幕_h",
    "运动时长_min",
    "训练日",
)
# 全量契约字段（可部分缺失；缺失留空合法）
CONTRACT_DATA_FIELDS = (
    DIET_FIELDS + BODY_FIELDS + SLEEP_FIELDS + SLEEP_DETAIL_FIELDS
    + WELLBEING_FIELDS + ACTIVITY_FIELDS
)

# 明确可选：无设备 / 未投递时允许空；classify 归入 optional_missing（非硬缺口）
# 体脂：用户无体脂秤时永久不可得 → 禁止伪造
# 睡眠结构/精力心情：缺测正常，只做趋势记录，不催填（用户 2026-11-17 定调）
OPTIONAL_CONTRACT_FIELDS = frozenset({
    "体脂率",
    "体重_kg",
    "腰围_cm",
    "起床时间", "午睡_min", "深睡比例", "清醒次数",
    "睡眠效率_pct", "入睡偏差_min",
    "精力", "心情",
})

# 英文 / 别名 → 契约中文键（模型 JSON 常混用）
_ALIAS_TO_CONTRACT: dict[str, str] = {
    "diet_kcal": "饮食热量_kcal",
    "calories": "饮食热量_kcal",
    "kcal": "饮食热量_kcal",
    "carbs_g": "碳水_g",
    "carbs": "碳水_g",
    "fat_g": "脂肪_g",
    "fat": "脂肪_g",
    "protein_g": "蛋白质_g",
    "protein": "蛋白质_g",
    "meals_count": "三餐情况",
    "meals": "三餐情况",
    "breakfast_on_time": "早餐按时",
    "weight_kg": "体重_kg",
    "weight": "体重_kg",
    "body_fat": "体脂率",
    "body_fat_pct": "体脂率",
    "waist_cm": "腰围_cm",
    "sleep_h": "睡眠时长_h",
    "sleep_quality": "睡眠质量",
    "bedtime": "入睡时间",
    "wake_time": "起床时间",
    "nap_min": "午睡_min",
    "deep_sleep_pct": "深睡比例",
    "awake_count": "清醒次数",
    "sleep_efficiency_pct": "睡眠效率_pct",
    "bedtime_dev_min": "入睡偏差_min",
    "energy": "精力",
    "mood": "心情",
    "phone_h": "手机屏幕_h",
    "exercise_min": "运动时长_min",
    "training_day": "训练日",
}
for _k in CONTRACT_DATA_FIELDS:
    _ALIAS_TO_CONTRACT[_k] = _k

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)
_JSON_OBJECT_RE = re.compile(r"\{[\s\S]*\}")


def extract_json_object(text: str) -> dict[str, Any]:
    """从模型回复中抽出第一个 JSON object；失败抛 ``ValueError``。"""
    if not text or not str(text).strip():
        raise ValueError("空文本，无法解析结构化 JSON")
    raw = str(text).strip()
    m = _JSON_FENCE_RE.search(raw)
    if m:
        raw = m.group(1).strip()
    else:
        m2 = _JSON_OBJECT_RE.search(raw)
        if m2:
            raw = m2.group(0)
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"期望 JSON object，得到 {type(data).__name__}")
    return data


def normalize_contract_fields(raw: Mapping[str, Any]) -> dict[str, Any]:
    """别名归一到契约中文键；空串 / None 丢弃；未知键保留在 ``_unknown``。"""
    out: dict[str, Any] = {}
    unknown: dict[str, Any] = {}
    for k, v in raw.items():
        if v is None:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        key = str(k).strip()
        canon = _ALIAS_TO_CONTRACT.get(key) or _ALIAS_TO_CONTRACT.get(key.lower())
        if canon is None:
            unknown[key] = v
            continue
        out[canon] = v
    if unknown:
        out["_unknown"] = unknown
    return out


def classify_contract_fields(
    fields: Mapping[str, Any],
) -> dict[str, list[str]]:
    """对照契约字段清单：filled / missing / optional_missing / unknown。

    ``optional_missing`` = 可选字段未填（如无体脂设备时的 ``体脂率``）；
    ``missing`` = 非可选字段未填（仍留空合法，勿估算）。
    """
    filled = [k for k in CONTRACT_DATA_FIELDS if k in fields and fields[k] not in (None, "")]
    missing_all = [k for k in CONTRACT_DATA_FIELDS if k not in filled]
    optional_missing = [k for k in missing_all if k in OPTIONAL_CONTRACT_FIELDS]
    missing = [k for k in missing_all if k not in OPTIONAL_CONTRACT_FIELDS]
    unknown_map = fields.get("_unknown") if isinstance(fields.get("_unknown"), dict) else {}
    unknown = sorted(unknown_map.keys()) if unknown_map else []
    return {
        "filled": filled,
        "missing": missing,
        "optional_missing": optional_missing,
        "unknown": unknown,
    }


def parse_model_structured(text: str) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """模型文本 → (归一字段, 分类结果)。"""
    raw = extract_json_object(text)
    fields = normalize_contract_fields(raw)
    return fields, classify_contract_fields(fields)


def _values_conflict(a: Any, b: Any) -> bool:
    """两非空值是否视为冲突（规范化字符串后比较）。"""
    if a is None or b is None:
        return False
    sa = str(a).strip()
    sb = str(b).strip()
    if not sa or not sb:
        return False
    # 数值：70 / 70.0 / "70" 视为同
    try:
        return float(sa) != float(sb)
    except (TypeError, ValueError):
        return sa != sb


def merge_contract_field_dicts(
    *parts: Mapping[str, Any],
    conflicts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """多图 / 多段契约字段合并：**后写非空覆盖先写**；``_unknown`` 字典并集。

    空串 / None 不覆盖已有非空值。若同一键先后出现**不同**非空值，后写胜出，
    并在 ``conflicts``（若传入）记一条::

        {"key": "饮食热量_kcal", "was": 1000, "now": 1850, "strategy": "later_wins"}

    纯规则，零 I/O。
    """
    out: dict[str, Any] = {}
    unknown: dict[str, Any] = {}
    for part in parts:
        if not part:
            continue
        for k, v in part.items():
            if k == "_unknown":
                if isinstance(v, Mapping):
                    unknown.update(dict(v))
                continue
            if v is None or (isinstance(v, str) and not v.strip()):
                continue
            if k in out and _values_conflict(out[k], v):
                if conflicts is not None:
                    conflicts.append({
                        "key": k,
                        "was": out[k],
                        "now": v,
                        "strategy": "later_wins",
                    })
            out[k] = v
    if unknown:
        out["_unknown"] = unknown
    return out


def render_data_block_lines(fields: Mapping[str, Any], *, date: str, weekday: str) -> str:
    """渲染 ```data 块内常用行（仅写出有值的契约字段 + 日期/星期）。"""
    lines = [f"日期: {date}", f"星期: {weekday}"]
    for key in CONTRACT_DATA_FIELDS:
        if key in fields and fields[key] not in (None, ""):
            lines.append(f"{key}: {fields[key]}")
    return "\n".join(lines)


_DATA_BLOCK_RE = re.compile(r"(```data\s*\n)(.*?)(```)", re.S)
# 行内空白用 [ \t]*，避免 \s 吞换行误伤下一行（同 keepstrong_sync 口径）
_FIELD_LINE_TMPL = r"^([ \t]*{key}[ \t]*[:：])[ \t]*(.*)$"


def merge_data_block_fields(md_text: str, fields: Mapping[str, Any]) -> str:
    """把契约字段幂等写入 md 的 ```data``` 块；缺字段不写（留空合法）。

    已有同名行则替换值；没有则追加在块末。不含 ``_unknown``。纯字符串，零 I/O。
    无体脂时不写 ``体脂率`` 行——合法，禁止伪造。
    """
    updates = {
        k: v
        for k, v in fields.items()
        if k in CONTRACT_DATA_FIELDS and v not in (None, "")
    }
    if not updates:
        return md_text
    text = md_text.replace("\r\n", "\n")
    if not _DATA_BLOCK_RE.search(text):
        return text

    def _sub(m: re.Match) -> str:
        body = m.group(2)
        for key, val in updates.items():
            pat = re.compile(_FIELD_LINE_TMPL.format(key=re.escape(key)), re.M)
            if pat.search(body):
                body = pat.sub(rf"\g<1> {val}", body, count=1)
            else:
                body = body.rstrip("\n") + f"\n{key}: {val}\n"
        return m.group(1) + body + m.group(3)

    return _DATA_BLOCK_RE.sub(_sub, text, count=1)


__all__ = [
    "ACTIVITY_FIELDS",
    "BODY_FIELDS",
    "CONTRACT_DATA_FIELDS",
    "DIET_FIELDS",
    "OPTIONAL_CONTRACT_FIELDS",
    "SLEEP_DETAIL_FIELDS",
    "SLEEP_FIELDS",
    "WELLBEING_FIELDS",
    "classify_contract_fields",
    "extract_json_object",
    "merge_contract_field_dicts",
    "merge_data_block_fields",
    "normalize_contract_fields",
    "parse_model_structured",
    "render_data_block_lines",
]
