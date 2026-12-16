"""P0.3: duration / hhmm / year补全 / normalize_model_json。"""
from __future__ import annotations

import unittest

from review_tool.core.records import SourceKind
from review_tool.core.vision_parse import (
    complete_year,
    estimate_wake_time,
    normalize_model_json,
    parse_cn_date,
    parse_duration_cn,
    parse_hhmm,
    parse_regularity_cn,
)
from review_tool.core.vision_templates import MI_SLEEP_DAY, SCREEN_TIME_DAY


class TestParseDurationCn(unittest.TestCase):
    def test_hour_minute(self):
        self.assertEqual(parse_duration_cn("6小时4分钟"), 6.0667)
        self.assertEqual(parse_duration_cn("9小时38分钟"), 9.6333)
        self.assertEqual(parse_duration_cn("2小时"), 2.0)
        self.assertEqual(parse_duration_cn("90分钟"), 1.5)

    def test_halfwidth_and_ascii(self):
        self.assertEqual(parse_duration_cn("6h4m"), 6.0667)
        self.assertEqual(parse_duration_cn("2H"), 2.0)
        self.assertEqual(parse_duration_cn("45min"), 0.75)

    def test_plain_number_as_hours(self):
        self.assertEqual(parse_duration_cn("6.07"), 6.07)
        self.assertEqual(parse_duration_cn("0"), 0.0)

    def test_bad_input(self):
        self.assertIsNone(parse_duration_cn(""))
        self.assertIsNone(parse_duration_cn(None))  # type: ignore[arg-type]
        self.assertIsNone(parse_duration_cn("没有时长"))


class TestParseHhmm(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(parse_hhmm("01:22"), "01:22")
        self.assertEqual(parse_hhmm("1：22"), "01:22")
        self.assertEqual(parse_hhmm("23:59"), "23:59")

    def test_rejects(self):
        self.assertIsNone(parse_hhmm("24:00"))
        self.assertIsNone(parse_hhmm("1:60"))
        self.assertIsNone(parse_hhmm("abc"))


class TestParseRegularityCn(unittest.TestCase):
    def test_late_early_minutes(self):
        self.assertEqual(parse_regularity_cn("晚15分钟"), 15)
        self.assertEqual(parse_regularity_cn("早41分钟"), -41)
        self.assertEqual(parse_regularity_cn("迟20分"), 20)

    def test_hours_and_spaces(self):
        self.assertEqual(parse_regularity_cn("晚 1 小时 5 分钟"), 65)
        self.assertEqual(parse_regularity_cn("早1小时"), -60)
        self.assertEqual(parse_regularity_cn("晚2小时30分钟"), 150)

    def test_plain_signed_int(self):
        self.assertEqual(parse_regularity_cn("+15"), 15)
        self.assertEqual(parse_regularity_cn("-41"), -41)
        self.assertEqual(parse_regularity_cn("15"), 15)

    def test_labels_and_bad(self):
        self.assertIsNone(parse_regularity_cn("较不规律"))
        self.assertIsNone(parse_regularity_cn("规律"))
        self.assertIsNone(parse_regularity_cn(""))
        self.assertIsNone(parse_regularity_cn(None))  # type: ignore[arg-type]


class TestCompleteYear(unittest.TestCase):
    def test_same_year(self):
        self.assertEqual(complete_year(12, 11, "2026-12-14"), "2026-12-11")

    def test_cross_year_january_shot(self):
        # 1 月截图看到 12 月 11 日 → 上一年
        self.assertEqual(complete_year(12, 11, "2027-01-03"), "2026-12-11")

    def test_future_month_day_rolls_back(self):
        self.assertEqual(complete_year(12, 20, "2026-12-14"), "2025-12-20")

    def test_cn_date_helpers(self):
        self.assertEqual(parse_cn_date("2026年12月2日"), "2026-12-02")
        self.assertEqual(
            parse_cn_date("12月11日", shot_date="2026-12-14"),
            "2026-12-11",
        )


class TestNormalizeModelJson(unittest.TestCase):
    def test_mi_sleep_aliases(self):
        raw = {
            "日期": "2026年12月2日",
            "睡眠时长_h": "6小时4分钟",
            "入睡时间": "01:22",
            "深睡占比": "20%",
            "清醒次数": "2次",
            "睡眠质量": 61,
            "睡眠效率": "89%",
            "入睡规律性": "晚15分钟",
            "数据来源": "Xiaomi Watch 5",
            "nonsense": 1,
        }
        recs = normalize_model_json(
            raw, MI_SLEEP_DAY, shot_date="2026-12-03", source_name="fixture"
        )
        by = {r.field: r for r in recs}
        self.assertEqual(by["date"].value, "2026-12-02")
        self.assertEqual(by["sleep_h"].value, 6.0667)
        self.assertEqual(by["bedtime"].value, "01:22")
        self.assertEqual(by["deep_sleep_pct"].value, 20.0)
        self.assertEqual(by["awake_count"].value, 2)
        self.assertEqual(by["sleep_quality"].value, 61)
        self.assertEqual(by["sleep_efficiency_pct"].value, 89.0)
        self.assertEqual(by["bedtime_dev_min"].value, 15)
        self.assertEqual(by["source_device"].value, "Xiaomi Watch 5")
        self.assertNotIn("nonsense", by)
        self.assertEqual(by["sleep_h"].source_kind, SourceKind.SCREENSHOT)

    def test_bedtime_dev_early(self):
        raw = {
            "date": "2026-12-02",
            "sleep_h": 7.0,
            "bedtime": "22:30",
            "入睡偏差_min": "早41分钟",
        }
        recs = normalize_model_json(
            raw, MI_SLEEP_DAY, shot_date="2026-12-03", source_name="fixture"
        )
        by = {r.field: r for r in recs}
        self.assertEqual(by["bedtime_dev_min"].value, -41)

    def test_screen_without_year(self):
        raw = {"date": "12月11日", "phone_h": "9小时38分钟"}
        recs = normalize_model_json(
            raw, SCREEN_TIME_DAY, shot_date="2026-12-14"
        )
        by = {r.field: r for r in recs}
        self.assertEqual(by["date"].value, "2026-12-11")
        self.assertEqual(by["phone_h"].value, 9.6333)

    def test_estimate_wake(self):
        self.assertEqual(estimate_wake_time("01:22", 6.0667), "07:26")


if __name__ == "__main__":
    unittest.main()
