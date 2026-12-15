"""P4.6: CLI ``import`` — dry-run / --yes / 冲突预览。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from review_tool.pipeline import import_cmd as ic
from review_tool.pipeline import import_dir as idir
from review_tool.storage.db import init_db

SAMPLE_MD = """# 每日复盘 · 2099-01-06（星期二）

## 附录 · 系统数据

```data
日期: 2099-01-06
星期: 星期二
睡眠时长_h: 6.5
饮食热量_kcal:
手机屏幕_h:
```
"""


class TestImportCmd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "import"
        idir.ensure_import_tree(self.root)
        self.md_dir = Path(self.tmp.name) / "md"
        self.md_dir.mkdir()
        self.md = self.md_dir / "2099-01-06.md"
        self.md.write_text(SAMPLE_MD, encoding="utf-8", newline="\n")
        self.db = os.path.join(self.tmp.name, "t.db")
        conn = init_db(self.db)
        conn.close()
        (self.root / "day.json").write_text(
            '{"date":"2099-01-06","sleep_h":8.0,"diet_kcal":1700}',
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_yes_dry_run_mutex(self):
        with self.assertRaises(ValueError):
            ic._parse(["--yes", "--dry-run"])

    def test_dry_run_preview_no_write(self):
        md0 = self.md.read_text(encoding="utf-8")
        with mock.patch(
            "review_tool.pipeline.import_apply.review_md_path",
            lambda _d: str(self.md),
        ):
            rc = ic.main(["--dir", str(self.root), "--db", self.db, "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.md.read_text(encoding="utf-8"), md0)
        # 文件仍在导入根（未搬到 processed）
        self.assertTrue((self.root / "day.json").is_file())

    def test_yes_writes_and_reports_conflicts(self):
        with mock.patch(
            "review_tool.pipeline.import_apply.review_md_path",
            lambda _d: str(self.md),
        ):
            # 捕获 stdout JSON
            import io
            import sys

            buf = io.StringIO()
            old = sys.stdout
            sys.stdout = buf
            try:
                rc = ic.main([
                    "--dir", str(self.root), "--db", self.db, "--yes", "--json",
                ])
            finally:
                sys.stdout = old
        self.assertEqual(rc, 0)
        summary = json.loads(buf.getvalue())
        self.assertTrue(summary["yes"])
        self.assertEqual(len(summary["applied"]), 1)
        pv = summary["previews"][0]
        self.assertTrue(any(c["field"] == "sleep_h" for c in pv.get("conflicts") or []))
        text = self.md.read_text(encoding="utf-8")
        self.assertIn("饮食热量_kcal: 1700", text)
        self.assertIn("睡眠时长_h: 6.5", text)  # 手填优先保留
        self.assertFalse((self.root / "day.json").exists())


if __name__ == "__main__":
    unittest.main()
