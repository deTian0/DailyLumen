"""P0.4: validate_records 范围/一致性/跨日/partial。"""
from __future__ import annotations

import unittest

from review_tool.core.records import Record, SourceKind
from review_tool.core.vision_templates import (
    DIET_DAY,
    MI_SLEEP_DAY,
    SCREEN_TIME_APP_LIST,
    SCREEN_TIME_DAY,
)
from review_tool.core.vision_validate import Level, validate_records


def _r(field: str, value, **kwargs) -> Record:
    base = {
        "date": "2026-12-02",
        "field": field,
        "value": value,
        "unit": None,
        "source_kind": SourceKind.SCREENSHOT,
        "source_name": "fixture",
        "confidence": 0.9,
    }
    base.update(kwargs)
    return Record(**base)


def _sleep_ok() -> list[Record]:
    return [
        _r("date", "2026-12-02"),
        _r("sleep_h", 6.07, unit="h"),
        _r("bedtime", "01:22"),
        _r("deep_sleep_pct", 20.0, unit="%"),
        _r("awake_count", 2),
        _r("sleep_quality", 61),
    ]


class TestValidateSleep(unittest.TestCase):
    def test_ok(self):
        report = validate_records(
            _sleep_ok(), MI_SLEEP_DAY,
            shot_date="2026-12-03", today="2026-12-14",
            total_sleep_alt=6.07, legend_has_awake=True,
        )
        self.assertEqual(report.level, Level.OK)

    def test_range_reject(self):
        recs = _sleep_ok()
        recs = [r if r.field != "sleep_h" else _r("sleep_h", 16.0, unit="h") for r in recs]
        report = validate_records(
            recs, MI_SLEEP_DAY, shot_date="2026-12-03", today="2026-12-14",
        )
        self.assertEqual(report.level, Level.REJECT)
        self.assertIn("range_high", report.codes())

    def test_sleep_total_mismatch(self):
        report = validate_records(
            _sleep_ok(), MI_SLEEP_DAY,
            shot_date="2026-12-03", today="2026-12-14",
            total_sleep_alt=7.5,
        )
        self.assertEqual(report.level, Level.REJECT)
        self.assertIn("sleep_total_mismatch", report.codes())

    def test_awake_legend_warn(self):
        recs = [r if r.field != "awake_count" else _r("awake_count", 0) for r in _sleep_ok()]
        report = validate_records(
            recs, MI_SLEEP_DAY,
            shot_date="2026-12-03", today="2026-12-14",
            legend_has_awake=True,
        )
        self.assertEqual(report.level, Level.WARN)
        self.assertIn("awake_legend_conflict", report.codes())

    def test_date_after_shot_reject(self):
        recs = [r if r.field != "date" else _r("date", "2026-12-10") for r in _sleep_ok()]
        # also fix Record.date field on others — validate uses date Record value
        report = validate_records(
            recs, MI_SLEEP_DAY,
            shot_date="2026-12-03", today="2026-12-14",
        )
        self.assertEqual(report.level, Level.REJECT)
        self.assertIn("date_after_shot", report.codes())

    def test_suspicious_sleep_warn(self):
        recs = [r if r.field != "sleep_h" else _r("sleep_h", 2.5, unit="h") for r in _sleep_ok()]
        report = validate_records(
            recs, MI_SLEEP_DAY, shot_date="2026-12-03", today="2026-12-14",
        )
        # 2.5 is within hard max but <3 → suspicious warn; also > min 0.01
        self.assertIn(report.level, {Level.WARN, Level.REJECT})
        self.assertTrue("suspicious_sleep" in report.codes() or "range_low" in report.codes())

    def test_low_efficiency_warn(self):
        recs = _sleep_ok() + [_r("sleep_efficiency_pct", 42.0, unit="%")]
        report = validate_records(
            recs, MI_SLEEP_DAY, shot_date="2026-12-03", today="2026-12-14",
        )
        self.assertEqual(report.level, Level.WARN)
        self.assertIn("low_sleep_efficiency", report.codes())

    def test_efficiency_mismatch_warn(self):
        # 在床 6h（01:22→07:22），睡眠 6.07h → 期望效率 ≈100；给 70 → mismatch
        recs = _sleep_ok() + [
            _r("wake_time", "07:22"),
            _r("sleep_efficiency_pct", 70.0, unit="%"),
        ]
        report = validate_records(
            recs, MI_SLEEP_DAY, shot_date="2026-12-03", today="2026-12-14",
        )
        self.assertIn("efficiency_mismatch", report.codes())

    def test_efficiency_no_recompute_without_wake(self):
        recs = _sleep_ok() + [_r("sleep_efficiency_pct", 89.0, unit="%")]
        report = validate_records(
            recs, MI_SLEEP_DAY, shot_date="2026-12-03", today="2026-12-14",
            total_sleep_alt=6.07, legend_has_awake=True,
        )
        self.assertNotIn("efficiency_mismatch", report.codes())
        self.assertEqual(report.level, Level.OK)

    def test_bedtime_dev_out_of_range_suspicious(self):
        recs = _sleep_ok() + [_r("bedtime_dev_min", 240)]
        report = validate_records(
            recs, MI_SLEEP_DAY, shot_date="2026-12-03", today="2026-12-14",
        )
        self.assertEqual(report.level, Level.WARN)
        self.assertIn("suspicious_bedtime_dev", report.codes())

    def test_required_missing(self):
        recs = [r for r in _sleep_ok() if r.field != "bedtime"]
        report = validate_records(
            recs, MI_SLEEP_DAY, shot_date="2026-12-03", today="2026-12-14",
        )
        self.assertEqual(report.level, Level.REJECT)
        self.assertIn("required_missing", report.codes())

    def test_week_page_reject(self):
        report = validate_records(
            _sleep_ok(), MI_SLEEP_DAY,
            shot_date="2026-12-03", today="2026-12-14",
            page_kind="mi_sleep_week",
        )
        self.assertEqual(report.level, Level.REJECT)
        self.assertIn("page_not_day", report.codes())


