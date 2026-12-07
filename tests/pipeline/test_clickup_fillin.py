"""主观填充卡测试（v1.108.0）：解析 / 渲染 / 归日 / 幂等建卡 —— 全部离线。

锁死四条口径：
1. 填充卡按**任务名里的日期**归日，不看 due / date_closed / 回拨；
2. 缺字段留空标「（未填）」，⛔ 不估、不写 0；
3. 素材里不出现 `- [x]` / `- [ ]` 勾选语法（与「一、日常打卡」隔离）；
4. 建卡默认 dry-run、`--apply` 才写，同名已存在则跳过不覆盖。
"""
import datetime
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from review_tool import config as cfg
from review_tool.pipeline import clickup as cu
from review_tool.pipeline import clickup_fillin as cf

DAY = "2026-12-07"


def _task(name, desc="", *, tid="t1", updated=None):
    return {"id": tid, "name": name, "description": desc,
            "date_updated": updated, "date_created": None}


class TestFillinDate(unittest.TestCase):
    def test_matches_prefixed_day(self):
        self.assertEqual(cu.fillin_date(_task("填充卡 2026-12-07")), DAY)

    def test_ignores_due_and_other_days(self):
        t = _task("填充卡 2026-12-08")
        t["due_date"] = "1"
        self.assertNotEqual(cu.fillin_date(t), DAY)

    def test_no_match_returns_none(self):
        self.assertIsNone(cu.fillin_date(_task("买菜")))
        self.assertIsNone(cu.fillin_date(_task("填充卡 2026/12/07")))


class TestParseFillin(unittest.TestCase):
    def test_none_when_no_card(self):
        self.assertIsNone(cu.parse_fillin([_task("买菜")], DAY))

    def test_parses_all_fields_and_aliases(self):
        desc = ("精力: 高\n心情: 一般\n深度工作_h: 2.5\n"
                "learn_h: 1\nlife_h: 3\n一句话总结: 今天还行\n")
        got = cu.parse_fillin([_task(f"填充卡 {DAY}", desc)], DAY)
        self.assertEqual(got["fields"], {
            "精力": "高", "心情": "一般", "深度工作_h": "2.5",
            "学习投入_h": "1", "生活投入_h": "3", "一句话总结": "今天还行",
        })
        self.assertEqual(got["missing"], [])

    def test_missing_fields_are_empty_not_zero(self):
        got = cu.parse_fillin([_task(f"填充卡 {DAY}", "精力: 低\n")], DAY)
        self.assertEqual(got["fields"]["精力"], "低")
        self.assertEqual(got["missing"], [
            "心情", "深度工作_h", "学习投入_h", "生活投入_h", "一句话总结"])
        self.assertNotIn("0", str(got["fields"]))

    def test_ignores_unknown_keys_and_fullwidth_colon(self):
        desc = "精力：中\n随机字段: 42\n深度工作_h：4\n"
        got = cu.parse_fillin([_task(f"填充卡 {DAY}", desc)], DAY)
        self.assertEqual(got["fields"]["精力"], "中")
        self.assertEqual(got["fields"]["深度工作_h"], "4")
        self.assertNotIn("随机字段", got["fields"])

    def test_last_value_wins_and_latest_task_wins(self):
        a = _task(f"填充卡 {DAY}", "精力: 高\n精力: 低", tid="a", updated="100")
        b = _task(f"填充卡 {DAY}", "精力: 中", tid="b", updated="200")
        got = cu.parse_fillin([a, b], DAY)
        self.assertEqual(got["task"]["id"], "b")
        self.assertEqual(got["fields"]["精力"], "中")


class TestRenderFillin(unittest.TestCase):
    def test_renders_section_with_no_checkbox(self):
        desc = "精力: 高\n心情: 一般\n一句话总结: 还行\n"
        fillin = cu.parse_fillin([_task(f"填充卡 {DAY}", desc)], DAY)
        text = cu.render_fillin(fillin, DAY)
        self.assertIn("## 主观填充卡", text)
        self.assertIn("精力", text)
        self.assertIn("还行", text)
        self.assertIn("未填 3 项", text)
        self.assertNotIn("- [x]", text)
        self.assertNotIn("- [ ]", text)

    def test_no_fillin_renders_explicit_note(self):
        self.assertIn("无填充卡", cu.render_fillin(None, DAY))

    def test_render_with_fillin_flag(self):
        text = cu.render(DAY, [], generated_at="T", with_fillin=True)
        self.assertIn("## 主观填充卡", text)
        text2 = cu.render(DAY, [], generated_at="T")
        self.assertNotIn("## 主观填充卡", text2)


class _FakeClient:
    def __init__(self, tasks=None, created=None):
        self.tasks = tasks or []
        self.created = created or {"id": "new1"}
        self.created_fields = None
        self.got = {}

    def list_tasks(self, list_id):
        return self.tasks

    def create_task(self, list_id, name, **fields):
        self.created_fields = fields
        return self.created

    def get_task(self, tid):
        return {"id": tid, "name": f"填充卡 {DAY}"}


class TestClickupFillinCli(unittest.TestCase):
    def test_dry_run_does_not_write(self):
        c = _FakeClient()
        rc, msg = cf.run(DAY, apply=False, key="k", client=c)
        self.assertEqual(rc, 0)
        self.assertIn("dry-run", msg)
        self.assertIsNone(c.created_fields)

    def test_apply_creates_with_template(self):
        c = _FakeClient()
        rc, msg = cf.run(DAY, apply=True, key="k", client=c)
        self.assertEqual(rc, 0)
        self.assertEqual(c.created_fields["description"], cf.TEMPLATE)
        self.assertIn("回读确认", msg)

    def test_apply_is_idempotent(self):
        c = _FakeClient(tasks=[_task(f"填充卡 {DAY}", "精力: 高")])
        rc, msg = cf.run(DAY, apply=True, key="k", client=c)
        self.assertEqual(rc, 0)
        self.assertIn("跳过", msg)
        self.assertIsNone(c.created_fields)

    def test_parse_rejects_bad_date(self):
        with self.assertRaises(ValueError):
            cf._parse(["2026/12/07"])

    def test_template_has_six_keys(self):
        self.assertEqual(len(cfg.FILLIN_TEMPLATE_KEYS), 6)
        for k in cfg.FILLIN_TEMPLATE_KEYS:
            self.assertIn(k + ":", cf.TEMPLATE)


if __name__ == "__main__":
    unittest.main()
