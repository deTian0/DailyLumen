"""截图 / 导入 Record 的数值合理性校验（纯规则，零 I/O）。

分级：``ok / warn / reject``；含 ``reject`` 的报告不可入库。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from .records import Record
from .vision_templates import TemplateSpec


class Level(str, Enum):
    OK = "ok"
    WARN = "warn"
    REJECT = "reject"


@dataclass(frozen=True)
class Finding:
    field: str
    level: Level
    code: str
    message: str


@dataclass(frozen=True)
class ValidationReport:
    findings: tuple[Finding, ...]

    @property
    def level(self) -> Level:
        if any(f.level is Level.REJECT for f in self.findings):
            return Level.REJECT
        if any(f.level is Level.WARN for f in self.findings):
            return Level.WARN
        return Level.OK

    @property
    def ok(self) -> bool:
        return self.level is Level.OK

    def codes(self) -> set[str]:
        return {f.code for f in self.findings}


def _by_field(records: Sequence[Record]) -> dict[str, Record]:
    out: dict[str, Record] = {}
    for r in records:
        out[r.field] = r
    return out


def _as_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _parse_date(s: str) -> datetime | None:
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return None


def _hhmm_to_minutes(value: object) -> int | None:
    """``HH:MM`` 或距 00:00 分钟数 → 分钟；失败返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and ":" in value:
        parts = value.split(":")
        if len(parts) != 2:
            return None
        try:
            h, m = int(parts[0]), int(parts[1])
        except ValueError:
            return None
        if not (0 <= h <= 23 and 0 <= m <= 59):
            return None
        return h * 60 + m
    return None


def _time_in_bed_h(by: dict[str, Record]) -> float | None:
    """由 bedtime + wake_time 推在床时长（小时）；缺任一侧返回 None。"""
    if "bedtime" not in by or "wake_time" not in by:
        return None
    bt = _hhmm_to_minutes(by["bedtime"].value)
    wt = _hhmm_to_minutes(by["wake_time"].value)
    if bt is None or wt is None:
        return None
    delta = wt - bt
    if delta <= 0:
        delta += 24 * 60  # 跨午夜
    return round(delta / 60.0, 4)


