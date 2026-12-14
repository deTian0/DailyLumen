"""通用 OpenAI 兼容 chat completions 客户端（DeepSeek / 本地兼容端点共用）。

收敛 HTTP、重试与熔断；不改变现有 DeepSeek / local_llm 对外行为
（后者逐步改为薄封装调用本模块）。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from .._http import get_breaker, urlopen_with_retry
from .base import LLMRequest, LLMResponse

Opener = Callable[..., Any]


class OpenAICompatibleError(RuntimeError):
    """OpenAI 兼容端点调用失败。"""

    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


class OpenAICompatibleProvider:
    """``/v1/chat/completions`` 通用客户端，可作为 ``LLMProvider``。"""

    name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout_s: float = 60.0,
        provider_name: str | None = None,
        urlopen: Opener | None = None,
        max_retries: int = 2,
        use_breaker: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = timeout_s
        self.name = provider_name or self.name
        self._urlopen = urlopen
        self._max_retries = max_retries
        self._breaker = get_breaker(self.name) if use_breaker else None

    def _chat_url(self) -> str:
        root = self.base_url
        if root.endswith("/chat/completions"):
            return root
        return root + "/chat/completions"

    def _post_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(
            self._chat_url(), data=body, headers=headers, method="POST"
        )
        try:
            raw = urlopen_with_retry(
                req,
                timeout=self.timeout_s,
                urlopen=self._urlopen,
                max_retries=self._max_retries,
                breaker=self._breaker,
            )
            return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise OpenAICompatibleError(
                f"HTTP {e.code}: {e.reason}", status=e.code
            ) from e
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as e:
            raise OpenAICompatibleError(str(e)) from e

    def complete(self, request: LLMRequest, *, redact: bool = True) -> LLMResponse:
        # redact 由 factory 钩子在调用前处理；此处只发请求
        _ = redact
        model = request.model or self.model
        data = self._post_chat({
            "model": model,
            "messages": list(request.messages),
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        })
        try:
            text = str(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as e:
            raise OpenAICompatibleError(f"响应缺少 choices.message.content: {e}") from e
        usage_raw = data.get("usage")
        usage = dict(usage_raw) if isinstance(usage_raw, dict) else {}
        return LLMResponse(
            text=text,
            provider=self.name,
            model=str(data.get("model") or model),
            usage=dict(usage),
        )

    def extract_from_images(
        self,
        images: list[Any],
        *,
        template: Any,
        system: str,
    ) -> dict[str, Any]:
        """通用端点默认不直接读图；由 DeepSeek / 专用路径覆盖。

        ``images`` 元素可为 data URL 字符串或 ``{"mime":..., "data_url":...}``。
        """
        content: list[dict[str, Any]] = [{"type": "text", "text": system}]
        for img in images:
            if isinstance(img, str):
                url = img
            elif isinstance(img, dict):
                url = str(img.get("data_url") or img.get("url") or "")
            else:
                continue
            if not url:
                continue
            content.append({"type": "image_url", "image_url": {"url": url}})
        kind = getattr(template, "kind", None) or "auto"
        resp = self.complete(
            LLMRequest(
                messages=(
                    {"role": "system", "content": system},
                    {"role": "user", "content": content},
                ),
                meta={"template_kind": kind},
            )
        )
        text = resp.text.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[4:].lstrip()
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise OpenAICompatibleError(f"读图结果不是 JSON: {e}") from e
        if not isinstance(data, dict):
            raise OpenAICompatibleError("读图结果须为 JSON object")
        return data


def deepseek_preset(
    *,
    api_key: str,
    base_url: str = "https://api.deepseek.com/v1",
    model: str = "deepseek-chat",
    timeout_s: float = 60.0,
    urlopen: Opener | None = None,
) -> OpenAICompatibleProvider:
    """DeepSeek 作为 openai_compatible 预设。"""
    return OpenAICompatibleProvider(
        base_url=base_url,
        model=model,
        api_key=api_key,
        timeout_s=timeout_s,
        provider_name="deepseek",
        urlopen=urlopen,
    )
