"""DailyLumen · 每日复盘系统。

把每天的结构化复盘沉淀进 SQLite 单一数据源，再做周/月分析。
解析、四维评分自动化、入库、分析与体检业务逻辑基于 Python 标准库；配置层使用 pydantic / pydantic-settings（M46）。

典型用法:
    from review_tool import parse_text, compute_scores, init_db, upsert
    from review_tool import ingest_all, report_month

命令行入口（60 子命令，详见 ``python -m review_tool -h``）:
    new-day / ingest / week / week-done / month / finance / review-quarter / review-year / ai-context /
    levers / persona / weread-notes /
    llm-review / llm-vision / llm-day / llm-finalize / inbox-archive /
    import / import-history / clickup / clickup-push / clickup-habit / clickup-task / clickup-pull / clickup-done / clickup-fillin /
    keepstrong / doctor / day-help / quick-entry / remind / finalize / body / coach / habits / daily-pull /
    promise-draft / three-things-draft / improve-draft / nutrition / promises /
    tutor / path / steward / fuse / sync-docs / recompute-scores / export / mirror / media / stats /
    chart / correlate / search / themes / serve / backup / restore / migrate / version

分层（依赖只能自上而下，由 tests/architecture/test_architecture.py 强制）:
    core          领域层（零 I/O）：tracks / bodyweight / body / training / habits / …
    storage       持久化层：SQLite 唯一出入口
    integrations  第三方网关：clickup / keepstrong / deepseek（可被 pipeline/reports 调用）
    pipeline      数据流转层（md <-> 库 + 编排）：parse / ingest / clickup* / keepstrong / …
    reports       产出层（读库面向人）：analyze / doctor / llm-* / …
    config        包根可配置层；__main__ 纯路由

"""
from __future__ import annotations

import importlib
from typing import Any

__version__ = "1.112.1"

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    # config
    **{k: (".config", k) for k in (
        "ARCHIVE_SRC_DIR", "BASE_DIR", "BODYWEIGHT_MOVES", "BODYWEIGHT_RULES",
        "DB_PATH", "DIMENSIONS", "EXPORT_DIR", "GENERATED_DIR", "HABITS",
        "HISTORY_SRC_DIR", "INBOX_DIR", "INPUT_DIR", "LOCAL_DIR", "PACKAGE_DIR",
        "PERSONAL_ITEMS", "PROFILE", "SCHEMA_PATH", "SCORE_THRESHOLDS",
        "TEMPLATE_PATH",
    )},
    # core
    "bodyweight_minutes": (".core.bodyweight", "estimate"),
    "bodyweight_extract": (".core.bodyweight", "extract"),
    **{k: (".core.score", k) for k in (
        "compute_health_score", "compute_learn_score", "compute_life_score",
        "compute_scores", "compute_work_score", "system_score_from",
    )},
    **{k: (".core.tracks", k) for k in (
        "normalize_item", "normalize_legacy_item", "resolve_item", "resolve_track",
    )},
    **{k: (".core.util", k) for k in (
        "clock_to_minutes", "is_late_bedtime", "minutes_to_clock",
        "slugify", "to_bool", "to_float", "to_int",
    )},
    # pipeline
    "export": (".pipeline.export", "export"),
    "import_history_run": (".pipeline.import_history", "run"),
    "ingest_all": (".pipeline.ingest", "ingest_all"),
    "ingest_path": (".pipeline.ingest", "ingest_path"),
    "iter_markdown": (".pipeline.ingest", "iter_markdown"),
    "generate_new_day": (".pipeline.new_day", "generate"),
    "parse_file": (".pipeline.parse", "parse_file"),
    "parse_text": (".pipeline.parse", "parse_text"),
    # reports
    "ai_context": (".reports.ai_review", "build_context"),
    "render_ai_context": (".reports.ai_review", "render_markdown"),
    "report_month": (".reports.analyze", "report_month"),
    "report_week": (".reports.analyze", "report_week"),
    "diagnose": (".reports.doctor", "diagnose"),
    "is_healthy": (".reports.doctor", "is_healthy"),
    "render_doctor": (".reports.doctor", "render"),
    # storage
    **{k: (".storage.db", k) for k in (
        "COLUMNS", "SCHEMA_VERSION", "count", "count_tracks", "fetch_all",
        "get_conn", "init_db", "load_habit_logs", "migrate", "upsert",
        "upsert_habit_log", "upsert_personal_track",
    )},
}


def __getattr__(name: str) -> Any:
    spec = _LAZY_EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = spec
    val = getattr(importlib.import_module(mod_name, package=__name__), attr_name)
    globals()[name] = val
    return val


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))

__all__ = [
    # config
    "BASE_DIR", "PACKAGE_DIR", "LOCAL_DIR", "DB_PATH", "SCHEMA_PATH", "INPUT_DIR",
    "GENERATED_DIR", "INBOX_DIR", "ARCHIVE_SRC_DIR", "EXPORT_DIR",
    "TEMPLATE_PATH", "HISTORY_SRC_DIR", "DIMENSIONS",
    "PROFILE", "PERSONAL_ITEMS", "HABITS", "SCORE_THRESHOLDS",
    "BODYWEIGHT_MOVES", "BODYWEIGHT_RULES",
    # util
    "clock_to_minutes", "minutes_to_clock", "to_int", "to_float", "to_bool",
    "is_late_bedtime", "slugify",
    # tracks / bodyweight
    "normalize_item", "resolve_item", "resolve_track", "normalize_legacy_item",
    "bodyweight_minutes", "bodyweight_extract",
    # db
    "get_conn", "init_db", "migrate", "upsert", "upsert_personal_track",
    "upsert_habit_log", "load_habit_logs",
    "fetch_all", "count", "count_tracks", "COLUMNS", "SCHEMA_VERSION",
    # parse / score
    "parse_text", "parse_file",
    "compute_scores", "compute_health_score", "compute_work_score",
    "compute_learn_score", "compute_life_score", "system_score_from",
    # ingest / analyze / new_day / ai_context / import_history
    "ingest_path", "ingest_all", "iter_markdown",
    "report_week", "report_month",
    "generate_new_day", "ai_context", "render_ai_context", "import_history_run",
    # doctor / export
    "diagnose", "render_doctor", "is_healthy", "export",
    "__version__",
]
