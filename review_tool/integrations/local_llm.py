"""C7: 本地 OpenAI 兼容 LLM 客户端（Ollama / LM Studio 等）。

兼容薄封装：HTTP 走 ``integrations.llm.openai_compatible``；
保留隐私闸门与 ``chat_with_fallback`` 降级语义，不改变既有 CLI/调用方行为。
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from .llm.base import LLMRequest
from .llm.openai_compatible import OpenAICompatibleError, OpenAICompatibleProvider

DEFAULT_LOCAL_LLM_BASE_URL = "http://127.0.0.1:11434/v1"
DEFAULT_LOCAL_LLM_MODEL = "qwen2.5:7b"
DEFAULT_SENSITIVE_FIELDS = frozenset({
    "summary", "mood", "energy", "weight_kg", "waist_cm", "body_fat_pct",
})


class LocalLlmUnavailableError(RuntimeError):
    """本地模型服务不可达或响应异常。"""


def contains_sensitive_fields(
    payload: dict[str, Any] | Sequence[str],
    *,
    sensitive_fields: frozenset[str] = DEFAULT_SENSITIVE_FIELDS,
) -> list[str]:
    """检查待发送字段是否包含敏感字段，返回命中的敏感键列表。"""
    keys = payload.keys() if isinstance(payload, dict) else payload
    return sorted(k for k in keys if str(k) in sensitive_fields)


def ensure_provider_allowed(
    provider: str,
    fields: dict[str, Any] | Sequence[str],
    *,
    sensitive_fields: frozenset[str] = DEFAULT_SENSITIVE_FIELDS,
) -> None:
    """隐私闸门：含敏感字段时只允许 ``local`` 提供商，禁止外发远端模型。"""
    hits = contains_sensitive_fields(fields, sensitive_fields=sensitive_fields)
    if hits and provider != "local":
        raise PermissionError(
            f"隐私开关已拦截：字段 {hits} 仅允许使用本地模型（local），禁止发送至 {provider}"
        )


class LocalOpenAIClient:
    """兼容 OpenAI ``/v1/chat/completions`` 的本地推理客户端（Ollama 等）。"""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_LOCAL_LLM_BASE_URL,
        model: str = DEFAULT_LOCAL_LLM_MODEL,
        api_key: str = "ollama",
        timeout_s: float = 30.0,
        urlopen: Callable[..., Any] | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = timeout_s
        self._urlopen = urlopen
        self._provider = OpenAICompatibleProvider(
            base_url=self.base_url,
            model=self.model,
            api_key=self.api_key,
            timeout_s=self.timeout_s,
            provider_name="local",
            urlopen=urlopen,
            max_retries=1,
            use_breaker=False,
        )

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> str:
        try:
            resp = self._provider.complete(
                LLMRequest(
                    messages=tuple(messages),
                    model=self.model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            )
            return resp.text
        except OpenAICompatibleError as e:
            raise LocalLlmUnavailableError(
                f"本地模型调用失败（已可降级跳过）: {e}"
            ) from e


def chat_with_fallback(
    client: LocalOpenAIClient,
    messages: list[dict[str, Any]],
) -> str | None:
    """调用本地模型并在不可用时静默降级返回 ``None``，不阻塞主流程。"""
    try:
        return client.chat(messages)
    except LocalLlmUnavailableError:
        return None
