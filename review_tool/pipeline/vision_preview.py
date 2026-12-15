"""截图抽取预览：classify → extract → parse → validate → 冲突检测。

产出预览结构与一次性 ``preview_token``；**不落库、不写 md**。
"""
from __future__ import annotations

import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ..core.records import Record, SourceKind
from ..core.source_priority import merge as merge_sources
from ..core.vision_parse import normalize_model_json, parse_app_usage_rows
from ..core.vision_templates import TemplateSpec, resolve_template
from ..core.vision_validate import Finding, Level, ValidationReport, validate_records
from ..integrations.llm.base import LLMProvider
from .vision_classify import ClassifyResult, classify_page

DEFAULT_PREVIEW_TTL_S = 15 * 60

_KIND_TO_TEMPLATE = {
    "mi_sleep_day": "mi_sleep_day",
    "screen_day": "screen_time_day",
    "screen_apps": "screen_time_app_list",
    "diet": "diet",
}

_CLI_KIND_TO_PAGE = {
    "sleep": "mi_sleep_day",
    "mi-sleep": "mi_sleep_day",
    "screen": "screen_day",
    "screen-day": "screen_day",
    "screen-apps": "screen_apps",
    "diet": "diet",
    "mi_sleep_day": "mi_sleep_day",
    "screen_day": "screen_day",
    "screen_apps": "screen_apps",
}


@dataclass
class PreviewBundle:
    token: str
    created_at: float
    expires_at: float
    day: str
    page_kind: str
    records: list[Record]
    report: ValidationReport
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    raw_fields: dict[str, Any] = field(default_factory=dict)
    app_rows: list[dict[str, Any]] = field(default_factory=list)
    consumed: bool = False

    def expired(self, now: float | None = None) -> bool:
        return (now or time.time()) >= self.expires_at


_PREVIEW_STORE: dict[str, PreviewBundle] = {}


def _cleanup(now: float | None = None) -> None:
    t = now or time.time()
    dead = [k for k, v in _PREVIEW_STORE.items() if v.expired(t) or v.consumed]
    for k in dead:
        _PREVIEW_STORE.pop(k, None)


def peek_preview(token: str) -> PreviewBundle | None:
    _cleanup()
    b = _PREVIEW_STORE.get(token)
    if b is None or b.expired() or b.consumed:
        return None
    return b


def consume_preview(token: str) -> PreviewBundle | None:
    """取走并标记已消费（一次性）。"""
    b = peek_preview(token)
    if b is None:
        return None
    b.consumed = True
    return b


def clear_preview_store() -> None:
    """测试用：清空进程内令牌库。"""
    _PREVIEW_STORE.clear()


def _template_for_page(page_kind: str) -> TemplateSpec | None:
    alias = _KIND_TO_TEMPLATE.get(page_kind)
    if not alias:
        return None
    return resolve_template(alias)


def _validate_page_kind(page_kind: str) -> str:
    """映射到 vision_validate 认识的 page_kind。"""
    return {
        "screen_apps": "screen_time_app_list",
        "screen_day": "screen_time_day",
    }.get(page_kind, page_kind)


def _records_to_dicts(records: list[Record]) -> list[dict[str, Any]]:
    return [
        {
            "date": r.date,
            "field": r.field,
            "value": r.value,
            "unit": r.unit,
            "source_kind": r.source_kind.value,
            "source_name": r.source_name,
            "confidence": r.confidence,
            "is_estimated": r.is_estimated,
            "is_partial": r.is_partial,
        }
        for r in records
    ]


def _findings_to_dicts(report: ValidationReport) -> list[dict[str, str]]:
    return [
        {
            "field": f.field,
            "level": f.level.value,
            "code": f.code,
            "message": f.message,
        }
        for f in report.findings
    ]


def _reject_report(page_kind: str, message: str | None = None) -> ValidationReport:
    code = "page_unknown" if page_kind == "unknown" else "page_not_day"
    msg = message or (
        "无法识别页面类型，拒绝猜测入库"
        if code == "page_unknown"
        else f"页面类型 {page_kind} 不可按日入库"
    )
    return ValidationReport((
        Finding(field="*", level=Level.REJECT, code=code, message=msg),
    ))


def _store_bundle(
    *,
    day: str,
    page_kind: str,
    records: list[Record],
    report: ValidationReport,
    conflicts: list[dict[str, Any]] | None = None,
    raw_fields: dict[str, Any] | None = None,
    app_rows: list[dict[str, Any]] | None = None,
    ttl_s: float,
) -> PreviewBundle:
    token = secrets.token_urlsafe(16)
    now = time.time()
    bundle = PreviewBundle(
        token=token,
        created_at=now,
        expires_at=now + ttl_s,
        day=day,
        page_kind=page_kind,
        records=list(records),
        report=report,
        conflicts=list(conflicts or []),
        raw_fields=dict(raw_fields or {}),
        app_rows=list(app_rows or []),
    )
    _cleanup(now)
    _PREVIEW_STORE[token] = bundle
    return bundle


