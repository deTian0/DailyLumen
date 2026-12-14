"""共享 HTTP 重试辅助（供 ClickUp / WeRead 等标准库 urllib 客户端复用）。

特点：
- 仅依赖 Python 标准库（满足核心层零第三方依赖约定）；
- 支持 429（解析 Retry-After / X-RateLimit-Reset，带上限封顶防长挂起）与 5xx / 网络瞬断重试；
- 可注入 ``urlopen`` 与 ``sleep`` 便于离线单元测试。
"""
from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_WAIT_S = 60.0


def retry_wait_seconds(
    err: urllib.error.HTTPError,
    attempt: int,
    *,
    base_backoff_s: float = 1.0,
    max_wait_s: float = MAX_RETRY_WAIT_S,
) -> float:
    """从 Retry-After / X-RateLimit-Reset 推导等待秒数，回退为指数退避并封顶。"""
    headers = getattr(err, "headers", None)
    if headers:
        ra = headers.get("Retry-After")
        if ra:
            try:
                return min(max(float(ra), 0.1), max_wait_s)
            except ValueError:
                pass
        reset = headers.get("X-RateLimit-Reset")
        if reset:
            try:
                delta = float(reset) - time.time()
                if delta > 0:
                    return min(max(delta, 0.5), max_wait_s)
            except ValueError:
                pass
    return min(base_backoff_s * (2 ** attempt), max_wait_s)


def urlopen_with_retry(
    req: urllib.request.Request,
    *,
    timeout: float,
    urlopen: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    max_retries: int = 2,
    retry_statuses: frozenset[int] = RETRYABLE_STATUSES,
    retry_network: bool = True,
    max_wait_s: float = MAX_RETRY_WAIT_S,
) -> bytes:
    """执行 urllib 请求并返回响应字节；遇可重试错误按退避重试。"""
    opener = urlopen or urllib.request.urlopen
    for attempt in range(max_retries + 1):
        try:
            with opener(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code not in retry_statuses or attempt >= max_retries:
                raise
            sleep(retry_wait_seconds(e, attempt, max_wait_s=max_wait_s))
        except (urllib.error.URLError, TimeoutError, http.client.IncompleteRead):
            if not retry_network or attempt >= max_retries:
                raise
            sleep(min(0.5 * (2 ** attempt), max_wait_s))
    raise AssertionError("unreachable")  # pragma: no cover
