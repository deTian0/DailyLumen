"""Web 看板路由：健康 / 学习 / 督导（W6）。

只做 HTTP 适配；编排全部在 ``api.life_queries``（与 CLI 同源，对拍测试守住）。
读库一律 ``queries.readonly``（``mode=ro`` + ``query_only``）。
``data`` 是下层 collect 的结构化产物，原样透传（schema 由 reports 层单源定义）。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from . import life_queries as lq
from .queries import readonly
from .read_cache import cached_read, db_sig


class DomainOut(BaseModel):
    text: str
    data: dict[str, Any]


class TutorOut(DomainOut):
    # Web 只读：不重建复习队列，以最近一次 CLI tutor 为准
    queue_rebuilt: bool


class WeekDoneOut(DomainOut):
    year: int
    week: int


class DayHelpOut(BaseModel):
    date: str
    mode: str
    text: str
    training_day: bool | None = None


def build_router(*, db_path: str | None = None, paths_dir: str | None = None) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["life"])
    D = Query(default=None, description="YYYY-MM-DD，省略为库内最新")

    @router.get("/body", response_model=DomainOut)
    def get_body() -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.body(conn)

    @router.get("/coach", response_model=DomainOut)
    def get_coach(date: str | None = D) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.coach(conn, date)

    @router.get("/habits", response_model=DomainOut)
    def get_habits(date: str | None = D) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.habits(conn, date)

    @router.get("/nutrition", response_model=DomainOut)
    def get_nutrition(date: str | None = D) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.nutrition(conn, date)

    @router.get("/tutor", response_model=TutorOut)
    def get_tutor(date: str | None = D) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.tutor(conn, date)

    @router.get("/paths", response_model=DomainOut)
    def get_paths(date: str | None = D) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.paths(conn, date, paths_dir=paths_dir)

    @router.get("/paths/{key}", response_model=DomainOut)
    def get_path_detail(key: str, date: str | None = D) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.path_detail(conn, key, date, paths_dir=paths_dir)

    @router.get("/paths/{key}/docs", response_model=DomainOut)
    def get_path_docs(key: str) -> dict[str, Any]:
        return lq.path_docs(key, paths_dir=paths_dir)

    @router.get("/paths/{key}/cards/due", response_model=DomainOut)
    def get_path_cards_due(key: str, date: str | None = D) -> dict[str, Any]:
        """到期卡片列表（只读；LP-N2）。"""
        with readonly(db_path) as conn:
            return lq.path_cards_due(conn, key, date, paths_dir=paths_dir)

    @router.get("/promises", response_model=DomainOut)
    def get_promises(start: str | None = Query(default=None), end: str | None = Query(default=None)) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.promises(conn, start, end)

    @router.get("/life/themes/patterns")
    def get_theme_patterns(
        days: int = Query(default=90, ge=7, le=365),
        end: str | None = Query(default=None),
    ) -> dict[str, Any]:
        from ..reports.themes import collect_patterns

        with readonly(db_path) as conn:
            return collect_patterns(conn, days=days, end=end)

    @router.get("/promises/alerts")
    def get_promise_alerts(threshold: int | None = Query(default=None)) -> dict[str, Any]:
        from ..config import PROMISE_MISS_STREAK_DAYS
        from ..reports.promise_alerts import detect_promise_miss_streaks

        thr = threshold if threshold is not None else PROMISE_MISS_STREAK_DAYS
        with readonly(db_path) as conn:
            alerts = detect_promise_miss_streaks(conn, threshold=thr)
        return {"threshold": thr, "alerts": alerts}

    @router.post("/promises/alerts/dismiss")
    def post_promise_alert_dismiss(
        bucket: str = Query(...),
        last_missed_date: str | None = Query(default=None),
        reason: str = Query(default=""),
    ) -> dict[str, Any]:
        from ..reports.promise_alerts import dismiss_promise_alert

        rec = dismiss_promise_alert(bucket, reason=reason, last_missed_date=last_missed_date)
        return {"dismissed": True, "record": rec}

    @router.get("/correlate", response_model=DomainOut)
    def get_correlate(
        min_samples: int | None = Query(default=None),
        max_lag: int = Query(default=0, ge=0, le=3),
    ) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.correlate(conn, min_samples, max_lag=max_lag)

    # D2：今日训练日只读状态（练练旁证 + md 是否已同步）；不影响 is_healthy
    @router.get("/training-day")
    def get_training_day(date: str | None = D) -> dict[str, Any]:
        from . import training_day as td

        return td.training_day_status(date)

    @router.get("/week-done", response_model=WeekDoneOut)
    def get_week_done(year: int | None = Query(default=None), week: int | None = Query(default=None)) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.week_done(conn, year, week)

    @router.get("/streaks", response_model=DomainOut)
    def get_streaks(date: str | None = D) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return lq.streaks(conn, date)

    @router.get("/anomalies")
    def get_anomalies(
        date: str | None = D,
        lookback_days: int = Query(default=7, ge=1, le=90),
        k_sigma: float | None = Query(default=None, gt=0.0, le=10.0),
    ) -> dict[str, Any]:
        from ..reports.anomalies import collect_anomalies

        with readonly(db_path) as conn:
            return collect_anomalies(conn, as_of=date, lookback_days=lookback_days, k_sigma=k_sigma)

    @router.get("/day-help", response_model=DayHelpOut)
    def get_day_help(date: str | None = D, mode: str | None = Query(default=None)) -> dict[str, Any]:
        return lq.day_help(date, mode)

    @router.get("/steward/{slot}", response_model=DomainOut)
    def get_steward(slot: str, date: str | None = D,
                    year: int | None = Query(default=None), week: int | None = Query(default=None)) -> dict[str, Any]:
        def _load() -> dict[str, Any]:
            with readonly(db_path) as conn:
                return lq.steward(conn, slot, as_of=date, year=year, week=week)

        return cached_read(("steward", db_sig(db_path), slot, date or "", year, week), _load)

    @router.get("/experiments")
    def get_experiments(date: str | None = D) -> dict[str, Any]:
        """今日实验提案 + 进行中 + 最小目标集（P7.5）。"""
        from datetime import date as date_cls
        from datetime import timedelta

        from ..core.minimal_plan import build_minimal_goals
        from ..reports.week_experiments import collect_week_experiments
        from ..storage import experiments_repo as er

        day = date or date_cls.today().isoformat()
        start = (date_cls.fromisoformat(day) - timedelta(days=6)).isoformat()
        with readonly(db_path) as conn:
            pack = collect_week_experiments(conn, week_start=start, week_end=day)
            active = er.list_active(conn)
            row = conn.execute(
                "SELECT sleep_h, system_score, training_day FROM daily_reviews WHERE date=?",
                (day,),
            ).fetchone()
            state = {}
            if row:
                state = {
                    "sleep_h": row[0],
                    "system_score": row[1],
                    "training_day": row[2],
                }
            minimal = build_minimal_goals(state)
        return {
            "date": day,
            "proposals": pack.get("proposals") or [],
            "active": active,
            "minimal": minimal,
            "note": "实验需预览确认后才会生效；最小目标集不改评分。",
        }

    return router
