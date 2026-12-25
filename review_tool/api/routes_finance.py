"""财务看板 Web API（前缀 ``/api/finance``）。

- 只读路由始终挂载，一律使用 ``readonly(db_path)``。
- ``POST /api/finance/import/preview`` 始终挂载（只读预览 + 一次性令牌）。
- 写路由（``/import/confirm``、``/snapshots``、``/budgets``、``/overrides``）
  仅在 ``write_enabled=True`` 时注册。
- SQL 仅存于 ``storage/finance_repo.py``。
"""
from __future__ import annotations

import base64
import binascii
import secrets
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from ..config import DB_PATH, PROFILE
from ..core.finance import compute_net_worth_dict
from ..integrations.importers.suishouji_xlsx import compute_file_hash, parse_suishouji_xlsx
from ..reports.finance import render_monthly_markdown
from ..storage.db import open_db
from ..storage.finance_repo import (
    _recent_6m_spends,
    apply_suishouji_rows,
    compute_annual_summary,
    compute_cross_insights,
    compute_diet_cost_health,
    compute_monthly_summary,
    compute_monthly_trend,
    compute_networth_series,
    get_effective_budgets,
    latest_transaction_month,
    list_available_months,
    list_available_years,
    list_balance_snapshots,
    list_finance_imports,
    list_raw_budgets,
    preview_suishouji_rows,
    query_transactions,
    upsert_balance_snapshot,
    upsert_budget,
    upsert_override,
)
from .queries import QueryError, readonly
from .read_cache import cached_read, db_sig

_PREVIEW_TTL_S = 600.0
_PREVIEW_MAX = 8
_preview_lock = threading.Lock()
_preview_store: dict[str, dict[str, Any]] = {}


def _prune_previews(now: float) -> None:
    expired = [k for k, v in _preview_store.items() if float(v["expires_at"]) <= now]
    for k in expired:
        _preview_store.pop(k, None)
    while len(_preview_store) >= _PREVIEW_MAX:
        oldest = min(_preview_store.items(), key=lambda kv: float(kv[1]["expires_at"]))[0]
        _preview_store.pop(oldest, None)


def _decode_base64_payload(data: str) -> bytes:
    raw = data.strip()
    if "," in raw and raw.lower().startswith("data:"):
        raw = raw.split(",", 1)[1]
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise QueryError(400, "invalid_xlsx", "文件 base64 解码失败") from exc


def _net_worth_for_snapshots(conn: Any, month: str | None) -> dict[str, Any] | None:
    snaps = list_balance_snapshots(conn, month=month)
    if not snaps:
        return None
    snap_month = str(snaps[0]["month"])
    total_spends, rigid_spends = _recent_6m_spends(conn, snap_month)
    return compute_net_worth_dict(snaps, snap_month, total_spends, rigid_spends=rigid_spends)


class FinanceImportPreviewIn(BaseModel):
    file_name: str = Field(..., min_length=1, max_length=255)
    data_base64: str = Field(..., max_length=20_000_000)


class FinanceImportConfirmIn(BaseModel):
    preview_token: str = Field(..., min_length=1, max_length=128)
    force: bool = False


class SnapshotItemIn(BaseModel):
    account: str = Field(..., min_length=1, max_length=80)
    kind: Literal["asset", "debt"]
    balance: float
    currency: str = "CNY"
    cny_amount: float | None = None
    note: str = ""


class SnapshotsUpsertIn(BaseModel):
    month: str = Field(..., pattern=r"^\d{4}-\d{2}$")
    items: list[SnapshotItemIn] = Field(..., min_length=1, max_length=50)


class BudgetItemIn(BaseModel):
    cat1: str = Field(..., min_length=1, max_length=60)
    amount: float = Field(..., ge=0)


class BudgetsUpsertIn(BaseModel):
    month: str = Field(default="default", pattern=r"^(default|\d{4}-\d{2})$")
    items: list[BudgetItemIn] = Field(..., min_length=1, max_length=50)


class TxnOverrideIn(BaseModel):
    txn_hash: str = Field(..., min_length=8, max_length=128)
    cat1: str | None = None
    cat2: str | None = None
    tag: str = ""
    note_extra: str = ""


