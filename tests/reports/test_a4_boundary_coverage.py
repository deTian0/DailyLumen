"""A4 边界、空数据与低覆盖模块针对性断言测试。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from review_tool.integrations.clickup import CredError
from review_tool.integrations.flags import IntegrationDisabled
from review_tool.pipeline import clickup_fillin, clickup_pull
from review_tool.reports import clickup_done, habits
from review_tool.storage.db import init_db, replace_clickup_days, upsert_habit_log


class TestHabitsReportBoundaries(unittest.TestCase):
    def test_empty_db_collect_and_render(self):
        conn = init_db(":memory:")
        try:
            data = habits.collect(conn, as_of="2026-12-31")
            self.assertEqual(data["count"], 0)
            self.assertEqual(data["adherence"]["items"], [])
            self.assertIsNone(data["adherence"]["total"]["adherence"])
            txt = habits.render(data)
            self.assertIn("尚无 habit_logs", txt)
            self.assertIn("2026-12-31", txt)
        finally:
            conn.close()

    def test_active_habit_with_gap_and_adherence(self):
        conn = init_db(":memory:")
        try:
            upsert_habit_log(conn, {"date": "2026-12-20", "habit_key": "reading_30", "item": "每日阅读 30 分钟", "done": 1})
            upsert_habit_log(conn, {"date": "2026-12-21", "habit_key": "reading_30", "item": "每日阅读 30 分钟", "done": 0})
            conn.commit()
            data = habits.collect(conn, as_of="2026-12-31")
            self.assertEqual(data["count"], 2)
            self.assertEqual(data["adherence"]["total"]["done"], 1)
            self.assertEqual(data["adherence"]["total"]["recorded"], 2)
            txt = habits.render(data)
            self.assertIn("50.0%", txt)
            self.assertIn("合计:", txt)
            self.assertIn("连续", txt)
        finally:
            conn.close()

    def test_main_json_and_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "t.db")
            init_db(db).close()
            buf = io.StringIO()
            with patch.object(habits, "init_db", lambda _p=None: init_db(db)), contextlib.redirect_stdout(buf):
                rc = habits.main(["--json"])
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertIn("adherence", parsed)

            buf2 = io.StringIO()
            with patch.object(habits, "init_db", lambda _p=None: init_db(db)), contextlib.redirect_stdout(buf2):
                rc2 = habits.main([])
            self.assertEqual(rc2, 0)
            self.assertIn("行为习惯报告", buf2.getvalue())


class TestClickupDoneBoundaries(unittest.TestCase):
    def test_fmt_minutes_variants(self):
        self.assertEqual(clickup_done._fmt_minutes(None), "—")
        self.assertEqual(clickup_done._fmt_minutes(45), "45m")
        self.assertEqual(clickup_done._fmt_minutes(120), "2h")
        self.assertEqual(clickup_done._fmt_minutes(95), "1h35m")

    def test_empty_and_multi_day_render(self):
        conn = init_db(":memory:")
        try:
            empty = clickup_done.collect(conn, start="2026-12-31", end="2027-01-01")
            self.assertEqual(empty["total"], 0)
            txt_empty = clickup_done.render(empty)
            self.assertIn("没有快照记录", txt_empty)
            self.assertIn("2026-12-31 ~ 2027-01-01", txt_empty)

            replace_clickup_days(
                conn,
                {
                    "2026-12-31": [
                        {
                            "task_id": "t1",
                            "list_id": "L1",
                            "date": "2026-12-31",
                            "name": "写代码 1.5h",
                            "owner": None,
                            "minutes": 90.0,
                            "subject": "写代码",
                            "is_self": 1,
                        },
                        {
                            "task_id": "t2",
                            "list_id": "L1",
                            "date": "2026-12-31",
                            "name": "杂项事务",
                            "owner": None,
                            "minutes": None,
                            "subject": "杂项事务",
                            "is_self": 1,
                        },
                        {
                            "task_id": "t3",
                            "list_id": "L1",
                            "date": "2026-12-31",
                            "name": "评审 1h",
                            "owner": None,
                            "minutes": 60.0,
                            "subject": "评审",
                            "is_self": 1,
                        },
                    ],
                },
            )
            conn.commit()
            res = clickup_done.collect(conn, start="2026-12-31", end="2026-12-31")
            self.assertEqual(res["total"], 3)
            txt = clickup_done.render(res)
            self.assertIn("1h30m", txt)
            self.assertIn("没有工时", txt)
            self.assertIn("仅供看", txt)
        finally:
            conn.close()

    def test_main_json_and_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "t.db")
            init_db(db).close()
            buf = io.StringIO()
            with patch.object(clickup_done, "init_db", lambda: init_db(db)), contextlib.redirect_stdout(buf):
                rc = clickup_done.main(["2026-12-31", "2027-01-01", "--json"])
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertEqual(out["start"], "2026-12-31")
            self.assertEqual(out["end"], "2027-01-01")


class TestClickupPullBoundaries(unittest.TestCase):
    def test_collect_floor_and_open_skip(self):
        def fake_fetch(_lid, _key):
            return [
                {"id": "1", "name": "未完成任务", "date_closed": None},
                # 2026-12-20 12:00 UTC+8 → 1797739200000
                {"id": "2", "name": "太早任务", "date_closed": "1797739200000"},
                # 2026-12-31 12:00 UTC+8 → 1798689600000
                {"id": "3", "name": "当日任务 1h", "date_closed": "1798689600000"},
            ]

        stats, by_date = clickup_pull.collect(
            list_ids=("L1",), days=3, today="2026-12-31", fetch=fake_fetch, key="k"
        )
        self.assertEqual(stats["fetched"], 3)
        self.assertEqual(stats["skipped_open"], 1)
        self.assertEqual(stats["skipped_floor"], 1)
        self.assertEqual(stats["closed"], 1)
        self.assertIn("2026-12-31", by_date)

    def test_pull_dry_run_vs_apply(self):
        conn = init_db(":memory:")
        try:
            def fake_fetch(_lid, _key):
                return [{"id": "3", "name": "当日任务", "date_closed": "1798689600000"}]

            s_dry = clickup_pull.pull(
                conn, list_ids=("L1",), today="2026-12-31", fetch=fake_fetch, key="k", dry_run=True
            )
            self.assertEqual(s_dry["applied"], {})

            s_app = clickup_pull.pull(
                conn, list_ids=("L1",), today="2026-12-31", fetch=fake_fetch, key="k", dry_run=False
            )
            self.assertEqual(s_app["applied"].get("2026-12-31"), {"deleted": 0, "inserted": 1})
        finally:
            conn.close()

    def test_main_disabled_and_cred_error(self):
        err = io.StringIO()
        with patch.object(clickup_pull, "require_enabled", side_effect=IntegrationDisabled("off")), \
             contextlib.redirect_stderr(err):
            rc = clickup_pull.main([])
        self.assertEqual(rc, 2)

        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "t.db")
            init_db(db).close()
            err2 = io.StringIO()
            with patch.object(clickup_pull, "require_enabled", lambda _k: None), \
                 patch.object(clickup_pull, "init_db", lambda: init_db(db)), \
                 patch.object(clickup_pull, "pull", side_effect=CredError("no key")), \
                 contextlib.redirect_stderr(err2):
                rc2 = clickup_pull.main(["--days", "7", "--list", "L1", "--dry-run"])
            self.assertEqual(rc2, 2)
            self.assertIn("缺少 ClickUp 凭据", err2.getvalue())


class _FakeFillinClient:
    def __init__(self, *, existing=None, create_id="tid-1", get_name=None, exc=None):
        self._existing = existing or []
        self._create_id = create_id
        self._get_name = get_name
        self._exc = exc

    def list_tasks(self, _lid):
        if self._exc:
            raise self._exc
        return list(self._existing)

    def create_task(self, _lid, name, **_kw):
        self._created_name = name
        return {"id": self._create_id}

    def get_task(self, _tid):
        return {"id": self._create_id, "name": self._get_name if self._get_name is not None else self._created_name}


class TestClickupFillinBoundaries(unittest.TestCase):
    def test_parse_errors_and_help(self):
        with self.assertRaises(ValueError) as cm:
            clickup_fillin._parse(["-h"])
        self.assertEqual(str(cm.exception), "__help__")

        with self.assertRaises(ValueError):
            clickup_fillin._parse(["--unknown"])
        with self.assertRaises(ValueError):
            clickup_fillin._parse(["2026/12/31"])
        with self.assertRaises(ValueError):
            clickup_fillin._parse(["2026-12-31", "2027-01-01"])

        day, apply = clickup_fillin._parse(["2026-12-31", "--apply", "--dry-run"])
        self.assertEqual(day, "2026-12-31")
        self.assertFalse(apply)

    def test_run_branches(self):
        with patch.object(clickup_fillin, "LIST_FILLIN", "L_FILL"):
            rc, msg = clickup_fillin.run("2026-12-31", apply=False, key="k")
            self.assertEqual(rc, 0)
            self.assertIn("[dry-run]", msg)

            name = clickup_fillin.task_name("2026-12-31")
            rc_dup, msg_dup = clickup_fillin.run(
                "2026-12-31", apply=True, key="k",
                client=_FakeFillinClient(existing=[{"id": "x1", "name": name}]),
            )
            self.assertEqual(rc_dup, 0)
            self.assertIn("已存在", msg_dup)

            rc_ok, msg_ok = clickup_fillin.run(
                "2026-12-31", apply=True, key="k", client=_FakeFillinClient()
            )
            self.assertEqual(rc_ok, 0)
            self.assertIn("已建", msg_ok)

            rc_mis, msg_mis = clickup_fillin.run(
                "2026-12-31", apply=True, key="k",
                client=_FakeFillinClient(get_name="wrong-name"),
            )
            self.assertEqual(rc_mis, 1)
            self.assertIn("回读名不一致", msg_mis)

            rc_url, msg_url = clickup_fillin.run(
                "2026-12-31", apply=True, key="k",
                client=_FakeFillinClient(exc=urllib.error.URLError("offline")),
            )
            self.assertEqual(rc_url, 1)
            self.assertIn("网络不可达", msg_url)

    def test_main_guards(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(clickup_fillin.main(["-h"]), 0)

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(clickup_fillin.main(["--bad"]), 2)

        with patch.object(clickup_fillin, "require_enabled", side_effect=IntegrationDisabled("off")), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(clickup_fillin.main(["2026-12-31"]), 2)

        with patch.object(clickup_fillin, "require_enabled", lambda _k: None), \
             patch.object(clickup_fillin, "LIST_FILLIN", ""), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(clickup_fillin.main(["2026-12-31"]), 2)

        with patch.object(clickup_fillin, "require_enabled", lambda _k: None), \
             patch.object(clickup_fillin, "LIST_FILLIN", "L_FILL"), \
             patch.object(clickup_fillin, "load_creds", side_effect=CredError("missing")), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(clickup_fillin.main(["2026-12-31"]), 2)


if __name__ == "__main__":
    unittest.main()
