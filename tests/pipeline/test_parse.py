"""parse 模块测试：三种格式解析、bedtime 分钟化、三餐计数、系统分。"""
import unittest

from review_tool.pipeline.parse import parse_text
from tests.sample_data import (
    BODYWEIGHT_MD,
    EMPTY_EXERCISE_LINE,
    EXPECTED_SAMPLE,
    LEGACY_TRACKS_MD,
    PROSE_MD,
    SAMPLE_MD,
)


class TestParseDataBlock(unittest.TestCase):
    def test_basic_fields(self):
        row = parse_text(SAMPLE_MD)
        for k, v in EXPECTED_SAMPLE.items():
            self.assertEqual(row.get(k), v, msg=f"字段 {k} 解析不符")

    def test_bedtime_minutes(self):
        row = parse_text(SAMPLE_MD)
        # 00:39 -> 39
        self.assertEqual(row["bedtime"], 39)

    def test_meals_count_from_checkmarks(self):
        row = parse_text(SAMPLE_MD)
        # 早✓午✓晚✗ -> 2
        self.assertEqual(row["meals_count"], 2)

    def test_meals_count_rejects_kcal_narrative(self):
        # vision 偶把「三餐情况」写成热量叙述；勿把 466 当餐次（DB CHECK 0–6）
        row = parse_text(
            "```data\n日期: 2099-06-01\n"
            "三餐情况: 早餐466千卡、午餐721千卡\n```"
        )
        self.assertIsNone(row["meals_count"])

    def test_meals_count_plain_digit(self):
        row = parse_text("```data\n日期: 2099-06-02\n三餐情况: 3\n```")
        self.assertEqual(row["meals_count"], 3)

    def test_bool_yes(self):
        row = parse_text(SAMPLE_MD)
        self.assertEqual(row["breakfast_on_time"], 1)

    def test_macros_parsed(self):
        row = parse_text(SAMPLE_MD)
        # 三大营养素克数（中文字段 -> carbs_g/fat_g/protein_g）
        self.assertEqual(row["carbs_g"], 150)
        self.assertEqual(row["fat_g"], 40)
        self.assertEqual(row["protein_g"], 55)

    def test_macros_english_alias(self):
        row = parse_text("```data\n日期: 2026-08-05\ncarbs_g: 180\nfat_g: 60\nprotein_g: 90\n```")
        self.assertEqual(row["carbs_g"], 180)
        self.assertEqual(row["fat_g"], 60)
        self.assertEqual(row["protein_g"], 90)

    def test_personal_tracks(self):
        row = parse_text(SAMPLE_MD)
        # 「一、日常打卡」下：
        #   - [x] 补剂：CoQ10 ×1 ＋ Exia 早3 -> 裂成两个规范项
        #   - [x] 护肤 -> 命中规范项 skincare
        #   - [ ] 早餐 -> 通用项（有独立字段），不进 personal_tracks
        self.assertEqual(row.get("_personal_tracks"), EXPECTED_SAMPLE["_personal_tracks"])

    def test_personal_tracks_legacy_writing(self):
        """手写变体（无时段标题 / 无空格 / 别名）必须归一到同一批规范 key。"""
        row = parse_text(LEGACY_TRACKS_MD)
        got = {(key, done) for _, key, _, _, done in row["_personal_tracks"]}
        self.assertIn(("vitb@noon", 1), got)        # 复合维生素B族 -> vitb（项定义兜底时段）
        self.assertIn(("movefree", 1), got)         # MoveFree 无时段 -> 裸 key
        self.assertIn(("exia_pm@evening", 0), got)  # Exia晚3 -> exia_pm（未勾选）

    def test_personal_tracks_one_line_multiple_items(self):
        """一行两项应产出两条记录，而不是一条。"""
        row = parse_text(SAMPLE_MD)
        keys = [key for _, key, _, _, _ in row["_personal_tracks"]]
        self.assertEqual(len(keys), len(set(keys)))  # 同日不重复
        self.assertGreaterEqual(len(keys), 3)

    def test_generic_checkboxes_not_tracked(self):
        """早餐/通勤等通用打卡项不得进入 personal_tracks。"""
        row = parse_text(SAMPLE_MD)
        items = [item for _, _, _, item, _ in row["_personal_tracks"]]
        self.assertFalse(any("早餐" in i or "通勤" in i for i in items))

    def test_tracks_section_flag_present(self):
        """有打卡章节 -> 解析结果可当权威集合（供 --prune-tracks 判断）。"""
        self.assertTrue(parse_text(SAMPLE_MD)["_tracks_section"])

    def test_tracks_section_flag_absent(self):
        self.assertFalse(parse_text("## 二、今日三件事\n\n- 没事\n")["_tracks_section"])

    def test_has_tracks_section_helper(self):
        from review_tool.pipeline.parse import has_tracks_section
        self.assertTrue(has_tracks_section(SAMPLE_MD))
        self.assertTrue(has_tracks_section(LEGACY_TRACKS_MD))
        self.assertFalse(has_tracks_section(PROSE_MD))

    def test_empty_section_still_flags_present(self):
        """章节在、但一个勾选都没有 —— 仍算「章节存在」（权威集合为空）。"""
        md = "## 一、日常打卡\n\n**晨间（起床后）**\n\n- [ ] 补剂：\n"
        row = parse_text(md)
        self.assertTrue(row["_tracks_section"])
        self.assertNotIn("_personal_tracks", row)

    def test_system_score_computed(self):
        row = parse_text(SAMPLE_MD)
        # (4+6+6+5)/4 = 5.25
        self.assertEqual(row["system_score"], 5.25)


