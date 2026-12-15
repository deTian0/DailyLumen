"""P9.1：LLM payload 预览 / 确认 API。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..integrations.llm.factory import PayloadRejected
from . import llm_payload as lp
from .queries import QueryError


class PayloadPreviewIn(BaseModel):
    text: str = Field(..., max_length=200_000)
    purpose: str = Field(default="llm", max_length=64)
    meta: dict[str, Any] = Field(default_factory=dict)


class PayloadDecideIn(BaseModel):
    token: str
    approve: bool


class PayloadPreviewOut(BaseModel):
    token: str
    redacted: str
    purpose: str
    meta: dict[str, Any]
    expires_in: int
    note: str


class PayloadDecideOut(BaseModel):
    approved: bool
    purpose: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)
    redacted_len: int = 0


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/llm/payload", tags=["llm-payload"])

    @router.post("/preview", response_model=PayloadPreviewOut)
    def post_preview(body: PayloadPreviewIn) -> dict[str, Any]:
        return lp.build_redacted_preview(
            body.text,
            purpose=body.purpose,
            meta=body.meta,
        )

    @router.post("/decide", response_model=PayloadDecideOut)
    def post_decide(body: PayloadDecideIn) -> dict[str, Any]:
        try:
            return lp.decide_payload(body.token, approve=body.approve)
        except PayloadRejected as e:
            raise QueryError(403, "payload_rejected", str(e) or "用户拒绝发送 LLM payload") from e

    @router.get("/last")
    def get_last() -> dict[str, str]:
        return lp.last_payload()

    return router
