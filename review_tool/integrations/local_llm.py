"""C7: 本地 OpenAI 兼容 LLM 客户端（Ollama / LM Studio 等，纯标准库实现）。

- 与 DeepSeek 共享统一的 ``chat(...) -> str`` 文本接口；
- 隐私开关：标记为敏感的字段（默认含体重/腰围/复盘正文/心情/精力等）只允许走本地模型，禁止发送给远端 API；
- 本地服务不可用时优雅降级（返回 ``None`` 或交由调用方走无 LLM 路径），绝不阻塞主流程。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any

from ._http import urlopen_with_retry

DEFAULT_LOCAL_LLM_BASE_URL = "http://127.0.0.1:11434/v1"
DEFAULT_LOCAL_LLM_MODEL = "qwen2.5:7b"
DEFAULT_SENSITIVE_FIELDS = frozenset({"summary", "mood", "energy", "weight_kg", "waist_cm", "body_fat_pct"})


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

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> str:
        url = f"{self.base_url}/chat/completions"
        body = json.dumps({
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            raw = urlopen_with_retry(
                req,
                timeout=self.timeout_s,
                urlopen=self._urlopen,
                max_retries=1,
            )
            data = json.loads(raw.decode("utf-8"))
            return str(data["choices"][0]["message"]["content"])
        except (urllib.error.URLError, urllib.error.HTTPError, KeyError, IndexError, ValueError, TimeoutError) as e:
            raise LocalLlmUnavailableError(f"本地模型调用失败（已可降级跳过）: {e}") from e


def chat_with_fallback(
    client: LocalOpenAIClient,
    messages: list[dict[str, Any]],
) -> str | None:
    """调用本地模型并在不可用时静默降级返回 ``None``，不阻塞主流程。"""
    try:
        return client.chat(messages)
    except LocalLlmUnavailableError:
        return None
