"""P4.5: import_apply 预览 / 确认写入。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from review_tool.integrations.importers.generic_json import GenericJsonImporter
from review_tool.pipeline import import_apply as ia
from review_tool.pipeline import import_dir as idir
from review_tool.pipeline.import_dir import ImportCandidate
from review_tool.storage import source_repo as sr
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


class TestImportApply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "import"
        idir.ensure_import_tree(self.root)
        self.md_dir = Path(self.tmp.name) / "md"
        self.md_dir.mkdir()
        self.md = self.md_dir / "2099-01-06.md"
        self.md.write_text(SAMPLE_MD, encoding="utf-8", newline="\n")
        self.db = os.path.join(self.tmp.name, "t.db")
        self.conn = init_db(self.db)
        self.imp = GenericJsonImporter()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _candidate(self, name: str, body: str) -> ImportCandidate:
        p = self.root / name
        p.write_text(body, encoding="utf-8")
        return ImportCandidate(
            path=p, file_hash=idir.file_sha256(p), importer=self.imp,
        )

    def test_preview_keeps_manual_sleep(self):
        cand = self._candidate(
            "day.json",
            '{"date":"2099-01-06","sleep_h":8.0,"diet_kcal":1700}',
        )
        with mock.patch(
            "review_tool.pipeline.import_apply.review_md_path",
            lambda _d: str(self.md),
        ):
            pv = ia.preview_import(cand)
        self.assertTrue(pv.can_apply)
        # 睡眠与手填冲突 → 默认保留手填
        self.assertTrue(any(c["field"] == "sleep_h" for c in pv.conflicts))
        self.assertIn("饮食热量_kcal", pv.write_fields)
        self.assertNotIn("睡眠时长_h", pv.write_fields)

        out = ia.apply_import(
            cand, preview=pv, yes=False, conn=self.conn,
        )
        self.assertFalse(out["applied"])

        with mock.patch(
            "review_tool.pipeline.import_apply.review_md_path",
            lambda _d: str(self.md),
        ):
            out2 = ia.apply_import(
                cand, preview=pv, yes=True, conn=self.conn,
                import_root=self.root,
            )
        self.assertTrue(out2["applied"])
        body = self.md.read_text(encoding="utf-8")
        self.assertIn("饮食热量_kcal: 1700", body)
        self.assertIn("睡眠时长_h: 6.5", body)
        self.assertTrue(sr.is_file_imported(self.conn, cand.file_hash))
        self.assertFalse(cand.path.exists())
        self.assertTrue(Path(out2["processed_path"]).exists())

    def test_reject_blocks_apply(self):
        cand = self._candidate(
            "bad.json",
            '{"date":"2099-01-06","sleep_h":99}',  # 超上限 → range reject
        )
        with mock.patch(
            "review_tool.pipeline.import_apply.review_md_path",
            lambda _d: str(self.md),
        ):
            pv = ia.preview_import(cand)
        self.assertFalse(pv.can_apply)
        with self.assertRaises(ValueError):
            with mock.patch(
                "review_tool.pipeline.import_apply.review_md_path",
                lambda _d: str(self.md),
            ):
                ia.apply_import(cand, preview=pv, yes=True, conn=self.conn)


if __name__ == "__main__":
    unittest.main()