class TestParseProseFallback(unittest.TestCase):
    def test_fallback_key_value(self):
        row = parse_text(PROSE_MD)
        self.assertEqual(row["date"], "2026-08-10")
        self.assertEqual(row["sleep_h"], 7.5)
        self.assertEqual(row["weekday"], "日")
        self.assertEqual(row["training_day"], 0)

    def test_no_date_returns_empty_date(self):
        row = parse_text("一些无关文本\n没有日期字段\n")
        self.assertNotIn("date", row)


class TestBodyweightDerivation(unittest.TestCase):
    """运动时长为空时，由「三件事」描述折算补全，并标记来源。"""

    def test_fills_when_field_empty(self):
        row = parse_text(BODYWEIGHT_MD)
        self.assertEqual(row["exercise_min"], 10)
        self.assertEqual(row["exercise_src"], "derived")
        self.assertIn("俯卧撑", row["_exercise_detail"])

    def test_field_wins_and_no_double_count(self):
        """字段已有数值时以字段为准 —— 不叠加，避免同一份运动算两次。"""
        md = BODYWEIGHT_MD.replace(EMPTY_EXERCISE_LINE, "运动时长_min: 25")
        row = parse_text(md)
        self.assertEqual(row["exercise_min"], 25)
        self.assertEqual(row["exercise_src"], "record")

    def test_marks_record_when_field_present(self):
        row = parse_text(SAMPLE_MD)
        self.assertEqual(row["exercise_min"], 0)
        self.assertEqual(row["exercise_src"], "record")

    def test_no_mark_when_no_exercise_info(self):
        row = parse_text(PROSE_MD)
        self.assertNotIn("exercise_min", row)
        self.assertNotIn("exercise_src", row)


class TestBedtimeEdge(unittest.TestCase):
    def test_cross_midnight(self):
        text = "```data\n日期: 2026-08-01\n入睡时间: 00:39\n```"
        row = parse_text(text)
        self.assertEqual(row["bedtime"], 39)

    def test_evening(self):
        text = "```data\n日期: 2026-08-01\n入睡时间: 23:10\n```"
        row = parse_text(text)
        self.assertEqual(row["bedtime"], 1390)


