"""Web 看板路由：报告与分析（W4 / FR-F1~F4 · FR-G1~G2 · FR-L1 · FR-L3）。

只做 HTTP 适配；编排全部在 ``api.queries``（W2 已对拍）。所有读库都走
``queries.readonly``（URI ``mode=ro`` + ``query_only``），不调用 ``init_db``。

响应模型：顶层字段（markdown / filename / 周月号 / 健康结论）严格声明；
``summary`` / ``result`` / ``context`` 是下层 collect 的结构化产物，原样透传
（``dict[str, Any]``）——字段由 reports 层单源定义，API 不再复制一份 schema。
"""
from __future__ import annotations

import os
import threading
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel

from ..config import DB_PATH, INPUT_DIR
from . import queries as q

_CACHE_LOCK = threading.Lock()
_CACHE: dict[tuple[Any, ...], Any] = {}
_CACHE_MAX = 48


def _db_sig(db_path: str | None) -> tuple[str, int, int]:
    p = os.path.realpath(db_path or DB_PATH)
    try:
        st = os.stat(p)
        return (p, st.st_mtime_ns, st.st_size)
    except OSError:
        return (p, 0, 0)


def _dir_md_sig(input_dir: str | None) -> tuple[str, int, int]:
    d = os.path.realpath(input_dir or INPUT_DIR)
    cnt = 0
    max_ns = 0
    try:
        with os.scandir(d) as it:
            for entry in it:
                if entry.name.endswith(".md") and entry.is_file():
                    cnt += 1
                    ns = entry.stat().st_mtime_ns
                    if ns > max_ns:
                        max_ns = ns
    except OSError:
        pass
    return (d, cnt, max_ns)


def _cached_read(key: tuple[Any, ...], loader: Any) -> Any:
    with _CACHE_LOCK:
        if key in _CACHE:
            return _CACHE[key]
    val = loader()
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[key] = val
    return val


class WeekRef(BaseModel):
    year: int
    week: int


class WeekReportOut(BaseModel):
    year: int
    week: int
    markdown: str
    filename: str
    summary: dict[str, Any]


class MonthReportOut(BaseModel):
    month: int
    markdown: str
    filename: str
    summary: dict[str, Any]


class AiContextOut(BaseModel):
    date: str
    markdown: str
    context: dict[str, Any]


class DoctorOut(BaseModel):
    healthy: bool
    text: str
    result: dict[str, Any]
    summary: dict[str, Any]  # B6：summarize(diagnose)；与 is_healthy / render 同源


class FuseOut(BaseModel):
    active: bool
    text: str
    result: dict[str, Any]


def _md_download(text: str, filename: str) -> PlainTextResponse:
    """FR-F4：下载内容 = 页面内容（同一份 markdown）。"""
    return PlainTextResponse(
        text,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe="")},
    )


