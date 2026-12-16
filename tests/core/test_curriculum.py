"""core.curriculum 纯规则测试（LP-C4）。"""
from __future__ import annotations

import unittest

from review_tool.core.curriculum import (
    catalog_entry,
    estimation_coefficient,
    expected_hours,
    next_units,
    pace,
    parse_curriculum,
    path_known_tokens,
    progress,
    toggle_unit_line,
    unclassified_week_topics,
    validate_curriculum,
)

SAMPLE = """---
path: demo-path
label: 演示路径
aliases: [演示, demo]
status: active
start: 2026-12-01
target_end: 2027-03-01
weekly_hours: 4
---

## M01 基础 ｜ 先修：无
- [x] U01 单元甲 ｜ 1.5h ｜ 教材 Ch1
- [ ] U02 单元乙 ｜ 90min ｜ 教材 Ch1 ⟲
- [ ] U03 单元丙 ｜ 1小时30分 ｜ 教材 Ch2

## M02 进阶 | 先修: M01
- [ ] U01 进阶一 ｜ 2h ｜ 教材 Ch3

## E1 选修视角 ｜ 先修：M02 ｜ 选修
- [ ] U01 选修甲 ｜ 1h ｜ 辅材料
"""


class TestParseCurriculum(unittest.TestCase):
    def test_normal_fullwidth_and_durations(self):
        cur = parse_curriculum(SAMPLE)
        self.assertEqual(cur["meta"]["path"], "demo-path")
        self.assertEqual(cur["meta"]["label"], "演示路径")
        self.assertEqual(cur["meta"]["aliases"], ["演示", "demo"])
        self.assertEqual(cur["meta"]["weekly_hours"], 4.0)
        self.assertEqual(len(cur["modules"]), 3)
        m01 = cur["modules"][0]
        self.assertEqual(m01["id"], "M01")
        self.assertEqual(m01["prereqs"], [])
        self.assertFalse(m01["elective"])
        self.assertEqual(m01["units"][0]["hours"], 1.5)
        self.assertEqual(m01["units"][1]["hours"], 1.5)  # 90min
        self.assertTrue(m01["units"][1]["redo"])
        self.assertEqual(m01["units"][2]["hours"], 1.5)  # 1小时30分
        self.assertTrue(cur["modules"][2]["elective"])
        self.assertEqual(cur["modules"][1]["prereqs"], ["M01"])

    def test_halfwidth_pipe_and_x_mark(self):
        text = """---
path: p
label: L
start: 2026-01-01
weekly_hours: 2
---
## M01 A | 先修: 无
- [X] U01 done | 1h | book
- [ ] U02 todo | 1h | book
"""
        cur = parse_curriculum(text)
        self.assertTrue(cur["modules"][0]["units"][0]["done"])
        self.assertFalse(cur["modules"][0]["units"][1]["done"])

    def test_bad_lines_collect_warnings_no_raise(self):
        text = """---
path: p
label: L
start: 2026-01-01
badline without colon
---
## not-a-module
- [ ] broken
## M01 Ok ｜ 先修：无
- [ ] U01 Fine ｜ 1h ｜ x
"""
        cur = parse_curriculum(text)
        self.assertTrue(any(w.get("reason") for w in cur["warnings"]))
        self.assertEqual(len(cur["modules"]), 1)

    def test_empty_and_no_front_matter(self):
        cur = parse_curriculum("")
        self.assertEqual(cur["modules"], [])
        cur2 = parse_curriculum("## M01 Only ｜ 先修：无\n- [ ] U01 A ｜ 1h ｜ x\n")
        self.assertEqual(cur2["meta"]["path"], "")
        self.assertEqual(len(cur2["modules"]), 1)


class TestProgressAndNext(unittest.TestCase):
    def test_progress_core_vs_elective(self):
        cur = parse_curriculum(SAMPLE)
        p = progress(cur)
        self.assertEqual(p["units_total"], 5)
        self.assertEqual(p["units_done"], 1)
        self.assertEqual(p["core_total"], 4)
        self.assertEqual(p["core_done"], 1)
        self.assertAlmostEqual(p["hours_done"], 1.5)
        self.assertGreater(p["hours_total"], 1.5)

    def test_next_units_prereq_and_redo_priority(self):
        cur = parse_curriculum(SAMPLE)
        nxt = next_units(cur, n=3)
        self.assertTrue(nxt)
        # U02 has ⟲ and is unfinished in unlocked M01 → first
        self.assertEqual(nxt[0]["id"], "U02")
        self.assertTrue(nxt[0]["redo"])
        # M02 locked until M01 complete
        self.assertTrue(all(x["module_id"] == "M01" for x in nxt))

    def test_next_unlocks_after_prereq_done(self):
        text = """---
path: p
label: L
start: 2026-01-01
weekly_hours: 4
---
## M01 A ｜ 先修：无
- [x] U01 a ｜ 1h ｜ x
## M02 B ｜ 先修：M01
- [ ] U01 b ｜ 1h ｜ x
"""
        cur = parse_curriculum(text)
        nxt = next_units(cur, n=1)
        self.assertEqual(nxt[0]["module_id"], "M02")


