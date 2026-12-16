"""导入预览与确认写入：Record → 校验 → 优先级合并 → md 数据块 + data_sources。

默认生成预览；``apply_import(..., yes=True)`` 才落盘。确认后：
写 md 数据块、``upsert_sources``、``log_import(ok)``、搬入 ``processed/``。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.llm_contract import CONTRACT_DATA_FIELDS, normalize_contract_fields
from ..core.records import Record, SourceKind
from ..core.source_priority import merge as merge_sources
from ..core.vision_templates import (
    DIET_DAY,
    MI_SLEEP_DAY,
    SCREEN_TIME_DAY,
    TemplateSpec,
)
from ..core.vision_validate import Level, ValidationReport, validate_records
from ..storage import source_repo as sr
from .import_dir import ImportCandidate, move_to_failed, move_to_processed
from .keepstrong_sync import review_md_path
from .md_data_block import write_data_block_fields

# Record.field → md 契约中文键
_EN_TO_CN: dict[str, str] = {
    "diet_kcal": "饮食热量_kcal",
    "carbs_g": "碳水_g",
    "fat_g": "脂肪_g",
    "protein_g": "蛋白质_g",
    "sleep_h": "睡眠时长_h",
    "sleep_quality": "睡眠质量",
    "bedtime": "入睡时间",
    "wake_time": "起床时间",
    "deep_sleep_pct": "深睡比例",
    "awake_count": "清醒次数",
    "sleep_efficiency_pct": "睡眠效率_pct",
    "bedtime_dev_min": "入睡偏差_min",
    "phone_h": "手机屏幕_h",
    "weight_kg": "体重_kg",
    "steps": "步数",
}

_FIELD_TEMPLATE: dict[str, TemplateSpec] = {
    "sleep_h": MI_SLEEP_DAY,
    "bedtime": MI_SLEEP_DAY,
    "phone_h": SCREEN_TIME_DAY,
    "diet_kcal": DIET_DAY,
    "carbs_g": DIET_DAY,
    "fat_g": DIET_DAY,
    "protein_g": DIET_DAY,
}


@dataclass
class ImportPreview:
    file_hash: str
    file_name: str
    importer: str
    records: list[Record]
    report: ValidationReport
    added: list[dict[str, Any]] = field(default_factory=list)
    updated: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    write_fields: dict[str, Any] = field(default_factory=dict)
    can_apply: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "file_hash": self.file_hash,
            "file_name": self.file_name,
            "importer": self.importer,
            "level": self.report.level.value,
            "can_apply": self.can_apply,
            "added": self.added,
            "updated": self.updated,
            "conflicts": self.conflicts,
            "skipped": self.skipped,
            "write_fields": dict(self.write_fields),
            "record_count": len(self.records),
            "findings": [
                {
                    "field": f.field,
                    "level": f.level.value,
                    "code": f.code,
                    "message": f.message,
                }
                for f in self.report.findings
            ],
        }


def _template_for_records(records: Sequence[Record]) -> TemplateSpec:
    """导出文件常为混合指标：只用「出现字段」的范围约束，不强制缺 bedtime 等。"""
    present = {r.field for r in records}
    specs = []
    seen: set[str] = set()
    for base in (MI_SLEEP_DAY, SCREEN_TIME_DAY, DIET_DAY):
        for f in base.fields:
            if f.name in present and f.name not in seen:
                # 导出通道：不把未提供的必填当成 reject
                specs.append(
                    type(f)(
                        name=f.name,
                        type=f.type,
                        unit=f.unit,
                        min=f.min,
                        max=f.max,
                        required=False,
                        allow_estimate=f.allow_estimate,
                        description=f.description,
                    )
                )
                seen.add(f.name)
    if not specs:
        # 未知字段：空模板 + date
        from ..core.vision_templates import FieldSpec

        specs = [
            FieldSpec(
                name="date", type="str", unit=None, min=None, max=None,
                required=False, allow_estimate=False,
            ),
        ]
    return TemplateSpec(
        kind="export_mixed",
        fields=tuple(specs),
        page_markers=(),
        description="导出文件混合字段",
    )


def _existing_from_md(day: str) -> dict[str, object]:
    from .md_data_block import extract_data_block_body

    path = review_md_path(day)
    if not Path(path).is_file():
        return {}
    body = extract_data_block_body(Path(path).read_text(encoding="utf-8"))
    out: dict[str, object] = {}
    for ln in body.splitlines():
        s = ln.strip()
        if not s or ":" not in s:
            continue
        for key in CONTRACT_DATA_FIELDS:
            if s.startswith(key + ":"):
                val = s.split(":", 1)[1].strip()
                if val:
                    out[key] = val
                break
    return out


def _records_to_contract(records: Sequence[Record]) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for r in records:
        cn = _EN_TO_CN.get(r.field, r.field)
        raw[cn] = r.value
    fields = normalize_contract_fields(raw)
    fields.pop("_unknown", None)
    return {
        k: v for k, v in fields.items()
        if k in CONTRACT_DATA_FIELDS and v not in (None, "")
    }


def preview_import(
    candidate: ImportCandidate,
    *,
    existing_by_day: Mapping[str, Mapping[str, object]] | None = None,
    conn: Any | None = None,
) -> ImportPreview:
    """解析候选文件 → 校验 → 与已有值合并预览（不写盘）。"""
    records = list(candidate.importer.parse(candidate.path))
    if not records:
        empty = ValidationReport(())
        return ImportPreview(
            file_hash=candidate.file_hash,
            file_name=candidate.path.name,
            importer=candidate.importer.name,
            records=[],
            report=empty,
            can_apply=False,
            skipped=[{"reason": "empty_parse"}],
        )

    # 按日分组校验
    by_day: dict[str, list[Record]] = {}
    for r in records:
        by_day.setdefault(r.date, []).append(r)

    all_findings = []
    for day, day_recs in by_day.items():
        tmpl = _template_for_records(day_recs)
        existing_en: dict[str, object] = {}
        # md 中文 → 英文
        cn_existing = (existing_by_day or {}).get(day)
        if cn_existing is None:
            cn_existing = _existing_from_md(day)
        cn_to_en = {v: k for k, v in _EN_TO_CN.items()}
        for ck, cv in cn_existing.items():
            existing_en[cn_to_en.get(ck, ck)] = cv
        report = validate_records(
            day_recs,
            tmpl,
            shot_date=day,
            today=day,
            existing=existing_en or None,
            page_kind=tmpl.kind,
        )
        all_findings.extend(report.findings)

    combined = ValidationReport(tuple(all_findings))
    preview = ImportPreview(
        file_hash=candidate.file_hash,
        file_name=candidate.path.name,
        importer=candidate.importer.name,
        records=records,
        report=combined,
        can_apply=combined.level is not Level.REJECT,
    )

    # 冲突 / 新增 / 更新
    write_recs: list[Record] = []
    for day, day_recs in by_day.items():
        cn_existing = (existing_by_day or {}).get(day) or _existing_from_md(day)
        cn_to_en = {v: k for k, v in _EN_TO_CN.items()}
        for r in day_recs:
            cn = _EN_TO_CN.get(r.field, r.field)
            if cn in cn_existing and cn_existing[cn] not in (None, ""):
                exist_val = cn_existing[cn]
                # 尝试数值比较
                same = str(exist_val) == str(r.value)
                try:
                    same = float(exist_val) == float(r.value)  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    pass
                if same:
                    preview.skipped.append({
                        "date": day, "field": r.field, "reason": "unchanged",
                    })
                    continue
                hand = Record(
                    date=day,
                    field=r.field,
                    value=exist_val if isinstance(exist_val, (int, float, str)) else str(exist_val),
                    unit=r.unit,
                    source_kind=SourceKind.MANUAL,
                    source_name="existing_md",
                    confidence=1.0,
                )
                chosen, history = merge_sources(hand, r)
                preview.conflicts.append({
                    "date": day,
                    "field": r.field,
                    "existing": exist_val,
                    "incoming": r.value,
                    "chosen_source": chosen.source_kind.value,
                    "chosen_value": chosen.value,
                    "default": "keep_existing"
                    if chosen.source_kind is SourceKind.MANUAL
                    else "take_incoming",
                })
                if chosen.source_kind is SourceKind.MANUAL:
                    preview.skipped.append({
                        "date": day, "field": r.field, "reason": "keep_manual",
                    })
                    continue
                write_recs.append(chosen)
                preview.updated.append({
                    "date": day, "field": r.field, "value": chosen.value,
                })
            else:
                write_recs.append(r)
                preview.added.append({
                    "date": day, "field": r.field, "value": r.value,
                })

    preview.write_fields = _records_to_contract(write_recs)
    # 按日拆分 write 时 apply 再处理；这里保留聚合（同字段末日覆盖）
    return preview


def apply_import(
    candidate: ImportCandidate,
    *,
    preview: ImportPreview | None = None,
    yes: bool = False,
    conn: Any | None = None,
    import_root: Path | str | None = None,
    md_path_for_day: Any | None = None,
) -> dict[str, Any]:
    """确认写入。``yes=False`` 时只返回预览；``yes=True`` 才写 md / 库。"""
    pv = preview or preview_import(candidate, conn=conn)
    out: dict[str, Any] = {"preview": pv.as_dict(), "applied": False}
    if not yes:
        return out
    if not pv.can_apply:
        raise ValueError(
            f"校验为 {pv.report.level.value}，拒绝导入: "
            + "; ".join(f.message for f in pv.report.findings if f.level is Level.REJECT)
        )

    # 按日写 md
    by_day: dict[str, list[Record]] = {}
    for r in pv.records:
        # 仅写入 preview 决定可写的字段
        cn = _EN_TO_CN.get(r.field, r.field)
        if cn not in pv.write_fields and r.field not in {
            x["field"] for x in pv.added + pv.updated
        }:
            continue
        if any(
            s.get("field") == r.field and s.get("date") == r.date
            and s.get("reason") in {"keep_manual", "unchanged"}
            for s in pv.skipped
        ):
            continue
        by_day.setdefault(r.date, []).append(r)

    written_days: list[str] = []
    path_fn = md_path_for_day or review_md_path
    for day, recs in by_day.items():
        fields = _records_to_contract(recs)
        # 再按 write_fields 过滤
        fields = {k: v for k, v in fields.items() if k in pv.write_fields}
        if not fields:
            continue
        md = path_fn(day)
        if not Path(md).is_file():
            raise FileNotFoundError(f"找不到复盘 md：{md}")
        w = write_data_block_fields(md, fields)
        if w.get("written"):
            written_days.append(day)
        if conn is not None:
            sr.upsert_sources(
                conn, recs, raw_hash=pv.file_hash,
                meta={"importer": pv.importer, "file_name": pv.file_name},
            )

    if conn is not None:
        sr.log_import(
            conn,
            file_hash=pv.file_hash,
            file_name=pv.file_name,
            importer=pv.importer,
            status="ok",
            record_count=len(pv.records),
        )
        conn.commit()

    moved = None
    if import_root is not None:
        moved = str(move_to_processed(candidate.path, Path(import_root)))

    out.update({
        "applied": True,
        "written_days": written_days,
        "processed_path": moved,
    })
    return out


def preview_and_maybe_apply(
    candidate: ImportCandidate,
    *,
    yes: bool = False,
    conn: Any | None = None,
    import_root: Path | str | None = None,
) -> dict[str, Any]:
    """便捷封装。"""
    try:
        return apply_import(
            candidate, yes=yes, conn=conn, import_root=import_root,
        )
    except Exception as e:
        if import_root is not None and candidate.path.exists():
            try:
                move_to_failed(candidate.path, Path(import_root), str(e))
            except OSError:
                pass
        if conn is not None:
            try:
                sr.log_import(
                    conn,
                    file_hash=candidate.file_hash,
                    file_name=candidate.path.name,
                    importer=getattr(candidate.importer, "name", "-"),
                    status="failed",
                    error=str(e)[:500],
                )
                conn.commit()
            except Exception:
                pass
        raise