def build_router(*, db_path: str | None = None, input_dir: str | None = None) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["reports"])

    # ---------------- 周 / 月报 ----------------
    @router.get("/reports/weeks", response_model=list[WeekRef])
    def list_weeks() -> list[dict[str, Any]]:
        with q.readonly(db_path) as conn:
            return q.available_weeks(conn)

    @router.get("/reports/week", response_model=WeekReportOut)
    def get_week(year: int | None = Query(default=None), week: int | None = Query(default=None)) -> dict[str, Any]:
        with q.readonly(db_path) as conn:
            return q.week_report(conn, year, week)

    @router.get("/reports/week.md", response_class=PlainTextResponse)
    def get_week_md(year: int | None = Query(default=None), week: int | None = Query(default=None)) -> PlainTextResponse:
        with q.readonly(db_path) as conn:
            data = q.week_report(conn, year, week)
        return _md_download(data["markdown"], data["filename"])

    @router.get("/reports/week/draft")
    def get_week_draft(year: int | None = Query(default=None), week: int | None = Query(default=None)) -> dict[str, Any]:
        """周报草稿预览（C1：只读，带「待确认」标记，不自动覆盖正式总结）。"""
        from ..reports.analyze import render_week_draft_md, resolve_week_draft_path, resolve_week_md_path

        with q.readonly(db_path) as conn:
            base = q.week_report(conn, year, week)
            wk = base["week"]
            md = render_week_draft_md(conn, wk, summary=base["summary"])
            formal = resolve_week_md_path(conn, wk)
            draft_p = resolve_week_draft_path(conn, wk)
        import os

        return {
            "year": base["year"],
            "week": wk,
            "pending": True,
            "formal_exists": bool(formal and os.path.isfile(formal)),
            "filename": os.path.basename(draft_p) if draft_p else f"周总结-W{wk}-草稿.md",
            "markdown": md or "",
        }

    @router.get("/reports/months", response_model=list[int])
    def list_months() -> list[int]:
        with q.readonly(db_path) as conn:
            return q.available_months(conn)

    @router.get("/reports/month", response_model=MonthReportOut)
    def get_month(month: int | None = Query(default=None, description="YYYYMM")) -> dict[str, Any]:
        with q.readonly(db_path) as conn:
            return q.month_report(conn, month)

    @router.get("/reports/month.md", response_class=PlainTextResponse)
    def get_month_md(month: int | None = Query(default=None)) -> PlainTextResponse:
        with q.readonly(db_path) as conn:
            data = q.month_report(conn, month)
        return _md_download(data["markdown"], data["filename"])

    # ---------------- 个人说明书 & 年度白皮书 ----------------
    @router.get("/reports/persona")
    def get_persona(days: int = Query(default=90, ge=7, le=365)) -> dict[str, Any]:
        from ..reports.persona import collect_persona

        with q.readonly(db_path) as conn:
            return collect_persona(conn, days=days)

    @router.get("/reports/year/whitepaper")
    def get_year_whitepaper(year: int = Query(default=2026, ge=2000, le=2100)) -> dict[str, Any]:
        from ..reports.period_review import collect_whitepaper, render_whitepaper_markdown

        with q.readonly(db_path) as conn:
            wp = collect_whitepaper(conn, year)
        if wp is None:
            return {
                "year": year,
                "available": False,
                "filename": f"{year}-年度白皮书.md",
                "markdown": f"# {year} 年度个人白皮书\n\n（{year} 年暂无复盘数据。）\n",
                "data": None,
            }
        md = render_whitepaper_markdown(wp)
        return {
            "year": year,
            "available": True,
            "filename": f"{year}-年度白皮书.md",
            "markdown": md,
            "data": {
                "days": wp["period"]["summary"]["days"],
                "longest_streak": wp["period"]["longest_streak"],
                "system_avg": wp["period"]["summary"]["system_avg"],
                "training_sessions": wp["training_sessions"],
                "learn_minutes": wp["learn_minutes"],
            },
        }

    @router.get("/reports/year/whitepaper.md", response_class=PlainTextResponse)
    def get_year_whitepaper_md(year: int = Query(default=2026, ge=2000, le=2100)) -> PlainTextResponse:
        from ..reports.period_review import collect_whitepaper, render_whitepaper_markdown

        with q.readonly(db_path) as conn:
            wp = collect_whitepaper(conn, year)
        md = (
            render_whitepaper_markdown(wp)
            if wp is not None
            else f"# {year} 年度个人白皮书\n\n（{year} 年暂无复盘数据。）\n"
        )
        return _md_download(md, f"{year}-年度白皮书.md")

    # ---------------- 日上下文 ----------------
    @router.get("/reports/ai-context", response_model=AiContextOut)
    def get_ai_context(date: str | None = Query(default=None)) -> dict[str, Any]:
        with q.readonly(db_path) as conn:
            return q.ai_context(conn, date)

    # ---------------- 统计 / 体检 / 熔断 ----------------
    @router.get("/stats", response_model=dict[str, Any])
    def get_stats() -> dict[str, Any]:
        with q.readonly(db_path) as conn:
            return q.stats(conn, input_dir=input_dir, db_path=db_path)

    @router.get("/doctor", response_model=DoctorOut)
    def get_doctor() -> dict[str, Any]:
        key = ("doctor", _db_sig(db_path), _dir_md_sig(input_dir))

        def _load() -> dict[str, Any]:
            with q.readonly(db_path) as conn:
                return q.doctor(conn, input_dir=input_dir)

        return _cached_read(key, _load)

    @router.get("/fuse", response_model=FuseOut)
    def get_fuse(month: int | None = Query(default=None)) -> dict[str, Any]:
        with q.readonly(db_path) as conn:
            return q.fuse(conn, month)

    @router.get("/phone-structure", response_model=dict[str, Any])
    def get_phone_structure(days: int = Query(default=30, ge=1, le=365)) -> dict[str, Any]:
        with q.readonly(db_path) as conn:
            return q.phone_structure(conn, days=days)

    @router.get("/analytics/levers", response_model=dict[str, Any])
    def get_levers(
        target: str = Query(default="energy", pattern=r"^(energy|work|system)$"),
        days: int = Query(default=180, ge=7, le=730),
    ) -> dict[str, Any]:
        from ..reports.levers import collect_levers

        key = ("levers", _db_sig(db_path), target, days)

        def _load() -> dict[str, Any]:
            with q.readonly(db_path) as conn:
                return collect_levers(conn, target=target, days=days)

        return _cached_read(key, _load)

    @router.get("/search")
    def get_search(
        q_text: str = Query(alias="q", default=""),
        date_from: str | None = Query(default=None, alias="from"),
        date_to: str | None = Query(default=None, alias="to"),
        source: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        from ..reports.search import run_search

        return run_search(
            q_text,
            date_from=date_from,
            date_to=date_to,
            source_type=source,
            limit=limit,
        )

    @router.get("/weread/daily-highlight")
    def get_weread_daily_highlight(
        date: str | None = Query(default=None),
        seed: int = Query(default=0, ge=0, le=100000),
    ) -> dict[str, Any]:
        from ..reports.search import pick_daily_weread_highlight

        item = pick_daily_weread_highlight(date_str=date, seed=seed)
        return {"highlight": item}

    # ---------------- 图表（首期嵌现有 SVG）----------------
    # W16：JSON 路由必须排在 SVG 路由之前——`{kind}` 默认匹配 `[^/]+`（含点），
    # 否则 `/charts/trends.json` 会被 `{kind}` 抢先匹配成 kind="trends.json"。
    @router.get("/charts/{kind}.json")
    def get_chart_json(kind: str) -> JSONResponse:
        with q.readonly(db_path) as conn:
            data = q.chart_series(conn, kind)
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @router.get("/charts/{kind}")
    def get_chart(kind: str) -> Response:
        with q.readonly(db_path) as conn:
            svg = q.chart_svg(conn, kind)
        return Response(svg, media_type="image/svg+xml; charset=utf-8",
                        headers={"Cache-Control": "no-store"})

    return router
