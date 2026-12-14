"""E1: 结构化日志、请求 ID 贯穿与密钥脱敏测试。"""
from __future__ import annotations

import json
import logging
import tempfile
import unittest

from fastapi.testclient import TestClient

from review_tool.api.app import create_app
from review_tool.logging_cfg import (
    JsonLogFormatter,
    log_integration_call,
    sanitize_log_text,
    set_request_id,
)


class TestStructuredLogging(unittest.TestCase):
    def test_json_formatter_includes_request_id_and_redacts_secrets(self):
        set_request_id("req-abc-123")
        fmt = JsonLogFormatter()
        rec = logging.LogRecord(
            name="dailylumen.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Bearer secret_tok_999 failed with sk-1234567890ab",
            args=(),
            exc_info=None,
        )
        out = json.loads(fmt.format(rec))
        self.assertEqual(out["request_id"], "req-abc-123")
        self.assertNotIn("secret_tok_999", out["msg"])
        self.assertNotIn("sk-1234567890ab", out["msg"])
        self.assertIn("[REDACTED]", out["msg"])
        self.assertEqual(sanitize_log_text("ok"), "ok")

    def test_log_integration_call_captures_duration_and_ok(self):
        records: list[logging.LogRecord] = []

        class _MemHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        lg = logging.getLogger("test.integ.e1")
        lg.handlers = [_MemHandler()]
        lg.setLevel(logging.INFO)
        log_integration_call("clickup", "fetch_tasks", duration_ms=42.7, ok=True, status_code=200, logger=lg)
        self.assertEqual(len(records), 1)
        out = json.loads(JsonLogFormatter().format(records[0]))
        self.assertEqual(out["integration"], "clickup")
        self.assertEqual(out["op"], "fetch_tasks")
        self.assertEqual(out["duration_ms"], 42.7)
        self.assertTrue(out["ok"])

    def test_api_propagates_x_request_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(dist_dir=tmp)
            client = TestClient(app, base_url="http://127.0.0.1")
            r1 = client.get("/api/ping", headers={"X-Request-Id": "trace-e1-99"})
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r1.headers.get("x-request-id"), "trace-e1-99")

            r2 = client.get("/api/ping")
            self.assertEqual(r2.status_code, 200)
            self.assertTrue(r2.headers.get("x-request-id"))


if __name__ == "__main__":
    unittest.main()
