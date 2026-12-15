"""P3.7: 合成夹具驱动的 vision 回归（禁止真实截图）。"""
from __future__ import annotations

import glob
import json
import os
import tempfile
import unittest
from unittest import mock

from review_tool.api.writes import vision as vw
from review_tool.integrations.llm.stub import StubLLMProvider
from review_tool.pipeline import vision_preview as vp
from review_tool.pipeline.vision_intake import (
    dedupe_images_by_hash,
    infer_preview_kind,
    run_vision_intake,
)
from tests.pipeline.test_vision_intake import _MIN_PNG, SAMPLE_MD

_FIX = os.path.join(os.path.dirname(__file__), "..", "fixtures", "vision")


def _load_cases() -> list[dict]:
    paths = sorted(glob.glob(os.path.join(_FIX, "*.json")))
    out = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            out.append(json.load(f))
    return out


class TestVisionFixtures(unittest.TestCase):
    def setUp(self):
        vp.clear_preview_store()

    def tearDown(self):
        vp.clear_preview_store()

    def test_fixture_dir_populated(self):
        cases = _load_cases()
        self.assertGreaterEqual(len(cases), 4)

    def test_structured_cases_via_build_preview(self):
        for case in _load_cases():
            with self.subTest(case=case["name"]):
                if case.get("classify"):
                    stub = StubLLMProvider(structured=case["classify"])
                    preview = vp.build_preview(stub, ["img"], day=case["day"])
                else:
                    preview = vp.build_preview(
                        StubLLMProvider(),
                        [],
                        day=case["day"],
                        kind=case["kind"],
                        structured=case["structured"],
                        total_sleep_alt=6.0667 if "sleep" in case["name"] else None,
                        legend_has_awake=True if "sleep" in case["name"] else None,
                    )
                self.assertEqual(preview["level"], case["expected_level"], case)
                self.assertEqual(preview["page_kind"], case["expected_page_kind"], case)
                if case["expected_level"] == "reject":
                    self.assertFalse(preview["can_confirm"])
                else:
                    self.assertTrue(preview["can_confirm"])

    def test_from_json_write_gated_by_reject(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = os.path.join(tmp, "2099-01-06.md")
            with open(md, "w", encoding="utf-8", newline="\n") as f:
                f.write(SAMPLE_MD)
            # reject：缺 bedtime
            with self.assertRaises(ValueError) as cm:
                run_vision_intake(
                    [],
                    "2099-01-06",
                    md_path=md,
                    write=True,
                    mode="workbuddy",
                    from_json={"睡眠时长_h": 6.5},
                    kind="mi-sleep",
                    skip_runlog=True,
                )
            self.assertIn("reject", str(cm.exception))
            # ok diet
            out = run_vision_intake(
                [],
                "2099-01-06",
                md_path=md,
                write=True,
                mode="workbuddy",
                from_json={"饮食热量_kcal": 1500, "日期": "2099-01-06"},
                kind="diet",
                skip_runlog=True,
            )
            self.assertTrue(out["written"])
            self.assertEqual(out["validation_level"], "ok")

    def test_hash_dedupe_skips_duplicate_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "a.png")
            b = os.path.join(tmp, "b.png")
            with open(a, "wb") as f:
                f.write(_MIN_PNG)
            with open(b, "wb") as f:
                f.write(_MIN_PNG)
            kept, skipped = dedupe_images_by_hash([a, b])
            self.assertEqual(kept, [a])
            self.assertEqual(len(skipped), 1)
            self.assertEqual(skipped[0]["duplicate_of"], a)

    def test_infer_preview_kind_partial_sleep(self):
        self.assertEqual(
            infer_preview_kind("auto", {"饮食热量_kcal": 1, "睡眠时长_h": 7}),
            "diet",
        )

    def test_intake_api_fixture_reject_and_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = os.path.join(tmp, "2099-01-06.md")
            with open(md, "w", encoding="utf-8", newline="\n") as f:
                f.write(SAMPLE_MD)
            with mock.patch(
                "review_tool.reports.llm_review.review_md_path",
                lambda _d: md,
            ):
                bad = vw.intake_preview(
                    day="2099-01-06",
                    kind="mi-sleep",
                    structured={"睡眠时长_h": 6.5},
                )
                self.assertEqual(bad["level"], "reject")
                ok = vw.intake_preview(
                    day="2099-01-06",
                    kind="diet",
                    structured={"饮食热量_kcal": 1600, "日期": "2099-01-06"},
                )
                self.assertEqual(ok["level"], "ok")
                self.assertTrue(ok["can_confirm"])


class TestVisionCliFromJson(unittest.TestCase):
    def test_show_payload_and_from_json_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = os.path.join(tmp, "2099-01-06.md")
            js = os.path.join(tmp, "fields.json")
            with open(md, "w", encoding="utf-8", newline="\n") as f:
                f.write(SAMPLE_MD)
            with open(js, "w", encoding="utf-8") as f:
                json.dump({"饮食热量_kcal": 1111, "日期": "2099-01-06"}, f)
            # dry-run path via run_vision_intake
            r = run_vision_intake(
                [],
                "2099-01-06",
                md_path=md,
                write=False,
                mode="workbuddy",
                from_json=js,
                kind="diet",
                show_payload=True,
                skip_runlog=True,
            )
            self.assertEqual(r["fields"].get("饮食热量_kcal"), 1111)
            self.assertFalse(r["written"])


if __name__ == "__main__":
    unittest.main()
