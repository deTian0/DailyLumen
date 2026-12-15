"""P9.1: LLM payload preview / decide API."""
from __future__ import annotations

import tempfile
import unittest

from review_tool.api import llm_payload as lp
from review_tool.api.queries import QueryError
from review_tool.core.privacy_redact import default_redact_rules
from review_tool.integrations.llm.factory import PayloadRejected

HAVE_WEB = False
try:
    from fastapi.testclient import TestClient

    from review_tool.api.app import create_app
    from review_tool.api.routes_llm_payload import build_router

    HAVE_WEB = True
except Exception:
    pass

BASE = "http://127.0.0.1:8765"


class TestPayloadCore(unittest.TestCase):
    def setUp(self):
        lp.reset_store_for_tests()

    def test_redact_and_approve(self):
        preview = lp.build_redacted_preview(
            "联系 13800138000 与张三",
            purpose="vision",
            meta={"kind": "diet"},
            rules=default_redact_rules(terms=("张三",)),
        )
        self.assertIn("[PHONE]", preview["redacted"])
        self.assertIn("[REDACTED]", preview["redacted"])
        self.assertNotIn("13800138000", preview["redacted"])
        out = lp.decide_payload(preview["token"], approve=True)
        self.assertTrue(out["approved"])
        self.assertEqual(out["purpose"], "vision")

    def test_reject_raises(self):
        preview = lp.build_redacted_preview("hello")
        with self.assertRaises(PayloadRejected):
            lp.decide_payload(preview["token"], approve=False)

    def test_token_single_use(self):
        preview = lp.build_redacted_preview("hello")
        lp.decide_payload(preview["token"], approve=True)
        with self.assertRaises(QueryError) as cm:
            lp.decide_payload(preview["token"], approve=True)
        self.assertEqual(cm.exception.code, "token_invalid")


@unittest.skipUnless(HAVE_WEB, "web extra missing")
class TestPayloadHttp(unittest.TestCase):
    def setUp(self):
        lp.reset_store_for_tests()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        with open(f"{self.tmp.name}/index.html", "wb") as f:
            f.write(b"<html></html>")
        app = create_app(
            dist_dir=self.tmp.name,
            extra_routers=[build_router()],
        )
        self.client = TestClient(app, base_url=BASE)

    def test_preview_decide_roundtrip(self):
        r = self.client.post(
            "/api/llm/payload/preview",
            json={"text": "手机 13900001111", "purpose": "llm"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIn("[PHONE]", body["redacted"])
        d = self.client.post(
            "/api/llm/payload/decide",
            json={"token": body["token"], "approve": True},
        )
        self.assertEqual(d.status_code, 200, d.text)
        self.assertTrue(d.json()["approved"])

    def test_reject_403(self):
        r = self.client.post(
            "/api/llm/payload/preview",
            json={"text": "x"},
        )
        d = self.client.post(
            "/api/llm/payload/decide",
            json={"token": r.json()["token"], "approve": False},
        )
        self.assertEqual(d.status_code, 403)
        self.assertEqual(d.json()["error"]["code"], "payload_rejected")


if __name__ == "__main__":
    unittest.main()