def validate_records(
    records: Sequence[Record],
    template: TemplateSpec,
    *,
    shot_date: str,
    today: str,
    existing: Mapping[str, object] | None = None,
    total_sleep_alt: float | None = None,
    legend_has_awake: bool | None = None,
    page_kind: str | None = None,
    shot_hour: int | None = None,
) -> ValidationReport:
    """校验一组 Record。

    额外上下文（均可选）：
    - ``total_sleep_alt``：页面「全天睡眠」大字总时长，与 ``sleep_h`` 交叉校验
    - ``legend_has_awake``：图例是否含「清醒」
    - ``page_kind``：若为周/月页直接 reject
    - ``shot_hour``：截图时刻小时（0–23）；屏幕使用且 <20 时标 partial/suspicious
    """
    findings: list[Finding] = []
    by = _by_field(records)
    kind = page_kind or template.kind

    if kind in {"mi_sleep_week", "mi_sleep_month", "screen_week", "screen_month"}:
        findings.append(Finding(
            field="*",
            level=Level.REJECT,
            code="page_not_day",
            message=f"页面类型 {kind} 不是日页，请换成「日」视图后再导入",
        ))
        return ValidationReport(tuple(findings))

    if kind in {"unknown", ""}:
        findings.append(Finding(
            field="*",
            level=Level.REJECT,
            code="page_unknown",
            message="无法识别页面类型，拒绝猜测入库",
        ))
        return ValidationReport(tuple(findings))

    # 必填
    for name in template.required_names():
        if name == "date":
            continue
        if name not in by:
            findings.append(Finding(
                field=name,
                level=Level.REJECT,
                code="required_missing",
                message=f"缺少必填字段 {name}",
            ))

    # 模板范围
    for spec in template.fields:
        if spec.name not in by or spec.name == "date":
            continue
        rec = by[spec.name]
        if spec.type in {"duration_h", "float", "pct", "int", "regularity_min"}:
            num = _as_float(rec.value)
            if num is None:
                findings.append(Finding(
                    field=spec.name,
                    level=Level.REJECT,
                    code="type_invalid",
                    message=f"{spec.name}={rec.value!r} 无法解析为数值",
                ))
                continue
            # 入睡偏差：超出 ±180 标 suspicious（warn），不 reject
            soft_suspicious = spec.name == "bedtime_dev_min"
            if spec.min is not None and num < spec.min:
                findings.append(Finding(
                    field=spec.name,
                    level=Level.WARN if soft_suspicious else Level.REJECT,
                    code="suspicious_bedtime_dev" if soft_suspicious else "range_low",
                    message=f"{spec.name}={num} 低于下限 {spec.min}",
                ))
            if spec.max is not None and num > spec.max:
                findings.append(Finding(
                    field=spec.name,
                    level=Level.WARN if soft_suspicious else Level.REJECT,
                    code="suspicious_bedtime_dev" if soft_suspicious else "range_high",
                    message=f"{spec.name}={num} 高于上限 {spec.max}",
                ))
        if spec.type == "hhmm" and isinstance(rec.value, str):
            parts = rec.value.split(":")
            if len(parts) != 2:
                findings.append(Finding(
                    field=spec.name,
                    level=Level.REJECT,
                    code="type_invalid",
                    message=f"{spec.name} 非 HH:MM",
                ))

    # 睡眠交叉：顶部总时长 vs 全天睡眠大字
    if "sleep_h" in by and total_sleep_alt is not None:
        top = _as_float(by["sleep_h"].value)
        if top is not None and abs(top - float(total_sleep_alt)) > 0.05:
            findings.append(Finding(
                field="sleep_h",
                level=Level.REJECT,
                code="sleep_total_mismatch",
                message=(
                    f"顶部总时长 {top} 与全天睡眠 {total_sleep_alt} 不一致"
                ),
            ))

    # awake_count 与图例
    if "awake_count" in by and legend_has_awake is not None:
        cnt = _as_float(by["awake_count"].value)
        if cnt is not None:
            if cnt == 0 and legend_has_awake:
                findings.append(Finding(
                    field="awake_count",
                    level=Level.WARN,
                    code="awake_legend_conflict",
                    message="清醒次数为 0 但图例含「清醒」",
                ))
            if cnt > 0 and not legend_has_awake:
                findings.append(Finding(
                    field="awake_count",
                    level=Level.WARN,
                    code="awake_legend_conflict",
                    message=f"清醒次数为 {int(cnt)} 但图例无「清醒」",
                ))

    # P6.1：饮食软范围（配置化 WARN；模板硬范围仍 reject）
    if kind in {"diet"}:
        try:
            from ..config import DIET_VISION_RANGES
        except ImportError:  # pragma: no cover
            DIET_VISION_RANGES = {}
        for field_name, bounds in (DIET_VISION_RANGES or {}).items():
            if field_name not in by:
                continue
            num = _as_float(by[field_name].value)
            if num is None:
                continue
            low = bounds.get("warn_low")
            high = bounds.get("warn_high")
            if low is not None and num < float(low):
                findings.append(Finding(
                    field=field_name,
                    level=Level.WARN,
                    code="diet_range_soft_low",
                    message=f"{field_name}={num} 低于建议下限 {low}（软提示）",
                ))
            if high is not None and num > float(high):
                findings.append(Finding(
                    field=field_name,
                    level=Level.WARN,
                    code="diet_range_soft_high",
                    message=f"{field_name}={num} 高于建议上限 {high}（软提示）",
                ))

    # 睡眠日期不晚于截图日
    sleep_date = None
    if "date" in by:
        sleep_date = str(by["date"].value)
    elif records:
        sleep_date = records[0].date
    if sleep_date and kind.startswith("mi_sleep"):
        sd = _parse_date(sleep_date)
        shot = _parse_date(shot_date)
        if sd and shot and sd.date() > shot.date():
            findings.append(Finding(
                field="date",
                level=Level.REJECT,
                code="date_after_shot",
                message=f"睡眠日期 {sleep_date} 晚于截图日 {shot_date}",
            ))

    # suspicious 阈值
    if "sleep_h" in by:
        sh = _as_float(by["sleep_h"].value)
        if sh is not None and (sh < 3.0 or sh > 12.0):
            # 仍在模板硬范围时用 warn；越界已由 range_* reject
            if 0.01 <= sh <= 14.0:
                findings.append(Finding(
                    field="sleep_h",
                    level=Level.WARN,
                    code="suspicious_sleep",
                    message=f"睡眠时长 {sh}h 异常，须人工确认",
                ))

    # R1.3：睡眠效率一致性 / 低效率 warn
    if "sleep_efficiency_pct" in by:
        eff = _as_float(by["sleep_efficiency_pct"].value)
        if eff is not None:
            if eff < 50.0:
                findings.append(Finding(
                    field="sleep_efficiency_pct",
                    level=Level.WARN,
                    code="low_sleep_efficiency",
                    message=f"睡眠效率 {eff}% <50，须人工确认",
                ))
            # 可复算时：效率 ≈ 睡眠时长 ÷ 在床时长
            tib_h = _time_in_bed_h(by)
            sh = _as_float(by["sleep_h"].value) if "sleep_h" in by else None
            if tib_h is not None and tib_h > 0 and sh is not None and sh > 0:
                expected = round(sh / tib_h * 100.0, 1)
                if abs(expected - float(eff)) > 5.0:
                    findings.append(Finding(
                        field="sleep_efficiency_pct",
                        level=Level.WARN,
                        code="efficiency_mismatch",
                        message=(
                            f"睡眠效率 {eff}% 与复算 {expected}% "
                            f"（{sh}h / 在床 {tib_h:.2f}h）偏差 >5"
                        ),
                    ))

    if "phone_h" in by:
        ph = _as_float(by["phone_h"].value)
        if ph is not None and ph > 16.0:
            findings.append(Finding(
                field="phone_h",
                level=Level.WARN,
                code="suspicious_phone",
                message=f"屏幕使用 {ph}h >16h，须人工确认",
            ))

    # partial：应用列表页，或当日未结束的屏幕使用（截图小时 <20）
    is_app_list = kind in {"screen_time_app_list", "screen_apps"}
    is_screen = kind in {
        "screen_time_day", "screen_time_app_list", "screen_day", "screen_apps",
    }
    partial = is_app_list or any(r.is_partial for r in records)
    if is_screen and shot_hour is not None and shot_hour < 20:
        partial = True
        findings.append(Finding(
            field="phone_h",
            level=Level.WARN,
            code="partial_day",
            message=(
                f"截图时刻约 {shot_hour}:00，当日屏幕使用可能不完整（partial）"
            ),
        ))
    elif is_app_list:
        findings.append(Finding(
            field="app_usage",
            level=Level.WARN,
            code="partial_day",
            message="应用列表页通常为截至截图时刻的累计，标记 partial",
        ))

    # P5.1：各应用分钟之和 ≤ 总屏幕时长；超限不再 reject，降级 partial 兼容「应用使用限制」页
    # 限制页按应用活跃独立累计，与「屏幕使用时长统计」页的总屏并非同一张表的部分/整体
    if is_app_list:
        from .vision_parse import parse_app_usage_rows

        app_raw = by["app_usage"].value if "app_usage" in by else None
        app_rows = parse_app_usage_rows(app_raw)
        ph = _as_float(by["phone_h"].value) if "phone_h" in by else None
        if app_rows and ph is not None:
            total_min = sum(float(r["minutes"]) for r in app_rows)
            # 允许 1 分钟浮点误差
            if total_min > ph * 60.0 + 1.0:
                findings.append(Finding(
                    field="app_usage",
                    level=Level.WARN,
                    code="app_sum_exceeds_total",
                    message=(
                        f"各应用合计 {total_min:.0f} 分钟 > 屏幕总时长 "
                        f"{ph}h（{ph * 60:.0f} 分钟）；按「应用使用限制」页口径"
                        "标记 partial：仅作相对排序与趋势，不参与占比与总屏校验"
                    ),
                ))
        elif app_rows and ph is None:
            findings.append(Finding(
                field="phone_h",
                level=Level.WARN,
                code="app_list_without_total",
                message="有应用列表但无屏幕总时长，无法校验合计 ≤ 总量",
            ))

    if partial and not any(f.code == "partial_day" for f in findings):
        findings.append(Finding(
            field="*",
            level=Level.WARN,
            code="partial_day",
            message="数据标记为 partial，入库前须确认",
        ))

    # 与已有手填冲突（仅提示，不 reject）
    if existing:
        for field, rec in by.items():
            if field == "date":
                continue
            if field in existing and existing[field] not in (None, ""):
                if existing[field] != rec.value:
                    findings.append(Finding(
                        field=field,
                        level=Level.WARN,
                        code="conflict_existing",
                        message=(
                            f"与已有值冲突：已有 {existing[field]!r}，"
                            f"抽取 {rec.value!r}（默认不覆盖手填）"
                        ),
                    ))

    # 无 finding → ok
    if not findings:
        findings.append(Finding(
            field="*",
            level=Level.OK,
            code="ok",
            message="校验通过",
        ))
    return ValidationReport(tuple(findings))


def reject_codes(report: ValidationReport) -> list[str]:
    return [f.code for f in report.findings if f.level is Level.REJECT]