def _preview_payload(
    bundle: PreviewBundle,
    *,
    classify_confidence: float,
) -> dict[str, Any]:
    return {
        "preview_token": bundle.token,
        "expires_at": bundle.expires_at,
        "page_kind": bundle.page_kind,
        "classify_confidence": classify_confidence,
        "level": bundle.report.level.value,
        "findings": _findings_to_dicts(bundle.report),
        "records": _records_to_dicts(bundle.records),
        "app_rows": list(bundle.app_rows),
        "conflicts": bundle.conflicts,
        "raw_fields": dict(bundle.raw_fields),
        "can_confirm": bundle.report.level is not Level.REJECT,
    }


def build_preview(
    provider: LLMProvider,
    images: list[Any],
    *,
    day: str,
    shot_date: str | None = None,
    today: str | None = None,
    kind: str | None = None,
    existing: Mapping[str, object] | None = None,
    source_name: str = "vision",
    ttl_s: float = DEFAULT_PREVIEW_TTL_S,
    shot_hour: int | None = None,
    total_sleep_alt: float | None = None,
    legend_has_awake: bool | None = None,
    structured: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """生成预览（含 token）。``structured`` 非空时跳过 extract（workbuddy/--from-json）。"""
    shot = shot_date or day
    today_s = today or day

    if kind and str(kind).strip().lower() not in {"auto", ""}:
        mapped = _CLI_KIND_TO_PAGE.get(
            str(kind).strip().lower(), str(kind).strip().lower()
        )
        classify = ClassifyResult(page_kind=mapped, confidence=1.0)
    else:
        classify = classify_page(provider, images)

    if classify.should_reject:
        report = _reject_report(classify.page_kind)
        bundle = _store_bundle(
            day=day,
            page_kind=classify.page_kind,
            records=[],
            report=report,
            ttl_s=ttl_s,
        )
        return _preview_payload(bundle, classify_confidence=classify.confidence)

    template = _template_for_page(classify.page_kind)
    if template is None:
        report = _reject_report(
            "unknown", message=f"无对应模板: {classify.page_kind}"
        )
        bundle = _store_bundle(
            day=day,
            page_kind=classify.page_kind,
            records=[],
            report=report,
            ttl_s=ttl_s,
        )
        return _preview_payload(bundle, classify_confidence=classify.confidence)

    if structured is not None:
        raw_fields = dict(structured)
    else:
        raw_fields = provider.extract_from_images(
            images,
            template=template,
            system=f"抽取 {template.kind} 字段，只输出 JSON object。",
        )

    records = normalize_model_json(
        raw_fields,
        template,
        shot_date=shot,
        source_kind=SourceKind.SCREENSHOT,
        source_name=source_name,
        default_date=day,
    )

    if classify.page_kind == "screen_apps":
        records = [
            Record(
                date=r.date,
                field=r.field,
                value=r.value,
                unit=r.unit,
                source_kind=r.source_kind,
                source_name=r.source_name,
                confidence=r.confidence,
                is_estimated=r.is_estimated,
                is_partial=True,
            )
            for r in records
        ]

    app_rows: list[dict[str, Any]] = []
    if classify.page_kind == "screen_apps":
        raw_app = raw_fields.get("app_usage")
        if raw_app is None:
            for r in records:
                if r.field == "app_usage":
                    raw_app = r.value
                    break
        app_rows = parse_app_usage_rows(raw_app)
        for row in app_rows:
            row["is_partial"] = True

    report = validate_records(
        records,
        template,
        shot_date=shot,
        today=today_s,
        existing=existing,
        page_kind=_validate_page_kind(classify.page_kind),
        shot_hour=shot_hour,
        total_sleep_alt=total_sleep_alt,
        legend_has_awake=legend_has_awake,
    )

    conflicts: list[dict[str, Any]] = []
    if existing:
        for r in records:
            if r.field == "date":
                continue
            if r.field in existing and existing[r.field] not in (None, ""):
                if existing[r.field] != r.value:
                    hand = Record(
                        date=r.date,
                        field=r.field,
                        value=existing[r.field],  # type: ignore[arg-type]
                        unit=r.unit,
                        source_kind=SourceKind.MANUAL,
                        source_name="existing",
                        confidence=1.0,
                    )
                    chosen, history = merge_sources(hand, r)
                    conflicts.append({
                        "field": r.field,
                        "existing": existing[r.field],
                        "incoming": r.value,
                        "chosen_source": chosen.source_kind.value,
                        "chosen_value": chosen.value,
                        "history_sources": [h.source_kind.value for h in history],
                        "default": "keep_existing",
                    })

    bundle = _store_bundle(
        day=day,
        page_kind=classify.page_kind,
        records=records,
        report=report,
        conflicts=conflicts,
        raw_fields=raw_fields,
        app_rows=app_rows,
        ttl_s=ttl_s,
    )
    return _preview_payload(bundle, classify_confidence=classify.confidence)
