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


class CircuitOpenError(urllib.error.URLError):
    """集成熔断打开：连续失败过多，暂停请求一段时间。"""

    def __init__(self, name: str, retry_after_s: float):
        super().__init__(f"集成「{name}」已熔断，{retry_after_s:.0f}s 后重试")
        self.name = name
        self.retry_after_s = retry_after_s


class CircuitBreaker:
    """线程安全轻量化熔断器（E2）：连续失败达到 threshold 次后打开 cooldown_s 秒。"""

    def __init__(
        self,
        name: str,
        *,
        threshold: int = 3,
        cooldown_s: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.name = name
        self.threshold = max(1, threshold)
        self.cooldown_s = max(1.0, cooldown_s)
        self._clock = clock
        self._failures = 0
        self._open_until = 0.0

    @property
    def state(self) -> str:
        if self._failures >= self.threshold and self._clock() < self._open_until:
            return "open"
        return "closed"

    def before_call(self) -> None:
        now = self._clock()
        if self._failures >= self.threshold and now < self._open_until:
            raise CircuitOpenError(self.name, self._open_until - now)

    def record_success(self) -> None:
        self._failures = 0
        self._open_until = 0.0

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.threshold:
            self._open_until = self._clock() + self.cooldown_s

    def snapshot(self) -> dict[str, Any]:
        now = self._clock()
        rem = max(0.0, self._open_until - now) if self.state == "open" else 0.0
        return {
            "name": self.name,
            "state": self.state,
            "failures": self._failures,
            "threshold": self.threshold,
            "cooldown_remaining_s": round(rem, 1),
        }


_BREAKERS: dict[str, CircuitBreaker] = {}


def get_breaker(name: str) -> CircuitBreaker:
    if name not in _BREAKERS:
        _BREAKERS[name] = CircuitBreaker(name)
    return _BREAKERS[name]


def all_breaker_snapshots() -> list[dict[str, Any]]:
    return [b.snapshot() for b in _BREAKERS.values()]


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
    breaker: CircuitBreaker | None = None,
) -> bytes:
    """执行 urllib 请求并返回响应字节；遇可重试错误按退避重试，支持熔断器。"""
    opener = urlopen or urllib.request.urlopen
    if breaker is not None:
        breaker.before_call()
    for attempt in range(max_retries + 1):
        try:
            with opener(req, timeout=timeout) as resp:
                data = resp.read()
            if breaker is not None:
                breaker.record_success()
            return data
        except urllib.error.HTTPError as e:
            if e.code not in retry_statuses or attempt >= max_retries:
                if breaker is not None:
                    breaker.record_failure()
                raise
            sleep(retry_wait_seconds(e, attempt, max_wait_s=max_wait_s))
        except (urllib.error.URLError, TimeoutError, http.client.IncompleteRead):
            if not retry_network or attempt >= max_retries:
                if breaker is not None:
                    breaker.record_failure()
                raise
            sleep(min(0.5 * (2 ** attempt), max_wait_s))
    raise AssertionError("unreachable")  # pragma: no cover
