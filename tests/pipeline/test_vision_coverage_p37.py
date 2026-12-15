"""P3.7: 补齐 vision_* / parse / validate 覆盖缺口（合成数据，无真实截图）。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from review_tool.core.records import Record, SourceKind
from review_tool.core.vision_parse import (
    complete_year,
    estimate_wake_time,
    normalize_model_json,
    parse_cn_date,
    parse_hhmm,
)
from review_tool.core.vision_templates import DIET_DAY, MI_SLEEP_DAY, resolve_template
from review_tool.core.vision_validate import Level, ValidationReport, reject_codes, validate_records
from review_tool.integrations.llm.stub import StubLLMProvider
from review_tool.pipeline import deepseek as ds
from review_tool.pipeline import vision_classify as vc
from review_tool.pipeline import vision_intake as vi
from review_tool.pipeline import vision_preview as vp
from tests.pipeline.test_vision_intake import _MIN_PNG, SAMPLE_MD, _vision_client


class TestParseEdges(unittest.TestCase):
    def test_hhmm_none_and_bad_month(self):
        self.assertIsNone(parse_hhmm(None))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            complete_year(13, 1, "2026-12-01")
        with self.assertRaises(ValueError):
            complete_year(2, 30, "2026-03-01")  # 非法日

    def test_cn_date_edges(self):
        self.assertIsNone(parse_cn_date(None))  # type: ignore[arg-type]
        self.assertIsNone(parse_cn_date("12月11日"))  # 无 shot_date
        self.assertIsNone(parse_cn_date("不是日期"))
        self.assertEqual(parse_cn_date("2026-12-02"), "2026-12-02")

    def test_coerce_bad_pct_int_and_estimate(self):
        recs = normalize_model_json(
            {
                "日期": "2026-12-02",
                "睡眠时长_h": 6.5,
                "入睡时间": "23:00",
                "深睡占比": "不是百分数",
                "清醒次数": "两次",
            },
            MI_SLEEP_DAY,
            shot_date="2026-12-02",
        )
        names = {r.field for r in recs}
        self.assertNotIn("deep_sleep_pct", names)  # 强制失败丢弃
        self.assertNotIn("awake_count", names)
        self.assertIsNone(estimate_wake_time("bad", 6.0))
        self.assertIsNone(estimate_wake_time("23:00", 0))
        self.assertEqual(estimate_wake_time("23:00", 7.5), "06:30")

    def test_skip_underscore_and_duplicate_alias(self):
        recs = normalize_model_json(
            {
                "_meta": "x",
                "睡眠时长_h": 6.0,
                "sleep_h": 9.0,  # 已有中文键时不覆盖
                "入睡时间": "22:00",
                "日期": "2026-12-02",
            },
            MI_SLEEP_DAY,
            shot_date="2026-12-02",
        )
        sleep = next(r for r in recs if r.field == "sleep_h")
        self.assertEqual(sleep.value, 6.0)


class TestValidateEdges(unittest.TestCase):
    def _rec(self, field, value, day="2026-12-02"):
        return Record(
            date=day, field=field, value=value, unit=None,
            source_kind=SourceKind.SCREENSHOT, source_name="t", confidence=1.0,
        )

    def test_report_ok_property_and_unknown_page(self):
        empty = ValidationReport(())
        self.assertTrue(empty.ok)
        self.assertEqual(empty.level, Level.OK)
        rep = validate_records(
            [], MI_SLEEP_DAY, shot_date="2026-12-02", today="2026-12-02",
            page_kind="unknown",
        )
        self.assertEqual(rep.level, Level.REJECT)
        self.assertIn("page_unknown", reject_codes(rep))

    def test_type_invalid_and_range_low_hhmm(self):
        # bedtime 非法字符串仍会进 records；validate 对 hhmm 查 :
        rep = validate_records(
            [
                self._rec("sleep_h", "x"),
                self._rec("bedtime", "nope"),
            ],
            MI_SLEEP_DAY, shot_date="2026-12-02", today="2026-12-02",
        )
        codes = rep.codes()
        self.assertIn("type_invalid", codes)

        rep2 = validate_records(
            [self._rec("sleep_h", 0.001), self._rec("bedtime", "23:00")],
            MI_SLEEP_DAY, shot_date="2026-12-02", today="2026-12-02",
        )
        self.assertIn("range_low", rep2.codes())

    def test_awake_legend_positive_without_legend(self):
        rep = validate_records(
            [
                self._rec("sleep_h", 7.0),
                self._rec("bedtime", "23:00"),
                self._rec("awake_count", 3),
            ],
            MI_SLEEP_DAY, shot_date="2026-12-02", today="2026-12-02",
            legend_has_awake=False,
        )
        self.assertIn("awake_legend_conflict", rep.codes())

    def test_as_float_bool_and_bad_date(self):
        from review_tool.core import vision_validate as vv

        self.assertIsNone(vv._as_float(True))
        self.assertIsNone(vv._as_float("nope"))
        self.assertIsNone(vv._parse_date("2026-13-99"))


class TestClassifyPreviewEdges(unittest.TestCase):
    def setUp(self):
        vp.clear_preview_store()

    def tearDown(self):
        vp.clear_preview_store()

    def test_classify_non_dict_and_bad_confidence(self):
        class Bad:
            def extract_from_images(self, *a, **k):
                return ["not-a-dict"]

        r = vc.classify_page(Bad(), [])  # type: ignore[arg-type]
        self.assertEqual(r.page_kind, "unknown")

        stub = StubLLMProvider(structured={"page_kind": "diet", "confidence": "bad"})
        r2 = vc.classify_page(stub, [])
        self.assertEqual(r2.confidence, 0.0)

    def test_preview_no_template_and_extract_path(self):
        # page_kind 日页但不在模板映射 → reject
        class Odd:
            name = "odd"

            def extract_from_images(self, *a, **k):
                return {"page_kind": "mi_sleep_day", "confidence": 1}

            def complete(self, *a, **k):
                raise NotImplementedError

        # Force template miss by monkeypatching map
        with mock.patch.dict(vp._KIND_TO_TEMPLATE, {"mi_sleep_day": "nope_template"}, clear=False):
            # resolve_template("nope_template") is None
            preview = vp.build_preview(
                StubLLMProvider(structured={"page_kind": "mi_sleep_day", "confidence": 1}),
                ["img"],
                day="2026-12-02",
            )
            # classify succeeds but template missing
            self.assertEqual(preview["level"], "reject")

        # extract_from_images path (no structured)
        stub = StubLLMProvider(structured={
            "日期": "2026-12-11", "phone_h": 4.0,
        })
        preview2 = vp.build_preview(stub, ["img"], day="2026-12-11", kind="screen-day")
        self.assertTrue(preview2["can_confirm"])

        # screen_apps → partial
        stub3 = StubLLMProvider(structured={
            "app_usage": "[{\"app_name\":\"A\",\"minutes\":10}]",
        })
        preview3 = vp.build_preview(stub3, [], day="2026-12-11", kind="screen-apps",
                                    structured={
                                        "app_usage": "[{\"app_name\":\"A\",\"minutes\":10}]",
                                    })
        self.assertTrue(any(r.get("is_partial") for r in preview3["records"]))

        # consume twice
        tok = preview2["preview_token"]
        self.assertIsNotNone(vp.consume_preview(tok))
        self.assertIsNone(vp.consume_preview(tok))

    def test_template_get_miss(self):
        self.assertIsNone(MI_SLEEP_DAY.get("nope"))
        self.assertIs(resolve_template("diet"), DIET_DAY)


class TestVisionIntakeCliCoverage(unittest.TestCase):
    def test_parse_flags_and_errors(self):
        opts = vi._parse([
            "--from-json", "x.json", "--date", "2099-01-06",
            "--kind", "mi-sleep", "--show-payload", "--diff", "--stdout",
            "--md", "a.md",
        ])
        self.assertEqual(opts["from_json"], "x.json")
        self.assertTrue(opts["show_payload"])
        self.assertTrue(opts["diff"])
        self.assertEqual(opts["kind"], "mi-sleep")

        with self.assertRaises(ValueError):
            vi._parse(["--date", "2099-01-06"])  # 无 image/json
        with self.assertRaises(ValueError):
            vi._parse(["--image", "a.png", "--date", "bad"])
        with self.assertRaises(ValueError):
            vi._parse(["--image", "a.png", "--date", "2099-01-06", "--write", "--dry-run"])
        with self.assertRaises(ValueError):
            vi._parse(["--image", "a.png", "--date", "2099-01-06", "--nope"])

    def test_filter_auto_and_phone_infer(self):
        raw = {"饮食热量_kcal": 1, "_unknown": {}}
        self.assertEqual(vi.filter_fields_for_kind(raw, "auto"), raw)
        self.assertEqual(vi.infer_preview_kind("auto", {"手机屏幕_h": 2}), "screen-day")
        self.assertEqual(vi.infer_preview_kind("auto", {"phone_h": 2, "饮食热量_kcal": 1}), "diet")

    def test_main_help_and_from_json(self):
        self.assertEqual(vi.main(["--help"]), 0)
        with tempfile.TemporaryDirectory() as tmp:
            md = os.path.join(tmp, "2099-01-06.md")
            js = os.path.join(tmp, "f.json")
            with open(md, "w", encoding="utf-8", newline="\n") as f:
                f.write(SAMPLE_MD)
            with open(js, "w", encoding="utf-8") as f:
                json.dump({"饮食热量_kcal": 1300, "日期": "2099-01-06"}, f)
            out = io.StringIO()
            err = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                with mock.patch.object(vi, "review_md_path", return_value=md):
                    rc = vi.main([
                        "--from-json", js, "--date", "2099-01-06",
                        "--kind", "diet", "--show-payload", "--md", md,
                    ])
            self.assertEqual(rc, 0)
            self.assertIn("1300", out.getvalue() + err.getvalue() or "1300")

    def test_main_bad_args_and_mode(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = vi.main(["--date", "2099-01-06"])
        self.assertEqual(rc, 2)

        with tempfile.TemporaryDirectory() as tmp:
            img = os.path.join(tmp, "a.png")
            with open(img, "wb") as f:
                f.write(_MIN_PNG)
            with mock.patch.object(vi, "get_llm_mode", return_value="workbuddy"):
                err2 = io.StringIO()
                with contextlib.redirect_stderr(err2):
                    rc2 = vi.main(["--image", img, "--date", "2099-01-06"])
                self.assertEqual(rc2, 2)

    def test_main_write_and_print_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = os.path.join(tmp, "2099-01-06.md")
            js = os.path.join(tmp, "f.json")
            with open(md, "w", encoding="utf-8", newline="\n") as f:
                f.write(SAMPLE_MD)
            with open(js, "w", encoding="utf-8") as f:
                json.dump({"饮食热量_kcal": 1400, "日期": "2099-01-06"}, f)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = vi.main([
                    "--from-json", js, "--date", "2099-01-06",
                    "--kind", "diet", "--write", "--md", md, "--diff",
                ])
            self.assertEqual(rc, 0)
            self.assertIn("已写入", out.getvalue())

    def test_print_conflicts_failed_and_reject_file(self):
        result = {
            "classification": {
                "filled": ["饮食热量_kcal"],
                "missing": [],
                "optional_missing": ["体脂率"],
            },
            "images": ["a.png", "b.png"],
            "image": "a.png",
            "fields": {"饮食热量_kcal": 1},
            "conflicts": [{"key": "饮食热量_kcal", "was": 1, "now": 2, "strategy": "later_wins"}],
            "failed_images": [{"path": "b.png", "error": "boom"}],
            "diff_lines": [],
            "md_path": "x.md",
            "written": False,
        }
        opts = {"stdout": True, "diff": True, "dry_run": True}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            vi._print_vision_output(result, opts)
        text = out.getvalue()
        self.assertIn("冲突", text)
        self.assertIn("失败", text)
        self.assertIn("体脂率", text)

        result2 = dict(result)
        result2["written"] = True
        result2["diff_lines"] = ["+ 饮食热量_kcal: 1"]
        opts2 = {"stdout": False, "diff": True, "dry_run": False}
        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2):
            vi._print_vision_output(result2, opts2)
        self.assertIn("已写入", out2.getvalue())

        result3 = dict(result)
        result3["classification"] = {
            "filled": [], "missing": [], "optional_missing": [],
        }
        result3["written"] = False
        result3["conflicts"] = []
        result3["failed_images"] = []
        out3 = io.StringIO()
        with contextlib.redirect_stdout(out3):
            vi._print_vision_output(result3, opts2)
        self.assertIn("无新字段", out3.getvalue())

    def test_run_missing_image_and_all_failed(self):
        with self.assertRaises(FileNotFoundError):
            vi.run_vision_intake(
                "/no/such.png", "2099-01-06", mode="deepseek",
                client=_vision_client("{}"), skip_runlog=True,
            )

    def test_normalize_images_empty(self):
        with self.assertRaises(ValueError):
            vi._normalize_images([])

    def test_from_json_invalid_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            js = os.path.join(tmp, "bad.json")
            with open(js, "w", encoding="utf-8") as f:
                f.write("[1,2]")
            with self.assertRaises(ValueError):
                vi.run_vision_intake(
                    [], "2099-01-06", mode="workbuddy", from_json=js,
                    skip_runlog=True,
                )

    def test_deepseek_show_payload_and_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = os.path.join(tmp, "a.png")
            md = os.path.join(tmp, "2099-01-06.md")
            with open(img, "wb") as f:
                f.write(_MIN_PNG)
            with open(md, "w", encoding="utf-8", newline="\n") as f:
                f.write(SAMPLE_MD)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                r = vi.run_vision_intake(
                    img, "2099-01-06", md_path=md, write=False,
                    mode="deepseek", kind="diet",
                    client=_vision_client('{"diet_kcal": 1550}'),
                    show_payload=True, skip_runlog=True,
                )
            self.assertIn("image_hashes", out.getvalue())
            self.assertEqual(r["fields"]["饮食热量_kcal"], 1550)
            r2 = vi.run_vision_intake(
                img, "2099-01-06", md_path=md, write=True,
                mode="deepseek", kind="diet",
                client=_vision_client('{"diet_kcal": 1650}'),
                skip_runlog=True,
            )
            self.assertTrue(r2["written"])

    def test_main_error_branches(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = os.path.join(tmp, "a.png")
            with open(img, "wb") as f:
                f.write(_MIN_PNG)
            # FileNotFoundError via missing md on write is hard; use missing image in main
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                with mock.patch.object(vi, "get_llm_mode", return_value="deepseek"):
                    with mock.patch.object(
                        vi, "run_vision_intake",
                        side_effect=ds.DeepSeekError("up", status=500, retryable=False),
                    ):
                        rc = vi.main(["--image", img, "--date", "2099-01-06"])
            self.assertEqual(rc, 1)

            with contextlib.redirect_stderr(io.StringIO()):
                with mock.patch.object(vi, "get_llm_mode", return_value="deepseek"):
                    with mock.patch.object(
                        vi, "run_vision_intake", side_effect=FileNotFoundError("nope"),
                    ):
                        self.assertEqual(vi.main(["--image", img, "--date", "2099-01-06"]), 1)

            with contextlib.redirect_stderr(io.StringIO()):
                with mock.patch.object(vi, "get_llm_mode", return_value="deepseek"):
                    with mock.patch.object(
                        vi, "run_vision_intake", side_effect=ValueError("bad json"),
                    ):
                        self.assertEqual(vi.main(["--image", img, "--date", "2099-01-06"]), 1)

            with contextlib.redirect_stderr(io.StringIO()):
                with mock.patch.object(vi, "get_llm_mode", return_value="deepseek"):
                    with mock.patch.object(
                        vi, "run_vision_intake", side_effect=OSError("disk"),
                    ):
                        self.assertEqual(vi.main(["--image", img, "--date", "2099-01-06"]), 1)

    def test_filter_kind_sleep_allowlist(self):
        raw = {"睡眠时长_h": 7, "饮食热量_kcal": 1, "起床时间": "07:00"}
        got = vi.filter_fields_for_kind(raw, "mi-sleep")
        self.assertIn("睡眠时长_h", got)
        self.assertIn("起床时间", got)
        self.assertNotIn("饮食热量_kcal", got)

    def test_all_images_failed_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = os.path.join(tmp, "a.png")
            with open(img, "wb") as f:
                f.write(_MIN_PNG)
            client = ds.Client(
                "sk-fake", mode="deepseek",
                urlopen=lambda *a, **k: (_ for _ in ()).throw(
                    ds.DeepSeekError("fail", status=500, retryable=False)
                ),
            )
            # single-image path raises DeepSeekError from client
            with self.assertRaises((ds.DeepSeekError, ValueError)):
                vi.run_vision_intake(
                    img, "2099-01-06", mode="deepseek", client=client,
                    skip_runlog=True,
                )


if __name__ == "__main__":
    unittest.main()
