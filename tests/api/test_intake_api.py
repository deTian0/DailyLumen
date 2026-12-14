"""P3.5: /api/intake/preview + confirm（preview_token、reject 闸门、冲突默认不覆盖）。"""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from review_tool.api.queries import QueryError
from review_tool.api.writes import vision as vw
from review_tool.pipeline import vision_preview as vp
from tests.pipeline.test_vision_intake import SAMPLE_MD

VDAY = "2099-01-06"


class TestIntakePreviewConfirm(unittest.TestCase):
    def setUp(self):
        vp.clear_preview_store()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.md = os.path.join(self.dir, f"{VDAY}.md")
        with open(self.md, "w", encoding="utf-8", newline="\n") as f:
            f.write(SAMPLE_MD)
        for target in (
            "review_tool.reports.llm_review.review_md_path",
            "review_tool.pipeline.keepstrong_sync.review_md_path",
        ):
            p = mock.patch(target, lambda _d, _md=self.md: _md)
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        vp.clear_preview_store()
        self.tmp.cleanup()

    def test_structured_preview_and_confirm(self):
        preview = vw.intake_preview(
            day=VDAY,
            kind="diet",
            structured={"饮食热量_kcal": 1850, "碳水_g": 200},
        )
        self.assertTrue(preview["can_confirm"])
        self.assertEqual(preview["level"], "ok")
        self.assertIn("preview_token", preview)
        token = preview["preview_token"]

        out = vw.confirm_intake_preview(preview_token=token)
        self.assertTrue(out["written"])
        with open(self.md, encoding="utf-8") as f:
            body = f.read()
        self.assertIn("饮食热量_kcal: 1850", body)
        self.assertIn("碳水_g: 200", body)

        with self.assertRaises(QueryError) as cm:
            vw.confirm_intake_preview(preview_token=token)
        self.assertEqual(cm.exception.code, "token_invalid")

    def test_reject_cannot_confirm(self):
        preview = vw.intake_preview(
            day=VDAY,
            kind="mi-sleep",
            structured={"睡眠时长_h": 6.5},  # 缺 bedtime → reject
        )
        self.assertEqual(preview["level"], "reject")
        self.assertFalse(preview["can_confirm"])
        with self.assertRaises(QueryError) as cm:
            vw.confirm_intake_preview(preview_token=preview["preview_token"])
        self.assertEqual(cm.exception.code, "validation_reject")
        self.assertIsNotNone(vp.peek_preview(preview["preview_token"]))

    def test_token_expiry(self):
        preview = vw.intake_preview(
            day=VDAY,
            kind="diet",
            structured={"饮食热量_kcal": 1000},
        )
        token = preview["preview_token"]
        bundle = vp.peek_preview(token)
        assert bundle is not None
        bundle.expires_at = bundle.created_at - 1
        with self.assertRaises(QueryError) as cm:
            vw.confirm_intake_preview(preview_token=token)
        self.assertEqual(cm.exception.code, "token_invalid")

    def test_conflict_keeps_existing_by_default(self):
        preview = vw.intake_preview(
            day=VDAY,
            kind="mi-sleep",
            structured={
                "日期": VDAY,
                "睡眠时长_h": 8.0,
                "入睡时间": "23:00",
            },
        )
        self.assertTrue(preview["can_confirm"])
        self.assertTrue(
            any(c.get("field") == "sleep_h" for c in preview.get("conflicts") or []),
            preview.get("conflicts"),
        )
        out = vw.confirm_intake_preview(preview_token=preview["preview_token"])
        with open(self.md, encoding="utf-8") as f:
            body = f.read()
        self.assertIn("睡眠时长_h: 6.5", body)
        self.assertNotIn("睡眠时长_h: 8", body)
        self.assertIn("入睡时间", body)
        self.assertTrue(out["written"] or "入睡时间" in body)


@unittest.skipUnless(
    __import__("importlib").util.find_spec("fastapi") is not None,
    "需要 fastapi",
)
class TestIntakeRoutes(unittest.TestCase):
    def setUp(self):
        vp.clear_preview_store()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.md = os.path.join(self.dir, f"{VDAY}.md")
        with open(self.md, "w", encoding="utf-8", newline="\n") as f:
            f.write(SAMPLE_MD)
        for target in (
            "review_tool.reports.llm_review.review_md_path",
            "review_tool.pipeline.keepstrong_sync.review_md_path",
        ):
            p = mock.patch(target, lambda _d, _md=self.md: _md)
            p.start()
            self.addCleanup(p.stop)

        from fastapi.testclient import TestClient

        from review_tool.api.app import create_app
        from review_tool.api.routes_intake import build_router

        r = build_router(write_enabled=True)
        self.tc = TestClient(
            create_app(dist_dir=self.dir, write_enabled=True, extra_routers=[r]),
            base_url="http://127.0.0.1",
        )

    def tearDown(self):
        vp.clear_preview_store()
        self.tmp.cleanup()

    def test_http_preview_confirm(self):
        p = self.tc.post(
            "/api/intake/preview",
            json={
                "date": VDAY,
                "kind": "diet",
                "structured": {"饮食热量_kcal": 1700},
            },
        )
        self.assertEqual(p.status_code, 200, p.text)
        body = p.json()
        self.assertTrue(body["can_confirm"])
        c = self.tc.post(
            "/api/intake/confirm",
            json={"preview_token": body["preview_token"]},
        )
        self.assertEqual(c.status_code, 200, c.text)
        self.assertTrue(c.json()["written"])

    def test_http_reject(self):
        p = self.tc.post(
            "/api/intake/preview",
            json={
                "date": VDAY,
                "kind": "mi-sleep",
                "structured": {"睡眠时长_h": 5},
            },
        )
        self.assertEqual(p.status_code, 200, p.text)
        self.assertEqual(p.json()["level"], "reject")
        c = self.tc.post(
            "/api/intake/confirm",
            json={"preview_token": p.json()["preview_token"]},
        )
        self.assertEqual(c.status_code, 422)


if __name__ == "__main__":
    unittest.main()
