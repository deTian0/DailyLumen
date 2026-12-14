"""P3.1: md_data_block 抽出后行为与 vision_intake 再导出一致。"""
from __future__ import annotations

import os
import tempfile
import unittest

from review_tool.pipeline import md_data_block as mdb
from review_tool.pipeline import vision_intake as vi


class TestMdDataBlock(unittest.TestCase):
    def test_reexported_from_vision_intake(self):
        self.assertIs(vi.extract_data_block_body, mdb.extract_data_block_body)
        self.assertIs(vi.data_block_diff_lines, mdb.data_block_diff_lines)
        self.assertIs(vi.write_data_block_fields, mdb.write_data_block_fields)

    def test_write_roundtrip(self):
        text = (
            "# 复盘\n\n"
            "```data\n"
            "日期: 2099-01-03\n"
            "睡眠时长_h: 6.5\n"
            "```\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "d.md")
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            out = mdb.write_data_block_fields(path, {"手机屏幕_h": 3.5})
            self.assertTrue(out["changed"])
            self.assertTrue(out["written"])
            self.assertTrue(any("手机屏幕_h" in ln for ln in out["diff_lines"]))
            with open(path, encoding="utf-8") as f:
                body = mdb.extract_data_block_body(f.read())
            self.assertIn("手机屏幕_h: 3.5", body)


if __name__ == "__main__":
    unittest.main()
