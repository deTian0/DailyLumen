"""LLM 发送前 payload 预览令牌（P9.1）。

与 WriteFlow token 独立：只负责「脱敏后给人看 → 批准/拒绝」，不写盘。
拒绝时抛 ``PayloadRejected``（与 factory 同名语义）。
"""
from __future__ import annotations

import secrets
import threading
import time
from typing import Any

from ..core.privacy_redact import RedactRules, default_redact_rules, redact
from ..integrations.llm.factory import PayloadRejected
from .queries import QueryError

TOKEN_TTL_S = 300
MAX_TOKENS = 64

# re-export for callers / tests
__all__ = [
    "PayloadPreviewStore",
    "PayloadRejected",
    "build_redacted_preview",
    "decide_payload",
    "default_redact_rules",
    "last_payload",
    "reset_store_for_tests",
]


class PayloadPreviewStore:
    """一次性 payload 预览令牌。"""

    def __init__(self, ttl_s: float = TOKEN_TTL_S, clock=time.monotonic):
        self._ttl = ttl_s
        self._clock = clock
        self._items: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def issue(self, payload: dict[str, Any]) -> str:
        tok = secrets.token_urlsafe(24)
        with self._lock:
            now = self._clock()
            self._items = {k: v for k, v in self._items.items() if v[0] > now}
            while len(self._items) >= MAX_TOKENS:
                oldest = next(iter(self._items))
                self._items.pop(oldest, None)
            self._items[tok] = (now + self._ttl, dict(payload))
        return tok

    def peek(self, token: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._items.get(token or "")
        if item is None:
            return None
        exp, payload = item
        if exp <= self._clock():
            return None
        return dict(payload)

    def take(self, token: str) -> dict[str, Any]:
        with self._lock:
            item = self._items.pop(token or "", None)
        if item is None:
            raise QueryError(409, "token_invalid", "payload 预览已失效或已使用，请重新预览")
        exp, payload = item
        if exp <= self._clock():
            raise QueryError(409, "token_expired", "payload 预览已过期（5 分钟），请重新预览")
        return payload


_STORE = PayloadPreviewStore()
_LAST: dict[str, str] = {}


def reset_store_for_tests() -> None:
    global _STORE, _LAST
    _STORE = PayloadPreviewStore()
    _LAST = {}


def build_redacted_preview(
    text: str,
    *,
    purpose: str = "llm",
    meta: dict[str, Any] | None = None,
    rules: RedactRules | None = None,
) -> dict[str, Any]:
    """脱敏 + 发令牌；原文不落返回（只回 redacted）。"""
    rules = rules or default_redact_rules()
    redacted = redact(text or "", rules)
    _LAST["text"] = redacted
    _LAST["purpose"] = purpose
    tok = _STORE.issue({
        "redacted": redacted,
        "purpose": purpose,
        "meta": dict(meta or {}),
        "approved": False,
    })
    return {
        "token": tok,
        "redacted": redacted,
        "purpose": purpose,
        "meta": dict(meta or {}),
        "expires_in": TOKEN_TTL_S,
        "note": "已脱敏；确认后才会继续发往第三方；拒绝即 PayloadRejected。",
    }


def decide_payload(token: str, *, approve: bool) -> dict[str, Any]:
    """批准或拒绝。拒绝 → PayloadRejected；批准消费令牌并返回摘要。"""
    if not approve:
        # 仍消费，避免重放
        try:
            _STORE.take(token)
        except QueryError:
            pass
        raise PayloadRejected("用户拒绝发送 LLM payload")
    data = _STORE.take(token)
    return {
        "approved": True,
        "purpose": data.get("purpose"),
        "meta": data.get("meta") or {},
        "redacted_len": len(str(data.get("redacted") or "")),
    }


def last_payload() -> dict[str, str]:
    return dict(_LAST)
