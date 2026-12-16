"""pipeline.paths 目录扫描与脚手架测试（LP-C5）。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from review_tool import config
from review_tool.pipeline import paths as paths_mod
from review_tool.settings import DEFAULT_LEARNING_PATHS_DIR, load_settings

CURRICULUM = """---
path: econ-macro
label: 宏观经济学
aliases: [宏观, 宏观经济]
status: active
start: 2026-12-16
target_end: 2027-06-30
weekly_hours: 4
---

## M01 国民收入核算 ｜ 先修：无
- [x] U01 GDP ｜ 1.5h ｜ 曼昆 Ch23
- [ ] U02 名义与实际 ｜ 1h ｜ 曼昆 Ch23
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))


class TestSettingsLearningPathsDir(unittest.TestCase):
    def test_default_under_local(self):
        self.assertTrue(DEFAULT_LEARNING_PATHS_DIR.replace("\\", "/").endswith("local/学习路径"))
        s = load_settings(env_path="", environ={}, apply_to_environ=False)
        self.assertTrue(s.learning_paths_dir.replace("\\", "/").endswith("local/学习路径"))
        self.assertEqual(config.LEARNING_PATHS_DIR, config.SETTINGS.learning_paths_dir)

    def test_env_override_relative(self):
        s = load_settings(
            env_path="",
            environ={"DAILYLUMEN_LEARNING_PATHS_DIR": "tmp_paths_root"},
            apply_to_environ=False,
        )
        self.assertTrue(s.learning_paths_dir.endswith(os.path.join("tmp_paths_root")) or
                        s.learning_paths_dir.replace("\\", "/").endswith("tmp_paths_root"))


class TestLoadPaths(unittest.TestCase):
    def test_missing_root_returns_empty(self):
        with tempfile.TemporaryDirectory() as td:
            missing = os.path.join(td, "nope")
            self.assertEqual(paths_mod.load_paths(missing), [])

    def test_scan_and_load_path(self):
        with tempfile.TemporaryDirectory() as td:
            topic = Path(td) / "econ-macro"
            _write(topic / "02-课程体系.md", CURRICULUM)
            # noise
            _write(Path(td) / "readme.md", "# hi\n")
            (Path(td) / "empty_dir").mkdir()
            items = paths_mod.load_paths(td)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["key"], "econ-macro")
            self.assertEqual(items[0]["progress"]["units_done"], 1)
            one = paths_mod.load_path("econ-macro", root=td)
            self.assertIsNotNone(one)
            self.assertEqual(one["meta"]["label"], "宏观经济学")
            self.assertIsNone(paths_mod.load_path("missing", root=td))

    def test_topic_catalog_and_merge_static_priority(self):
        with tempfile.TemporaryDirectory() as td:
            # conflict with static key "python"
            conflict = """---
path: python
label: 假 Python
aliases: [PyFake]
status: active
start: 2026-01-01
weekly_hours: 2
---
## M01 A ｜ 先修：无
- [ ] U01 a ｜ 1h ｜ x
"""
            _write(Path(td) / "python" / "02-课程体系.md", conflict)
            _write(Path(td) / "econ-macro" / "02-课程体系.md", CURRICULUM)
            cat = paths_mod.topic_catalog(td)
            keys = {c["key"] for c in cat}
            self.assertIn("python", keys)
            self.assertIn("econ-macro", keys)

            merged = paths_mod.merged_learning_topics(td)
            by_key = {t["key"]: t for t in merged}
            # static wins for python
            self.assertEqual(by_key["python"]["label"], "Python")
            self.assertIn("econ-macro", by_key)
            self.assertEqual(by_key["econ-macro"]["label"], "宏观经济学")


class TestScaffoldPath(unittest.TestCase):
    def test_scaffold_copies_and_fills(self):
        with tempfile.TemporaryDirectory() as td:
            dest = paths_mod.scaffold_path(
                "宏观经济学",
                "econ-macro",
                root=td,
                start="2026-12-16",
            )
            self.assertTrue(os.path.isdir(dest))
            cpath = os.path.join(dest, "02-课程体系.md")
            text = Path(cpath).read_text(encoding="utf-8")
            self.assertIn("path: econ-macro", text)
            self.assertIn("label: 宏观经济学", text)
            self.assertIn("start: 2026-12-16", text)
            self.assertNotIn("{{path}}", text)
            loaded = paths_mod.load_path("econ-macro", root=td)
            self.assertIsNotNone(loaded)

    def test_scaffold_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            paths_mod.scaffold_path("A", "k1", root=td, start="2026-01-01")
            with self.assertRaises(FileExistsError):
                paths_mod.scaffold_path("A", "k1", root=td, start="2026-01-01")


class TestLoadPathDocs(unittest.TestCase):
    def test_docs_truncate_and_last_sections(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "demo"
            _write(
                d / "02-课程体系.md",
                "---\npath: demo\nlabel: 演示\nstatus: active\n---\n## M01 A ｜ 先修：无\n- [ ] U01 x ｜ 1h\n",
            )
            _write(d / "01-知识地图.md", "# map\n" + ("x" * 100))
            _write(d / "选材表.md", "# mat\nrow\n")
            weekly = "# 周检\n\n## 2026-01-01 周检\na\n\n## 2026-01-08 周检\nb\n\n## 2026-01-15 周检\nc\n"
            _write(d / "周检.md", weekly)
            docs = paths_mod.load_path_docs("demo", root=td, max_chars=40, weekly_sections=2)
            self.assertIsNotNone(docs)
            self.assertTrue(docs["knowledge_map"]["truncated"])
            self.assertIn("已截断", docs["knowledge_map"]["text"])
            wr = docs["weekly_reviews"]["text"]
            self.assertIn("2026-01-08", wr)
            self.assertIn("2026-01-15", wr)
            self.assertNotIn("2026-01-01", wr)


if __name__ == "__main__":
    unittest.main()