def build_router(
    *,
    db_path: str | None = None,
    write_enabled: bool = False,
) -> APIRouter:
    """挂载财务模块路由。写路由仅在 ``write_enabled=True`` 时注册。"""
    target_db = db_path or DB_PATH
    router = APIRouter(prefix="/api/finance", tags=["finance"])

    @router.get("/months")
    def get_months() -> dict[str, Any]:
        def _load() -> dict[str, Any]:
            with readonly(target_db) as conn:
                months = list_available_months(conn)
                imports = list_finance_imports(conn, limit=12)
            return {
                "months": months,
                "latest": months[0] if months else None,
                "imports": imports,
            }

        return cached_read(("fin_months", db_sig(target_db)), _load)

    @router.get("/monthly")
    def get_monthly(month: str | None = None) -> dict[str, Any]:
        m_key = month.strip() if month else ""

        def _load() -> dict[str, Any]:
            with readonly(target_db) as conn:
                target = m_key or latest_transaction_month(conn)
                if not target:
                    return {"month": None, "summary": None, "cross": None, "markdown": ""}
                summary = compute_monthly_summary(conn, target)
                cross = compute_cross_insights(conn, target)
            return {
                "month": target,
                "summary": summary,
                "cross": cross,
                "markdown": render_monthly_markdown(summary, cross),
            }

        return cached_read(("fin_monthly", db_sig(target_db), m_key), _load)

    @router.get("/coach-prompt")
    def get_coach_prompt(month: str | None = None) -> dict[str, Any]:
        from ..reports.finance import build_monthly_coach_context

        m_key = month.strip() if month else ""

        def _load() -> dict[str, Any]:
            with readonly(target_db) as conn:
                target = m_key or latest_transaction_month(conn)
                if not target:
                    return {"month": None, "markdown": ""}
                md = build_monthly_coach_context(conn, target)
            return {"month": target, "markdown": md}

        return cached_read(("fin_coach", db_sig(target_db), m_key), _load)

    @router.get("/trend")
    def get_trend(
        months: int = Query(12, ge=1, le=36),
        end_month: str | None = None,
    ) -> dict[str, Any]:
        def _load() -> dict[str, Any]:
            with readonly(target_db) as conn:
                items = compute_monthly_trend(conn, months=months, end_month=end_month)
            return {"items": items}

        return cached_read(("fin_trend", db_sig(target_db), months, end_month or ""), _load)

    @router.get("/year")
    def get_year(year: int | None = Query(default=None, ge=2000, le=2100)) -> dict[str, Any]:
        def _load() -> dict[str, Any]:
            with readonly(target_db) as conn:
                years = list_available_years(conn)
                target_year = year if year is not None else (years[0] if years else 2026)
                data = compute_annual_summary(conn, target_year)
                data["available_years"] = years
            return data

        return cached_read(("fin_year", db_sig(target_db), year), _load)

    @router.get("/networth")
    def get_networth(
        months: int = Query(12, ge=1, le=60),
        target_months: int = Query(6, ge=1, le=36),
    ) -> dict[str, Any]:
        def _load() -> dict[str, Any]:
            with readonly(target_db) as conn:
                return compute_networth_series(conn, months=months, target_months=target_months)

        return cached_read(("fin_networth", db_sig(target_db), months, target_months), _load)

    @router.get("/diet")
    def get_diet(months: int = Query(3, ge=1, le=24)) -> dict[str, Any]:
        protein_target = PROFILE.get("macro_targets", {}).get("protein_g")

        def _load() -> dict[str, Any]:
            with readonly(target_db) as conn:
                return compute_diet_cost_health(conn, months=months, protein_target=protein_target)

        return cached_read(("fin_diet", db_sig(target_db), months, protein_target), _load)

    @router.get("/transactions")
    def get_transactions(
        month: str,
        cat1: str | None = None,
        txn_type: str | None = None,
        q: str | None = None,
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        with readonly(target_db) as conn:
            return query_transactions(
                conn,
                month=month,
                cat1=cat1,
                txn_type=txn_type,
                q=q,
                limit=limit,
                offset=offset,
            )

    @router.get("/snapshots")
    def get_snapshots(month: str | None = None) -> dict[str, Any]:
        with readonly(target_db) as conn:
            items = list_balance_snapshots(conn, month=month)
            nw = _net_worth_for_snapshots(conn, month)
            snap_month = str(items[0]["month"]) if items else (month.strip() if month else None)
        return {"month": snap_month, "items": items, "net_worth": nw}

    @router.get("/budgets")
    def get_budgets(month: str | None = None) -> dict[str, Any]:
        with readonly(target_db) as conn:
            target = month.strip() if month else (latest_transaction_month(conn) or "default")
            effective = get_effective_budgets(conn, target)
            default_budgets = list_raw_budgets(conn, "default")
            month_budgets = list_raw_budgets(conn, target) if target != "default" else {}
        return {
            "month": target,
            "effective": effective,
            "default_budgets": default_budgets,
            "month_budgets": month_budgets,
        }

    @router.post("/import/preview")
    def post_import_preview(body: FinanceImportPreviewIn) -> dict[str, Any]:
        fname = body.file_name.strip()
        if not fname.lower().endswith(".xlsx"):
            raise QueryError(400, "invalid_xlsx", "仅支持随手记导出的 .xlsx 文件")
        raw_bytes = _decode_base64_payload(body.data_base64)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir) / "upload.xlsx"
            tmp_path.write_bytes(raw_bytes)
            try:
                file_hash = compute_file_hash(tmp_path)
                parsed = parse_suishouji_xlsx(tmp_path)
            except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
                raise QueryError(400, "invalid_xlsx", f"解析 .xlsx 失败：{exc}") from exc

        with readonly(target_db) as conn:
            preview = preview_suishouji_rows(
                conn,
                file_hash=file_hash,
                file_name=fname,
                parsed=parsed,
            )

        now = time.time()
        token = secrets.token_urlsafe(24)
        expires_at = now + _PREVIEW_TTL_S
        with _preview_lock:
            _prune_previews(now)
            _preview_store[token] = {
                "file_hash": file_hash,
                "file_name": fname,
                "parsed": parsed,
                "expires_at": expires_at,
            }
        return {**preview, "preview_token": token, "expires_at": expires_at}

    if write_enabled:

        @router.post("/import/confirm")
        def post_import_confirm(body: FinanceImportConfirmIn) -> dict[str, Any]:
            now = time.time()
            with _preview_lock:
                entry = _preview_store.pop(body.preview_token, None)
            if entry is None or float(entry["expires_at"]) <= now:
                raise QueryError(400, "invalid_token", "预览已过期，请重新上传预览")
            with open_db(target_db, init=True) as conn:
                with conn:
                    res = apply_suishouji_rows(
                        conn,
                        file_hash=str(entry["file_hash"]),
                        file_name=str(entry["file_name"]),
                        parsed=entry["parsed"],
                        force=body.force,
                    )
            return res

        @router.post("/snapshots")
        def post_snapshots(body: SnapshotsUpsertIn) -> dict[str, Any]:
            saved: list[dict[str, Any]] = []
            with open_db(target_db, init=True) as conn:
                with conn:
                    for item in body.items:
                        saved.append(
                            upsert_balance_snapshot(
                                conn,
                                month=body.month,
                                account=item.account,
                                kind=item.kind,
                                balance=item.balance,
                                currency=item.currency,
                                cny_amount=item.cny_amount,
                                note=item.note,
                            )
                        )
                nw = _net_worth_for_snapshots(conn, body.month)
            return {"month": body.month, "saved": saved, "net_worth": nw}

        @router.post("/budgets")
        def post_budgets(body: BudgetsUpsertIn) -> dict[str, Any]:
            saved: list[dict[str, Any]] = []
            with open_db(target_db, init=True) as conn:
                with conn:
                    for item in body.items:
                        saved.append(
                            upsert_budget(
                                conn,
                                month=body.month,
                                cat1=item.cat1,
                                amount=item.amount,
                            )
                        )
                effective = get_effective_budgets(conn, body.month)
            return {"month": body.month, "saved": saved, "effective": effective}

        @router.post("/overrides")
        def post_override(body: TxnOverrideIn) -> dict[str, Any]:
            with open_db(target_db, init=True) as conn:
                with conn:
                    saved = upsert_override(
                        conn,
                        txn_hash=body.txn_hash,
                        cat1=body.cat1,
                        cat2=body.cat2,
                        tag=body.tag,
                        note_extra=body.note_extra,
                    )
            return saved

    return router
