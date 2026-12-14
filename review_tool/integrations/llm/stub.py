"""测试桩 LLMProvider：不联网，可注入返回值。"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .base import LLMRequest, LLMResponse


class StubLLMProvider:
    """可注入的桩：默认返回固定文本 / 结构化 JSON。"""

    name = "stub"

    def __init__(
        self,
        *,
        text: str = "stub-ok",
        structured: dict[str, Any] | None = None,
        model: str = "stub-model",
        complete_fn: Callable[..., LLMResponse] | None = None,
        extract_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self._text = text
        self._structured = structured or {}
        self._model = model
        self._complete_fn = complete_fn
        self._extract_fn = extract_fn
        self.calls: list[str] = []

    def complete(self, request: LLMRequest, *, redact: bool = True) -> LLMResponse:
        self.calls.append("complete")
        if self._complete_fn is not None:
            return self._complete_fn(request, redact=redact)
        return LLMResponse(
            text=self._text,
            provider=self.name,
            model=request.model or self._model,
            usage={"prompt_tokens": 0, "completion_tokens": 0},
        )

    def extract_from_images(
        self,
        images: list[Any],
        *,
        template: Any,
        system: str,
    ) -> dict[str, Any]:
        self.calls.append("extract_from_images")
        if self._extract_fn is not None:
            return self._extract_fn(images, template=template, system=system)
        return dict(self._structured)
