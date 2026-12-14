"""LLMProvider 协议与请求/响应数据类（无网络 I/O）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class LLMRequest:
    """一次补全 / 读图请求的描述（脱敏前由上层处理）。"""

    messages: tuple[dict[str, Any], ...]
    model: str | None = None
    temperature: float = 0.2
    max_tokens: int = 2048
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LLMResponse:
    """Provider 返回；``raw`` 仅供调试，runlog 不得落原文。"""

    text: str
    provider: str
    model: str
    usage: dict[str, Any] = field(default_factory=dict)
    structured: dict[str, Any] | None = None


@runtime_checkable
class LLMProvider(Protocol):
    """统一接入层协议。"""

    name: str

    def complete(self, request: LLMRequest, *, redact: bool = True) -> LLMResponse:
        """文本补全。"""
        ...

    def extract_from_images(
        self,
        images: list[Any],
        *,
        template: Any,
        system: str,
    ) -> dict[str, Any]:
        """读图抽取结构化 JSON（键为契约/模板字段）。"""
        ...