class TestSleepDetailV12(unittest.TestCase):
    """v12/v18 睡眠结构正式记录项：起床时钟分钟化、午睡/深睡/清醒/效率/偏差。"""

    def test_parses_all_four(self):
        text = (
            "```data\n日期: 2026-11-17\n起床时间: 07:15\n午睡_min: 20\n"
            "深睡比例: 24\n清醒次数: 1\n```"
        )
        row = parse_text(text)
        self.assertEqual(row["wake_time"], 435)
        self.assertEqual(row["nap_min"], 20)
        self.assertEqual(row["deep_sleep_pct"], 24)
        self.assertEqual(row["awake_count"], 1)

    def test_parses_efficiency_and_bedtime_dev(self):
        text = (
            "```data\n日期: 2026-12-14\n睡眠效率_pct: 89\n"
            "入睡偏差_min: 晚15分钟\n```"
        )
        row = parse_text(text)
        self.assertEqual(row["sleep_efficiency_pct"], 89)
        self.assertEqual(row["bedtime_dev_min"], 15)
        early = parse_text(
            "```data\n日期: 2026-12-15\n入睡偏差_min: 早41分钟\n```"
        )
        self.assertEqual(early["bedtime_dev_min"], -41)
        signed = parse_text(
            "```data\n日期: 2026-12-16\n入睡偏差_min: -20\n```"
        )
        self.assertEqual(signed["bedtime_dev_min"], -20)

    def test_missing_stays_absent_not_zero(self):
        row = parse_text("```data\n日期: 2026-11-17\n睡眠时长_h: 7\n```")
        for c in (
            "wake_time", "nap_min", "deep_sleep_pct", "awake_count",
            "sleep_efficiency_pct", "bedtime_dev_min",
        ):
            self.assertNotIn(c, row)

    def test_template_has_new_fields(self):
        from pathlib import Path

        from review_tool.config import TEMPLATE_PATH
        body = Path(TEMPLATE_PATH).read_text(encoding="utf-8")
        for k in (
            "起床时间:", "午睡_min:", "深睡比例:", "清醒次数:",
            "睡眠效率_pct:", "入睡偏差_min:",
        ):
            self.assertIn(k, body)


class TestEnergyMoodCommute(unittest.TestCase):
    """v1.9.0 保留字段并用起来；v1.37.0 起 `通勤完成` 废弃但解析保留。"""

    def test_parses_kept_fields(self):
        text = (
            "```data\n日期: 2026-10-14\n通勤完成: 是\n精力: 中\n心情: 平稳\n```"
        )
        row = parse_text(text)
        # 老 md 里的 commute_done 仍能解析入库 —— 废弃的是「读者」，不是解析
        self.assertEqual(row["commute_done"], 1)
        self.assertEqual(row["energy"], "中")
        self.assertEqual(row["mood"], "平稳")

    def test_template_drops_commute_but_keeps_energy_mood(self):
        """v1.37.0：模板不再列 `通勤完成`（通勤固定，填了也只反映懒得填）。"""
        from pathlib import Path

        from review_tool.config import TEMPLATE_PATH
        body = Path(TEMPLATE_PATH).read_text(encoding="utf-8")
        self.assertNotIn("通勤完成: 是", body)
        self.assertIn("精力:", body)
        self.assertIn("心情:", body)


class TestNutritionItemsSidecar(unittest.TestCase):
    """v9：附录 · 食物明细解析成 _nutrition_items 侧车（不写 daily_reviews）。"""

    TEXT = """# 2026-10-21 复盘

```data
日期: 2026-10-21
饮食热量_kcal: 1500
```

## 附录 · 食物明细（可选）

| 餐次 | 食物 | 估算 kcal | 备注 |
|------|------|-----------|------|
| 早 | 燕麦 40g | 380 | 估算 |
| 午 | 食堂两荤一素 | 约 700 | |

## 附录 · 系统数据
```data
日期: 2026-10-21
```
"""

    def test_sidecar_present(self):
        row = parse_text(self.TEXT)
        items = row["_nutrition_items"]
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["meal"], "breakfast")
        self.assertEqual(items[1]["kcal"], 700.0)

    def test_not_in_daily_reviews_row(self):
        row = parse_text(self.TEXT)
        self.assertEqual(row["date"], "2026-10-21")
        self.assertEqual(row["diet_kcal"], 1500)
        # 明细是侧车，不污染 daily_reviews 列
        for key in row:
            if key == "_nutrition_items":
                continue
            self.assertNotIsInstance(row[key], list)

    def test_absent_section_gives_no_key(self):
        row = parse_text("```data\n日期: 2026-10-21\n```\n")
        self.assertNotIn("_nutrition_items", row)


if __name__ == "__main__":
    unittest.main()
