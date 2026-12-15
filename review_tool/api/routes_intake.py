"""截图/结构化 intake：预览令牌 + 确认写 md（P3.5）。

- ``POST /api/intake/preview``：图片或结构化 JSON → 校验预览 + 一次性 ``preview_token``（**不写**）。
- ``POST /api/intake/confirm``：消费令牌 + 可选字段编辑 → **服务端重校验**，``reject`` 拒绝；只写 md 数据块。

pydantic 模型仅在本层；写盘经 ``writes/vision.confirm_intake_preview``。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .writes import vision as vision_writes


class UploadIn(BaseModel):
    name: str | None = None
    data: str = Field(..., max_length=12_000_000)


class IntakePreviewIn(BaseModel):
    date: str
    kind: str = "auto"
    uploads: list[UploadIn] = Field(default_factory=list, max_length=6)
    inbox: list[str] = Field(default_factory=list, max_length=20)
    structured: dict[str, Any] | None = None
    shot_date: str | None = None
    shot_hour: int | None = None


class IntakeConfirmIn(BaseModel):
    preview_token: str
    fields: dict[str, Any] | None = None  # 用户编辑后的字段（英/中文键均可）
    override_conflicts: list[str] = Field(default_factory=list)


class IntakePreviewOut(BaseModel):
    preview_token: str
    expires_at: float
    page_kind: str
    classify_confidence: float
    level: str
    findings: list[dict[str, str]]
    records: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]
    raw_fields: dict[str, Any]
    can_confirm: bool
    day: str
    app_rows: list[dict[str, Any]] = Field(default_factory=list)


class IntakeConfirmOut(BaseModel):
    written: bool
    changed: bool
    day: str
    page_kind: str
    level: str
    fields: dict[str, Any]
    diff_lines: list[str]
    pending_review: bool
    next: str
    app_usage: dict[str, Any] | None = None


def build_router(
    *,
    db_path: str | None = None,
    client=None,
    mode: str | None = None,
    write_enabled: bool = False,
) -> APIRouter:
    """挂载 intake 路由。``confirm`` 仅在 ``write_enabled`` 时注册。"""
    router = APIRouter(prefix="/api/intake", tags=["intake"])

    @router.post("/preview", response_model=IntakePreviewOut)
    def post_preview(body: IntakePreviewIn) -> dict[str, Any]:
        return vision_writes.intake_preview(
            day=body.date,
            kind=body.kind,
            uploads=[u.model_dump() for u in body.uploads],
            inbox=list(body.inbox),
            structured=body.structured,
            shot_date=body.shot_date,
            shot_hour=body.shot_hour,
            client=client,
            mode=mode,
        )

    if write_enabled:

        @router.post("/confirm", response_model=IntakeConfirmOut)
        def post_confirm(body: IntakeConfirmIn) -> dict[str, Any]:
            return vision_writes.confirm_intake_preview(
                preview_token=body.preview_token,
                fields=body.fields,
                override_conflicts=list(body.override_conflicts),
                db_path=db_path,
            )

    return router
