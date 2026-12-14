"""C1: 周期复盘自动草稿（week --draft + Web 预览）测试。"""
from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from review_tool.api.app import create_app
from review_tool.api.routes_reports import build_router
from review_tool.reports import analyze
from review_tool.reports.analyze_render import (
    WEEK_DRAFT_MARKER,
    render_week_draft_md,
    resolve_week_md_path,
    write_week_draft_md,
)
from review_tool.storage.db import init_db, upsert


class TestWeekDraft(unittest.TestCase):
    def _seed(self, db: str) -> None:
        conn = init_db(db)
        try:
            for d in ("2026-10-12", "2026-10-13", "2026-10-14"):
                upsert(conn, {
                    "date": d,
                    "iso_week": 42,
                    "month": 202610,
                    "health_score": 7,
                    "work_score": 7,
                    "learn_score": 6,
                    "life_score": 7,
                    "system_score": 6.75,
                    "sleep_h": 7.5,
                })
            conn.commit()
        finally:
            conn.close()

    def test_draft_contains_pending_marker_and_never_overwrites_formal(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "r.db")
            out_root = os.path.join(tmp, "gen")
            self._seed(db)
            conn = init_db(db)
            try:
                md = render_week_draft_md(conn, 42)
                self.assertIsNotNone(md)
                assert md is not None
                self.assertIn(WEEK_DRAFT_MARKER, md)
                self.assertIn("待确认", md)
                self.assertIn("## 三、数据要点", md)
                self.assertIn("## 八、承诺兑现", md)

                # 写草稿成功
                path, status = write_week_draft_md(conn, 42, root=out_root)
                self.assertEqual(status, "written")
                self.assertTrue(path.endswith("-草稿.md"))
                self.assertTrue(os.path.isfile(path))

                # 再次写不覆盖已有草稿
                _, st2 = write_week_draft_md(conn, 42, root=out_root)
                self.assertEqual(st2, "skipped")

                # 正式周总结已存在时，拒绝覆盖且不动正式件
                formal = resolve_week_md_path(conn, 42, root=out_root)
                assert formal is not None
                with open(formal, "w", encoding="utf-8") as f:
                    f.write("# 正式手写周总结\n")
                p3, st3 = write_week_draft_md(conn, 42, root=out_root)
                self.assertEqual(st3, "formal_exists")
                self.assertEqual(p3, formal)
                with open(formal, encoding="utf-8") as f:
                    self.assertEqual(f.read(), "# 正式手写周总结\n")
            finally:
                conn.close()

    def test_cli_week_draft_and_web_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "r.db")
            self._seed(db)

            # CLI week 42 --draft
            buf = io.StringIO()
            with patch.object(analyze, "init_db", lambda: init_db(db)), \
                 patch("review_tool.reports.analyze_render.GENERATED_DIR", os.path.join(tmp, "gen")), \
                 contextlib.redirect_stdout(buf):
                rc = analyze.main(["week", "42", "--draft"])
            self.assertEqual(rc, 0)
            self.assertIn("[written]", buf.getvalue())

            # Web API /api/reports/week/draft
            app = create_app(extra_routers=[build_router(db_path=db)], dist_dir=tmp)
            client = TestClient(app, base_url="http://127.0.0.1")
            r = client.get("/api/reports/week/draft", params={"year": 2026, "week": 42})
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertTrue(body["pending"])
            self.assertIn("待确认", body["markdown"])
            self.assertTrue(body["filename"].endswith("-草稿.md"))


if __name__ == "__main__":
    unittest.main()
