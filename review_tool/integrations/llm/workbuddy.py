"""WorkBuddy 宿主通道：不联网，只接收宿主提交的结构化 JSON。"""
from __future__ import annotations

from typing import Any

from .base import LLMRequest, LLMResponse


class WorkbuddyProvider:
    """宿主读图后通过 CLI/API 提交结构化 JSON；本 provider 不发 HTTP。"""

    name = "workbuddy"

    def __init__(self, *, model: str = "workbuddy-host") -> None:
        self.model = model

    def complete(self, request: LLMRequest, *, redact: bool = True) -> LLMResponse:
        _ = redact
        # 宿主模式：若 messages 末条已是 JSON 文本则原样返回，否则提示应走 --from-json
        last = request.messages[-1] if request.messages else {}
        content = last.get("content", "")
        if isinstance(content, str) and content.strip():
            text = content
        else:
            text = ""
        return LLMResponse(
            text=text,
            provider=self.name,
            model=request.model or self.model,
            usage={},
        )

    def extract_from_images(
        self,
        images: list[Any],
        *,
        template: Any,
        system: str,
    ) -> dict[str, Any]:
        raise RuntimeError(
            "workbuddy 模式不联网读图：请由宿主 Agent 读图后，"
            "通过 --from-json / API 提交结构化 JSON，再走同一套校验"
        )

    def accept_structured(self, data: dict[str, Any]) -> dict[str, Any]:
        """校验宿主 JSON 为 object 后原样返回（字段归一在 core.vision_parse）。"""
        if not isinstance(data, dict):
            raise TypeError("workbuddy 结构化输入须为 JSON object")
        return dict(data)