class TestExpectedAndPace(unittest.TestCase):
    def test_expected_cross_year(self):
        meta = {"start": "2026-12-16", "weekly_hours": 7}
        # 14 days later → 2.0 weeks * 7 = 14
        self.assertEqual(expected_hours(meta, "2026-12-30"), 14.0)
        self.assertEqual(expected_hours(meta, "2027-01-13"), 28.0)
        self.assertEqual(expected_hours(meta, "2026-12-01"), 0.0)

    def test_expected_caps_at_hours_total(self):
        meta = {"start": "2026-01-01", "weekly_hours": 10}
        self.assertEqual(expected_hours(meta, "2026-02-01", hours_total=5), 5.0)

    def test_pace_labels(self):
        base = parse_curriculum(SAMPLE)
        # not started before start
        p0 = pace(base, "2026-11-01")
        self.assertEqual(p0["label"], "未开始")

        # paused
        paused = parse_curriculum(SAMPLE)
        paused["meta"]["status"] = "paused"
        self.assertEqual(pace(paused, "2026-12-20")["label"], "暂停中")

        done = parse_curriculum(SAMPLE)
        done["meta"]["status"] = "done"
        self.assertEqual(pace(done, "2026-12-20")["label"], "已完成")

        dropped = parse_curriculum(SAMPLE)
        dropped["meta"]["status"] = "dropped"
        self.assertEqual(pace(dropped, "2026-12-20")["label"], "已放弃")

        # forced actual hours for ratio bands
        # after 1 week expected=4; actual 4 → 正常
        self.assertEqual(pace(base, "2026-12-08", actual_hours=4)["label"], "正常")
        self.assertEqual(pace(base, "2026-12-08", actual_hours=3.2)["label"], "略慢")
        self.assertEqual(pace(base, "2026-12-08", actual_hours=2)["label"], "偏慢")


class TestCatalogAndValidate(unittest.TestCase):
    def test_catalog_entry(self):
        cur = parse_curriculum(SAMPLE)
        entry = catalog_entry(cur["meta"])
        self.assertEqual(entry["key"], "demo-path")
        self.assertEqual(entry["label"], "演示路径")
        self.assertIn("演示", entry["aliases"])
        self.assertIsNone(catalog_entry({"label": "x"}))

    def test_validate_ok_and_conflicts(self):
        cur = parse_curriculum(SAMPLE)
        issues = validate_curriculum(cur)
        self.assertFalse(any(i["level"] == "error" for i in issues))

        bad = parse_curriculum(SAMPLE)
        bad["meta"]["path"] = ""
        bad["meta"]["label"] = ""
        bad["meta"]["start"] = ""
        codes = {i["code"] for i in validate_curriculum(bad)}
        self.assertIn("missing_path", codes)
        self.assertIn("missing_label", codes)
        self.assertIn("missing_start", codes)

        conflict = validate_curriculum(cur, static_keys={"demo-path"})
        self.assertTrue(any(i["code"] == "static_key_conflict" for i in conflict))

    def test_unknown_and_cyclic_prereq(self):
        text = """---
path: p
label: L
start: 2026-01-01
---
## M01 A ｜ 先修：M99
- [ ] U01 a ｜ 1h ｜ x
## M02 B ｜ 先修：M03
- [ ] U01 b ｜ 1h ｜ x
## M03 C ｜ 先修：M02
- [ ] U01 c ｜ 1h ｜ x
"""
        cur = parse_curriculum(text)
        issues = validate_curriculum(cur)
        codes = {i["code"] for i in issues}
        self.assertIn("unknown_prereq", codes)
        self.assertIn("cyclic_prereq", codes)

    def test_duplicate_unit_in_module(self):
        text = """---
path: p
label: L
start: 2026-01-01
---
## M01 A ｜ 先修：无
- [ ] U01 a ｜ 1h ｜ x
- [ ] U01 b ｜ 1h ｜ x
"""
        cur = parse_curriculum(text)
        issues = validate_curriculum(cur)
        self.assertTrue(any(i["code"] == "duplicate_unit_in_module" for i in issues))

    def test_duplicate_unit_across_modules_warning(self):
        text = """---
path: p
label: L
start: 2026-01-01
---
## M01 A ｜ 先修：无
- [ ] U01 a ｜ 1h ｜ x
## M02 B ｜ 先修：无
- [ ] U01 b ｜ 1h ｜ x
"""
        cur = parse_curriculum(text)
        issues = validate_curriculum(cur)
        self.assertTrue(any(i["code"] == "duplicate_unit_id" for i in issues))


