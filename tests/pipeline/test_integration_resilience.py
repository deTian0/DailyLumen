"""E2: 外部调用指数退避重试、熔断器与降级测试。"""
from __future__ import annotations

import io
import unittest
import urllib.error
import urllib.request

from review_tool.integrations._http import (
    CircuitBreaker,
    CircuitOpenError,
    urlopen_with_retry,
)
from review_tool.integrations.last_error import integration_health_status


class _FakeResp:
    def __init__(self, body: bytes):
        self._buf = io.BytesIO(body)

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


class TestIntegrationResilience(unittest.TestCase):
    def test_circuit_breaker_opens_after_threshold_and_recovers(self):
        now = {"t": 100.0}
        br = CircuitBreaker("clickup", threshold=3, cooldown_s=30.0, clock=lambda: now["t"])
        req = urllib.request.Request("http://127.0.0.1/test")

        def fail_open(_req, timeout=5):
            raise urllib.error.URLError("down")

        # 连续失败 3 次后熔断打开
        for _ in range(3):
            with self.assertRaises(urllib.error.URLError):
                urlopen_with_retry(req, timeout=1.0, urlopen=fail_open, sleep=lambda _s: None, max_retries=0, breaker=br)
        self.assertEqual(br.state, "open")

        # 冷却期内直接拒绝发网（CircuitOpenError）
        called = {"n": 0}

        def should_not_run(_req, timeout=5):
            called["n"] += 1
            return _FakeResp(b"ok")

        with self.assertRaises(CircuitOpenError):
            urlopen_with_retry(req, timeout=1.0, urlopen=should_not_run, breaker=br)
        self.assertEqual(called["n"], 0)

        # 冷却期过后自动恢复并清零计数
        now["t"] += 35.0
        self.assertEqual(br.state, "closed")
        data = urlopen_with_retry(req, timeout=1.0, urlopen=lambda _r, timeout=5: _FakeResp(b"ok"), breaker=br)
        self.assertEqual(data, b"ok")
        self.assertEqual(br.snapshot()["failures"], 0)

    def test_integration_health_status_returns_structured_summary(self):
        st = integration_health_status()
        self.assertIn("breakers", st)
        self.assertIn("last_error", st)


if __name__ == "__main__":
    unittest.main()
