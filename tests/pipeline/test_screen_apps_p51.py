"""P5.1: screen-apps 解析 / 合计校验 / 落库。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.core.records import Record, SourceKind
from review_tool.core.vision_parse import parse_app_usage_rows
from review_tool.core.vision_templates import SCREEN_TIME_APP_LIST
from review_tool.core.vision_validate import Level, validate_records
from review_tool.integrations.llm.stub import StubLLMProvider
from review_tool.pipeline.vision_intake import infer_preview_kind
from review_tool.pipeline.vision_preview import build_preview, clear_preview_store
from review_tool.storage.app_usage_repo import load_app_usage, replace_app_usage
from review_tool.storage.db import init_db


def _r(field, value, **kw):
    base = {
        "date": "2026-12-11",
        "field": field,
        "value": value,
        "unit": kw.pop("unit", None),
        "source_kind": SourceKind.SCREENSHOT,
        "source_name": "t",
        "confidence": 0.9,
    }
    base.update(kw)
    return Record(**base)


class TestParseAppRows(unittest.TestCase):
    def test_json_and_list(self):
        rows = parse_app_usage_rows('[{"app_name":"微信","minutes":30}]')
        self.assertEqual(rows, [{"app_name": "微信", "minutes": 30.0}])
        rows2 = parse_app_usage_rows([{"name": "抖音", "minutes": "12"}])
        self.assertEqual(rows2[0]["app_name"], "抖音")
        self.assertEqual(rows2[0]["minutes"], 12.0)

    def test_skips_bad(self):
        self.assertEqual(parse_app_usage_rows("not-json"), [])
        self.assertEqual(parse_app_usage_rows([{"app_name": "", "minutes": 1}]), [])
        self.assertEqual(parse_app_usage_rows([{"app_name": "A", "minutes": -1}]), [])

    def test_python_repr_from_structured(self):
        raw = str([{"app_name": "抖音", "minutes": 297}])
        self.assertEqual(parse_app_usage_rows(raw), [{"app_name": "抖音", "minutes": 297.0}])


class TestAppSumValidate(unittest.TestCase):
    def test_sum_exceeds_is_partial_warn(self):
        """「应用使用限制」页明细可超总屏，降级 warn + partial 而非拒绝入库。"""
        recs = [
            _r("phone_h", 1.0, unit="h"),
            _r("app_usage", '[{"app_name":"A","minutes":40},{"app_name":"B","minutes":40}]'),
        ]
        report = validate_records(
            recs, SCREEN_TIME_APP_LIST,
            shot_date="2026-12-11", today="2026-12-14",
            page_kind="screen_time_app_list",
        )
        self.assertEqual(report.level, Level.WARN)
        self.assertIn("app_sum_exceeds_total", report.codes())
        self.assertIn("partial_day", report.codes())

    def test_preview_sum_exceeds_can_confirm_as_partial(self):
        structured = {
            "phone_h": 5.38,
            "app_usage": [{"app_name": "抖音", "minutes": 297}, {"app_name": "微信", "minutes": 134}],
        }
        out = build_preview(
            StubLLMProvider(structured=structured),
            [],
            day="2026-12-11",
            kind="screen-apps",
            structured=structured,
        )
        self.assertTrue(out["can_confirm"])
        self.assertEqual(out["level"], "warn")
        self.assertIn("app_sum_exceeds_total", {f["code"] for f in out["findings"]})
        self.assertTrue(all(r["is_partial"] for r in out["app_rows"]))

    def test_sum_ok_still_partial_warn(self):
        recs = [
            _r("phone_h", 2.0, unit="h"),
            _r("app_usage", '[{"app_name":"A","minutes":40},{"app_name":"B","minutes":40}]'),
        ]
        report = validate_records(
            recs, SCREEN_TIME_APP_LIST,
            shot_date="2026-12-11", today="2026-12-14",
            page_kind="screen_time_app_list",
        )
        self.assertEqual(report.level, Level.WARN)
        self.assertIn("partial_day", report.codes())
        self.assertNotIn("app_sum_exceeds_total", report.codes())


class TestPreviewAppRows(unittest.TestCase):
    def tearDown(self):
        clear_preview_store()

    def test_infer_and_preview_rows(self):
        structured = {
            "phone_h": 2.0,
            "app_usage": [{"app_name": "微信", "minutes": 50}],
        }
        self.assertEqual(infer_preview_kind("auto", structured), "screen-apps")
        out = build_preview(
            StubLLMProvider(structured=structured),
            [],
            day="2026-12-11",
            kind="screen-apps",
            structured=structured,
        )
        self.assertEqual(out["page_kind"], "screen_apps")
        self.assertEqual(len(out["app_rows"]), 1)
        self.assertTrue(out["app_rows"][0]["is_partial"])
        self.assertTrue(out["can_confirm"])


class TestConfirmWritesAppUsage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        self.conn = init_db(self.db)
        self.md = os.path.join(self.tmp.name, "2026-12-11.md")
        with open(self.md, "w", encoding="utf-8", newline="\n") as f:
            f.write(
                "# 每日复盘 · 2026-12-11（星期五）\n\n"
                "## 附录 · 系统数据\n\n```data\n日期: 2026-12-11\n手机屏幕_h:\n```\n"
            )
        clear_preview_store()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()
        clear_preview_store()

    def test_confirm_inserts_and_partial_skips_complete(self):
        from unittest import mock

        from review_tool.api.writes import vision as vw

        structured = {
            "phone_h": 2.0,
            "app_usage": [{"app_name": "微信", "minutes": 30}],
        }
        preview = build_preview(
            StubLLMProvider(structured=structured),
            [],
            day="2026-12-11",
            kind="screen-apps",
            structured=structured,
        )
        with mock.patch.object(vw, "md_path", return_value=self.md):
            out = vw.confirm_intake_preview(
                preview_token=preview["preview_token"],
                db_path=self.db,
            )
        self.assertIsNotNone(out.get("app_usage"))
        self.assertEqual(out["app_usage"]["inserted"], 1)
        rows = load_app_usage(self.conn, date="2026-12-11")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["app_name"], "微信")
        self.assertEqual(int(rows[0]["is_partial"]), 1)

        # 先写入完整数据，再 partial 应跳过
        replace_app_usage(
            self.conn,
            "2026-12-11",
            [{"app_name": "完整App", "minutes": 10, "is_partial": False}],
            "screenshot",
        )
        self.conn.commit()
        second_preview = build_preview(
            StubLLMProvider(structured=structured),
            [],
            day="2026-12-11",
            kind="screen-apps",
            structured=structured,
        )
        with mock.patch.object(vw, "md_path", return_value=self.md):
            out2 = vw.confirm_intake_preview(
                preview_token=second_preview["preview_token"],
                db_path=self.db,
            )
        self.assertEqual(out2["app_usage"]["skipped"], 1)
        names = {r["app_name"] for r in load_app_usage(self.conn, date="2026-12-11")}
        self.assertEqual(names, {"完整App"})


if __name__ == "__main__":
    unittest.main()