class TestEdgeCases(unittest.TestCase):
    def test_hours_formats_and_aliases(self):
        text = """---
path: p
label: L
aliases:
status: active
start: 2026-01-01
weekly_hours: nope
extra: keep
---
## M01 A ｜ 先修：无
- [ ] U01 a ｜ 2 ｜ book
- [ ] U02 b ｜ weird ｜ book
- [ ] U03 c ｜ ｜ book
- [ ] U04 d ｜ only-material
- [ ] U05 e ｜ 30min ｜ book ↻
"""
        cur = parse_curriculum(text)
        self.assertIsNone(cur["meta"]["weekly_hours"])
        self.assertEqual(cur["meta"]["extra"], "keep")
        self.assertEqual(cur["modules"][0]["units"][0]["hours"], 2.0)
        self.assertIsNone(cur["modules"][0]["units"][1]["hours"])
        self.assertTrue(cur["modules"][0]["units"][4]["redo"])

    def test_fullwidth_front_matter_and_unclosed(self):
        text = "---\npath：p\nlabel：L\nstart：2026-01-01\n"  # no closing ---
        cur = parse_curriculum(text)
        self.assertTrue(any("结束" in w["reason"] for w in cur["warnings"]))

        text2 = """---
path：fw
label：全角
aliases：甲, 乙
start：2026-01-01
weekly_hours：3
---
## M01 A ｜ 先修：无
- [ ] U01 a ｜ 1h ｜ x
"""
        cur2 = parse_curriculum(text2)
        self.assertEqual(cur2["meta"]["path"], "fw")
        self.assertEqual(cur2["meta"]["aliases"], ["甲", "乙"])
        self.assertEqual(cur2["meta"]["weekly_hours"], 3.0)

    def test_unit_outside_module_and_empty_module(self):
        text = """---
path: p
label: L
start: 2026-01-01
---
- [ ] U00 orphan ｜ 1h ｜ x
## M01 Empty ｜ 先修：无
## M02 Next ｜ 先修：M01
- [ ] U01 a ｜ 1h ｜ x
"""
        cur = parse_curriculum(text)
        self.assertTrue(any("模块外" in w["reason"] for w in cur["warnings"]))
        nxt = next_units(cur, n=1)
        self.assertEqual(nxt[0]["module_id"], "M02")

    def test_expected_and_pace_guards(self):
        self.assertEqual(expected_hours({"weekly_hours": "x", "start": "2026-01-01"}, "2026-02-01"), 0.0)
        self.assertEqual(expected_hours({"weekly_hours": 4, "start": "bad"}, "2026-02-01"), 0.0)
        self.assertEqual(
            expected_hours({"weekly_hours": 10, "start": "2026-01-01"}, "2026-02-01", hours_total="nope"),
            44.29,  # 31 days / 7 * 10
        )
        cur = {"meta": {"status": "active", "start": "2026-01-01", "weekly_hours": 4}, "modules": []}
        p = pace(cur, "2026-01-15", actual_hours="bad")
        self.assertIn(p["label"], {"正常", "略慢", "偏慢", "未开始"})
        self.assertEqual(pace({"meta": {}, "modules": []}, "2026-01-01")["label"], "未开始")

    def test_catalog_aliases_string_and_bad_start(self):
        entry = catalog_entry({"path": "k", "label": "", "aliases": "a, b"})
        self.assertEqual(entry["label"], "k")
        self.assertEqual(entry["aliases"], ["a", "b"])
        issues = validate_curriculum(
            {"meta": {"path": "p", "label": "L", "start": "2026-13-40"}, "modules": []}
        )
        self.assertTrue(any(i["code"] == "bad_start" for i in issues))

    def test_template_02_parses(self):
        from pathlib import Path

        text = Path("templates/learning-path/02-课程体系.md").read_text(encoding="utf-8")
        # template has placeholders; still must not raise
        cur = parse_curriculum(
            text.replace("{{path}}", "tpl")
            .replace("{{label}}", "模板")
            .replace("{{start}}", "2026-12-16")
        )
        self.assertEqual(cur["meta"]["path"], "tpl")
        self.assertGreaterEqual(len(cur["modules"]), 2)
        issues = validate_curriculum(cur)
        self.assertFalse(any(i["level"] == "error" for i in issues))