class TestValidateScreen(unittest.TestCase):
    def test_partial_before_20(self):
        recs = [
            _r("date", "2026-12-11"),
            _r("phone_h", 5.0, unit="h"),
        ]
        report = validate_records(
            recs, SCREEN_TIME_DAY,
            shot_date="2026-12-11", today="2026-12-14",
            shot_hour=11,
        )
        self.assertEqual(report.level, Level.WARN)
        self.assertIn("partial_day", report.codes())

    def test_suspicious_phone(self):
        recs = [
            _r("date", "2026-12-11"),
            _r("phone_h", 17.5, unit="h"),
        ]
        report = validate_records(
            recs, SCREEN_TIME_DAY,
            shot_date="2026-12-12", today="2026-12-14",
            shot_hour=22,
        )
        self.assertEqual(report.level, Level.WARN)
        self.assertIn("suspicious_phone", report.codes())

    def test_app_list_partial(self):
        recs = [
            _r("app_usage", "[]"),
            _r("phone_h", 3.0, unit="h"),
        ]
        report = validate_records(
            recs, SCREEN_TIME_APP_LIST,
            shot_date="2026-12-11", today="2026-12-14",
        )
        self.assertEqual(report.level, Level.WARN)
        self.assertIn("partial_day", report.codes())

    def test_conflict_existing(self):
        recs = [
            _r("date", "2026-12-11"),
            _r("phone_h", 9.0, unit="h"),
        ]
        report = validate_records(
            recs, SCREEN_TIME_DAY,
            shot_date="2026-12-12", today="2026-12-14",
            existing={"phone_h": 8.0},
            shot_hour=22,
        )
        self.assertEqual(report.level, Level.WARN)
        self.assertIn("conflict_existing", report.codes())


class TestValidateDietSoftRange(unittest.TestCase):
    def test_protein_soft_high(self):
        recs = [
            _r("date", "2026-12-11"),
            _r("diet_kcal", 2000.0, unit="kcal"),
            _r("protein_g", 300.0, unit="g"),
        ]
        report = validate_records(
            recs, DIET_DAY,
            shot_date="2026-12-11", today="2026-12-14",
            page_kind="diet",
        )
        self.assertEqual(report.level, Level.WARN)
        self.assertIn("diet_range_soft_high", report.codes())


if __name__ == "__main__":
    unittest.main()
