"""按配置构造 LLMProvider，串入脱敏与 payload 预览钩子。"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ...core.privacy_redact import RedactRules, default_redact_rules, redact
from .base import LLMProvider, LLMRequest, LLMResponse
from .openai_compatible import OpenAICompatibleProvider, deepseek_preset
from .stub import StubLLMProvider
from .workbuddy import WorkbuddyProvider

ConfirmFn = Callable[[str], bool]


@dataclass
class ProviderConfig:
    provider: str = "workbuddy"  # workbuddy / openai_compatible / deepseek / stub
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    timeout_s: float = 60.0
    redact_enabled: bool = True
    confirm_payload: bool = True
    redact_rules: RedactRules = field(default_factory=default_redact_rules)


class PayloadRejected(RuntimeError):
    """用户在 payload 预览时拒绝发送。"""


class RedactingProvider:
    """包装任意 LLMProvider：发送前脱敏，可选确认预览。"""

    def __init__(
        self,
        inner: LLMProvider,
        *,
        rules: RedactRules,
        redact_enabled: bool = True,
        confirm_payload: bool = False,
        confirm_fn: ConfirmFn | None = None,
        last_payload_holder: dict[str, str] | None = None,
    ) -> None:
        self._inner = inner
        self.name = getattr(inner, "name", "wrapped")
        self._rules = rules
        self._redact_enabled = redact_enabled
        self._confirm_payload = confirm_payload
        self._confirm_fn = confirm_fn
        self._last_payload = last_payload_holder if last_payload_holder is not None else {}

    def _prepare_messages(
        self, messages: Sequence[dict[str, Any]]
    ) -> tuple[dict[str, Any], ...]:
        out: list[dict[str, Any]] = []
        for m in messages:
            item = dict(m)
            content = item.get("content")
            if self._redact_enabled and isinstance(content, str):
                item["content"] = redact(content, self._rules)
            elif self._redact_enabled and isinstance(content, list):
                new_parts = []
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text":
                        p = dict(part)
                        p["text"] = redact(str(p.get("text", "")), self._rules)
                        new_parts.append(p)
                    else:
                        new_parts.append(part)
                item["content"] = new_parts
            out.append(item)
        return tuple(out)

    def complete(self, request: LLMRequest, *, redact: bool = True) -> LLMResponse:
        msgs = self._prepare_messages(request.messages) if redact else request.messages
        preview = "\n".join(
            f"{m.get('role')}: {m.get('content')!s}" for m in msgs
        )
        self._last_payload["text"] = preview
        if self._confirm_payload:
            ok = True if self._confirm_fn is None else bool(self._confirm_fn(preview))
            if not ok:
                raise PayloadRejected("用户拒绝发送 LLM payload")
        wrapped = LLMRequest(
            messages=msgs,
            model=request.model,
            temperature=request.temperature,
            max_tokens=request.max_tokens,
            meta=dict(request.meta),
        )
        return self._inner.complete(wrapped, redact=False)

    def extract_from_images(
        self,
        images: list[Any],
        *,
        template: Any,
        system: str,
    ) -> dict[str, Any]:
        sys_text = redact(system, self._rules) if self._redact_enabled else system
        self._last_payload["text"] = sys_text
        if self._confirm_payload:
            ok = True if self._confirm_fn is None else bool(self._confirm_fn(sys_text))
            if not ok:
                raise PayloadRejected("用户拒绝发送 LLM payload")
        return self._inner.extract_from_images(
            images, template=template, system=sys_text
        )


def build_provider(
    cfg: ProviderConfig,
    *,
    confirm_fn: ConfirmFn | None = None,
    last_payload_holder: dict[str, str] | None = None,
    urlopen=None,
) -> LLMProvider:
    """按 ``cfg.provider`` 构造并包装脱敏/预览钩子。"""
    key = (cfg.provider or "workbuddy").strip().lower()
    if key in {"workbuddy", "host"}:
        inner: LLMProvider = WorkbuddyProvider(model=cfg.model or "workbuddy-host")
    elif key == "stub":
        inner = StubLLMProvider(model=cfg.model or "stub-model")
    elif key == "deepseek":
        if not cfg.api_key:
            raise ValueError("openai_compatible/deepseek 需要 api_key（仅来自 local/.env）")
        inner = deepseek_preset(
            api_key=cfg.api_key,
            base_url=cfg.base_url or "https://api.deepseek.com/v1",
            model=cfg.model or "deepseek-chat",
            timeout_s=cfg.timeout_s,
            urlopen=urlopen,
        )
    elif key in {"openai_compatible", "openai", "local"}:
        if not cfg.base_url:
            raise ValueError("openai_compatible 需要 base_url")
        inner = OpenAICompatibleProvider(
            base_url=cfg.base_url,
            model=cfg.model or "gpt-4o-mini",
            api_key=cfg.api_key,
            timeout_s=cfg.timeout_s,
            provider_name=key,
            urlopen=urlopen,
        )
    else:
        raise ValueError(f"未知 LLM_PROVIDER: {cfg.provider!r}")

    return RedactingProvider(
        inner,
        rules=cfg.redact_rules,
        redact_enabled=cfg.redact_enabled,
        confirm_payload=cfg.confirm_payload,
        confirm_fn=confirm_fn,
        last_payload_holder=last_payload_holder,
    )