class TestToggleUnitLine(unittest.TestCase):
    def test_mark_done_and_preserve_others(self):
        new, info = toggle_unit_line(SAMPLE, "M01", "U03", done=True)
        self.assertTrue(info["ok"])
        self.assertTrue(info["changed"])
        self.assertTrue(info["done"])
        self.assertIn("- [x] U03", new)
        # other lines byte-identical
        old_lines = SAMPLE.splitlines()
        new_lines = new.splitlines()
        self.assertEqual(len(old_lines), len(new_lines))
        for a, b in zip(old_lines, new_lines, strict=True):
            if "U03" in a:
                self.assertNotEqual(a, b)
            else:
                self.assertEqual(a, b)

    def test_uncheck_and_noop(self):
        new, info = toggle_unit_line(SAMPLE, "M01", "U01", done=False)
        self.assertTrue(info["changed"])
        self.assertFalse(info["done"])
        self.assertIn("- [ ] U01", new)
        same, info2 = toggle_unit_line(SAMPLE, "M01", "U01", done=True)
        self.assertTrue(info2["ok"])
        self.assertFalse(info2["changed"])
        self.assertIs(same, SAMPLE)

    def test_redo_toggle_and_not_found(self):
        new, info = toggle_unit_line(SAMPLE, "M01", "U03", redo=True)
        self.assertTrue(info["redo"])
        self.assertIn("⟲", info["after"])
        cleared, info2 = toggle_unit_line(new, "M01", "U03", redo=False)
        self.assertFalse(info2["redo"])
        self.assertNotIn("⟲", info2["after"])
        # wrong module / missing unit
        _, miss = toggle_unit_line(SAMPLE, "M02", "U03", done=True)
        self.assertFalse(miss["ok"])
        self.assertEqual(miss["error"], "not_found")
        _, miss2 = toggle_unit_line(SAMPLE, "M01", "U99", done=True)
        self.assertFalse(miss2["ok"])
        # leave flags alone → unchanged
        same, info3 = toggle_unit_line(SAMPLE, "M01", "U02")
        self.assertFalse(info3["changed"])
        self.assertTrue(info3["redo"])
        self.assertIs(same, SAMPLE)


class TestEstimationAndUnclassified(unittest.TestCase):
    def test_estimation_coefficient(self):
        hit = estimation_coefficient(2.0, 3.0)
        self.assertEqual(hit["planned_h"], 2.0)
        self.assertEqual(hit["actual_h"], 3.0)
        self.assertEqual(hit["coefficient"], 1.5)
        self.assertTrue(hit["sample_ok"])
        miss = estimation_coefficient(0, 1.0)
        self.assertIsNone(miss["coefficient"])
        self.assertFalse(miss["sample_ok"])
        none = estimation_coefficient(None, None)
        self.assertIsNone(none["planned_h"])
        self.assertIsNone(none["actual_h"])

    def test_unclassified_week_topics(self):
        catalog = [
            {"key": "econ-macro", "label": "宏观经济学", "aliases": ["宏观", "macro"]},
        ]
        topics = [
            {"topic_key": "econ-macro", "topic": "宏观经济学", "minutes": 60, "entries": 1},
            {"topic_key": "macro", "topic": "宏观", "minutes": 30, "entries": 1},
            {"topic_key": "random-slug", "topic": "随手记", "minutes": 20, "entries": 2},
            {"topic_key": "python", "topic": "Python", "minutes": 45, "entries": 1},
        ]
        known = path_known_tokens(catalog)
        self.assertIn("macro", known)
        unc = unclassified_week_topics(topics, catalog)
        keys = [t["topic_key"] for t in unc]
        self.assertEqual(keys, ["random-slug", "python"])  # entries desc then key
        self.assertEqual(unclassified_week_topics([], catalog), [])


if __name__ == "__main__":
    unittest.main()
