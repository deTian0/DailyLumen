"""E1: 统一结构化日志（JSON 可选）与 API 请求 ID 上下文。

红线：日志绝不包含 API key / token / authorization / 复盘正文内容。
"""
from __future__ import annotations

import contextvars
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any

_REQUEST_ID: contextvars.ContextVar[str] = contextvars.ContextVar("dailylumen_request_id", default="-")

_REDACT_RE = re.compile(
    r"(bearer\s+[A-Za-z0-9._-]+|sk-[A-Za-z0-9_-]{8,}|pk_[A-Za-z0-9_-]{8,})",
    re.I,
)


def set_request_id(req_id: str | None = None) -> str:
    rid = (req_id or "").strip()[:48] or uuid.uuid4().hex[:12]
    _REQUEST_ID.set(rid)
    return rid


def get_request_id() -> str:
    return _REQUEST_ID.get()


def sanitize_log_text(text: str) -> str:
    return _REDACT_RE.sub("[REDACTED]", text or "")


class JsonLogFormatter(logging.Formatter):
    """输出单行 JSON 结构化日志，自动附带 request_id 并脱敏。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": get_request_id(),
            "msg": sanitize_log_text(record.getMessage()),
        }
        for key in ("integration", "op", "duration_ms", "ok", "status_code", "method", "path"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        return json.dumps(payload, ensure_ascii=False)


def get_logger(name: str = "dailylumen", *, json_format: bool = False) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            JsonLogFormatter()
            if json_format
            else logging.Formatter("%(asctime)s [%(levelname)s] %(name)s %(message)s")
        )
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


def log_integration_call(
    integration: str,
    op: str,
    *,
    duration_ms: float,
    ok: bool,
    status_code: int | None = None,
    logger: logging.Logger | None = None,
) -> None:
    """统一记录第三方集成调用耗时与成败（不含请求体、密钥与正文）。"""
    lg = logger or get_logger("dailylumen.integrations")
    lg.info(
        "integration=%s op=%s ok=%s duration_ms=%.1f",
        integration,
        op,
        ok,
        duration_ms,
        extra={
            "integration": integration,
            "op": op,
            "duration_ms": round(duration_ms, 1),
            "ok": ok,
            "status_code": status_code,
        },
    )
