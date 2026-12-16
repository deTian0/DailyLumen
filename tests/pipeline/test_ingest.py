"""ingest 端到端测试：解析 -> 补全评分 -> upsert 入库。"""
import contextlib
import io
import os
import shutil
import tempfile
import unittest

from review_tool.pipeline.ingest import ingest_all, ingest_path, iter_markdown
from review_tool.storage.db import count, fetch_all, init_db
from tests.sample_data import BODYWEIGHT_MD, EMPTY_EXERCISE_LINE, PROSE_MD, SAMPLE_MD


def _tmp_db():
    d = tempfile.mkdtemp()
    path = os.path.join(d, "test.db")
    return init_db(db_path=path), path


class TestIngestPath(unittest.TestCase):
    def setUp(self):
        self.conn, self.path = _tmp_db()
        self.indir = tempfile.mkdtemp()
        self.md = os.path.join(self.indir, "2026-08-05.md")
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(SAMPLE_MD)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.indir, ignore_errors=True)
        shutil.rmtree(os.path.dirname(self.path), ignore_errors=True)

    def test_ingest_single_file(self):
        ok = ingest_path(self.conn, self.md)
        self.assertTrue(ok)
        self.assertEqual(count(self.conn), 1)
        row = fetch_all(self.conn)[0]
        # 手填四维分保留
        self.assertEqual(row["health_score"], 4)
        self.assertEqual(row["work_score"], 6)
        # 系统分重算
        self.assertEqual(row["system_score"], 5.25)
        # 派生字段
        self.assertEqual(row["month"], 202608)
        # 三大营养素入库
        self.assertEqual(row["carbs_g"], 150)
        self.assertEqual(row["fat_g"], 40)
        self.assertEqual(row["protein_g"], 55)

    def test_ingest_missing_date_skipped(self):
        bad = os.path.join(self.indir, "nodate.md")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("随便写点没有日期的内容\n")
        ok = ingest_path(self.conn, bad)
        self.assertFalse(ok)
        self.assertEqual(count(self.conn), 0)
        os.remove(bad)

    def test_ingest_writes_personal_tracks(self):
        ok = ingest_path(self.conn, self.md)
        self.assertTrue(ok)
        rows = self.conn.execute(
            "SELECT track_key, category, item_key, done FROM personal_tracks "
            "WHERE date='2026-08-05' ORDER BY track_key"
        ).fetchall()
        got = [tuple(r) for r in rows]
        self.assertEqual(got, [
            ("coq10@morning", "服药", "coq10", 1),
            ("exia_am@morning", "服药", "exia_am", 1),
            ("skincare", "护肤", "skincare", 1),
        ])


class TestTrackPrune(unittest.TestCase):
    """`--prune-tracks`：以源 md 为权威集合，清掉规范 ID 变化后残留的旧键。"""

    def setUp(self):
        self.conn, self.path = _tmp_db()
        self.indir = tempfile.mkdtemp()
        self.md = os.path.join(self.indir, "2026-08-05.md")
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(SAMPLE_MD)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.indir, ignore_errors=True)
        shutil.rmtree(os.path.dirname(self.path), ignore_errors=True)

    def _keys(self):
        return [r[0] for r in self.conn.execute(
            "SELECT track_key FROM personal_tracks WHERE date='2026-08-05' "
            "ORDER BY track_key")]

    def _stale_row(self, key="movefree"):
        self.conn.execute(
            "INSERT INTO personal_tracks (date, track_key, category, item_key, item, done) "
            "VALUES ('2026-08-05', ?, '服药', ?, 'Move Free 红色 ×1', 1)",
            (key, key),
        )
        self.conn.commit()

    def test_prune_removes_stale_but_keeps_parsed(self):
        ingest_path(self.conn, self.md)
        self._stale_row("movefree")
        self.assertIn("movefree", self._keys())

        row = ingest_path(self.conn, self.md, prune_tracks=True)
        self.assertNotIn("movefree", self._keys())
        self.assertEqual(self._keys(),
                         ["coq10@morning", "exia_am@morning", "skincare"])
        self.assertEqual(row["_pruned_tracks"], ["movefree"])

    def test_default_does_not_prune(self):
        ingest_path(self.conn, self.md)
        self._stale_row("movefree")
        ingest_path(self.conn, self.md)          # 默认不清理
        self.assertIn("movefree", self._keys())

    def test_no_section_means_no_prune(self):
        """打卡章节解析不到时不敢清理（否则解析失败会被当成「已删除」）。"""
        ingest_path(self.conn, self.md)
        self._stale_row("movefree")
        # 把打卡章节整体删掉，只留日期
        with open(self.md, "w", encoding="utf-8") as f:
            f.write("## 二、今日三件事\n\n- 修 bug\n\n```data\n日期: 2026-08-05\n```\n")
        ingest_path(self.conn, self.md, prune_tracks=True)
        self.assertIn("movefree", self._keys())

    def test_idempotent(self):
        ingest_path(self.conn, self.md)
        self._stale_row("movefree")
        ingest_path(self.conn, self.md, prune_tracks=True)
        before = self._keys()
        ingest_path(self.conn, self.md, prune_tracks=True)
        self.assertEqual(self._keys(), before)

    def test_ingest_fills_missing_training_day(self):
        """training_day 空着时按 config 的训练日约定兜底，不留 NULL。"""
        md = os.path.join(self.indir, "2026-08-12.md")  # 周三 = 训练日
        with open(md, "w", encoding="utf-8") as f:
            f.write(SAMPLE_MD.replace("2026-08-05", "2026-08-12")
                    .replace("训练日: yes", "训练日: "))
        ingest_path(self.conn, md)
        row = self.conn.execute(
            "SELECT training_day FROM daily_reviews WHERE date='2026-08-12'"
        ).fetchone()
        self.assertEqual(row[0], 1)

    def test_ingest_does_not_erase_existing_on_rerun(self):
        """重跑 ingest 时，源文件里为空的字段不得把库中已有值刷掉。"""
        ingest_path(self.conn, self.md)
        # 模拟「AI 章节写完后手动补的 summary」存在于库中
        self.conn.execute(
            "UPDATE daily_reviews SET summary='人工补充的总结' WHERE date='2026-08-05'"
        )
        self.conn.commit()
        # 源文件里 summary 是「测试样例」，此处用一份不含 summary 的版本重跑
        lean = SAMPLE_MD.replace("一句话总结: 测试样例", "一句话总结: ")
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(lean)
        ingest_path(self.conn, self.md)
        row = self.conn.execute(
            "SELECT summary FROM daily_reviews WHERE date='2026-08-05'"
        ).fetchone()
        self.assertEqual(row[0], "人工补充的总结")

    def test_ingest_overwrite_mode_erases(self):
        ingest_path(self.conn, self.md)
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(SAMPLE_MD.replace("一句话总结: 测试样例", "一句话总结: "))
        ingest_path(self.conn, self.md, overwrite=True)
        row = self.conn.execute(
            "SELECT summary FROM daily_reviews WHERE date='2026-08-05'"
        ).fetchone()
        self.assertIsNone(row[0])


class TestIterMarkdown(unittest.TestCase):
    """扫描范围：递归收集，但跳过收件箱 / 草稿箱 / 历史源复盘。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        for sub in ("复盘/2026-08", "收件箱", "草稿箱", "历史源复盘"):
            os.makedirs(os.path.join(self.root, sub), exist_ok=True)
        for rel in ("复盘/2026-08/2026-08-05.md", "收件箱/截图.md",
                    "草稿箱/ai.md", "历史源复盘/2026-07-16.md", "根目录.md"):
            with open(os.path.join(self.root, rel), "w", encoding="utf-8") as f:
                f.write("x")

    def tearDown(self):
        for root, dirs, files in os.walk(self.root, topdown=False):
            for f in files:
                os.remove(os.path.join(root, f))
            for d in dirs:
                os.rmdir(os.path.join(root, d))
        os.rmdir(self.root)

    def test_skips_inbox_and_archive(self):
        names = [os.path.basename(p) for p in iter_markdown(self.root)]
        self.assertIn("2026-08-05.md", names)
        self.assertIn("根目录.md", names)
        self.assertNotIn("截图.md", names)          # 收件箱跳过
        self.assertNotIn("ai.md", names)            # 草稿箱跳过
        self.assertNotIn("2026-07-16.md", names)    # 历史源复盘跳过


class TestIngestAiDraftGuard(unittest.TestCase):
    """含草稿/pending 标记的 md 默认不入库。"""

    def setUp(self):
        self.conn, self.path = _tmp_db()
        self.indir = tempfile.mkdtemp()
        self.md = os.path.join(self.indir, "2026-08-05.md")
        body = SAMPLE_MD + "\n\n## 七、AI 评价与建议\n\n> ⚠️ **草稿 / 待人审**\n"
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(body)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.indir, ignore_errors=True)
        shutil.rmtree(os.path.dirname(self.path), ignore_errors=True)

    def test_skip_pending_by_default(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ok = ingest_path(self.conn, self.md)
        self.assertIsNone(ok)
        self.assertEqual(count(self.conn), 0)
        self.assertIn("未定稿", buf.getvalue())

    def test_allow_ai_draft_force(self):
        ok = ingest_path(self.conn, self.md, allow_ai_draft=True)
        self.assertTrue(ok)
        self.assertEqual(count(self.conn), 1)


class TestIngestAll(unittest.TestCase):
    def setUp(self):
        self.conn, self.path = _tmp_db()
        self.indir = tempfile.mkdtemp()
        for day in ("2026-08-05", "2026-08-06", "2026-08-07"):
            p = os.path.join(self.indir, f"{day}.md")
            with open(p, "w", encoding="utf-8") as f:
                f.write(SAMPLE_MD.replace("2026-08-05", day))

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.indir, ignore_errors=True)
        shutil.rmtree(os.path.dirname(self.path), ignore_errors=True)

    def test_ingest_all(self):
        n = ingest_all(self.conn, self.indir)
        self.assertEqual(n, 3)
        self.assertEqual(count(self.conn), 3)


class TestIngestBodyweight(unittest.TestCase):
    """端到端：描述里的俯卧撑 -> 运动时长入库 -> 训练日计入达标。"""

    def setUp(self):
        self.conn, self.path = _tmp_db()
        self.indir = tempfile.mkdtemp()
        self.md = os.path.join(self.indir, "2026-09-21.md")
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(BODYWEIGHT_MD)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.indir, ignore_errors=True)
        shutil.rmtree(os.path.dirname(self.path), ignore_errors=True)

    def test_derived_minutes_ingested(self):
        ingest_path(self.conn, self.md)
        row = fetch_all(self.conn)[0]
        self.assertEqual(row["exercise_min"], 10)
        self.assertEqual(row["exercise_src"], "derived")

    def test_rerun_does_not_duplicate_or_lose(self):
        ingest_path(self.conn, self.md)
        ingest_path(self.conn, self.md)
        rows = fetch_all(self.conn)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["exercise_min"], 10)

    def test_manual_value_wins_over_derivation(self):
        """数据块里填了运动时长后，折算不得叠加。"""
        p = os.path.join(self.indir, "manual.md")
        with open(p, "w", encoding="utf-8") as f:
            f.write(BODYWEIGHT_MD.replace(EMPTY_EXERCISE_LINE, "运动时长_min: 25"))
        ingest_path(self.conn, p)
        row = self.conn.execute(
            "SELECT exercise_min, exercise_src FROM daily_reviews WHERE date='2026-09-21'"
        ).fetchone()
        self.assertEqual(row[0], 25)
        self.assertEqual(row[1], "record")

    def test_ingest_all_reports_derived_count(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            n = ingest_all(self.conn, self.indir)
        self.assertEqual(n, 1)
        self.assertIn("描述折算", buf.getvalue())


class TestZeroFill(unittest.TestCase):
    """v1.3.2 口径：训练日未记录按 0 计，非训练日不动。"""

    def setUp(self):
        self.conn, self.path = _tmp_db()
        self.indir = tempfile.mkdtemp()

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.indir, ignore_errors=True)
        shutil.rmtree(os.path.dirname(self.path), ignore_errors=True)

    def _write(self, name: str, text: str) -> str:
        p = os.path.join(self.indir, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_training_day_without_exercise_records_zero(self):
        """训练日 + 无折算命中 -> exercise_min=0 / src=zero。"""
        # 2026-09-21 周一 = 训练日；把俯卧撑行换掉，折算不命中
        no_move = BODYWEIGHT_MD.replace("1. 做了二十个俯卧撑，而且有喝蛋白粉", "1. 写完周报")
        p = self._write("2026-09-21.md", no_move)
        ingest_path(self.conn, p)
        row = self.conn.execute(
            "SELECT training_day, exercise_min, exercise_src FROM daily_reviews"
        ).fetchone()
        self.assertEqual(row[0], 1)
        self.assertEqual(row[1], 0)
        self.assertEqual(row[2], "zero")

    def test_non_training_day_stays_null(self):
        """非训练日运动不是当天预期，exercise_min 保持 NULL。"""
        p = self._write("2026-08-10.md", PROSE_MD)  # 2026-08-10 周日
        ingest_path(self.conn, p)
        row = self.conn.execute(
            "SELECT training_day, exercise_min, exercise_src FROM daily_reviews"
        ).fetchone()
        self.assertEqual(row[0], 0)
        self.assertIsNone(row[1])
        self.assertIsNone(row[2])

    def test_explicit_zero_is_record_not_zero_src(self):
        """手填 0 是明确记录（src=record），不是口径兜底。"""
        no_move = BODYWEIGHT_MD.replace(
            EMPTY_EXERCISE_LINE, "运动时长_min: 0"
        ).replace("1. 做了二十个俯卧撑，而且有喝蛋白粉", "1. 写完周报")
        p = self._write("2026-09-21.md", no_move)
        ingest_path(self.conn, p)
        row = self.conn.execute(
            "SELECT exercise_min, exercise_src FROM daily_reviews"
        ).fetchone()
        self.assertEqual(row[0], 0)
        self.assertEqual(row[1], "record")


NUTRITION_MD = """# 2026-10-21 复盘

```data
日期: 2026-10-21
星期: 周三
训练日: 否
睡眠时长_h: 7.2
睡眠质量: 82
入睡时间: 23:10
屏幕时长_h: 8.5
深度工作_h: 3
学习投入_h: 1
生活投入_h: 1
饮食热量_kcal: 1500
碳水_g: 180
脂肪_g: 50
蛋白质_g: 70
```

## 附录 · 食物明细（可选）

| 餐次 | 食物 | 估算 kcal | 备注 |
|------|------|-----------|------|
| 早 | 燕麦 40g ＋ 牛奶 250ml | 380 | 估算 |
| 午 | 食堂两荤一素 | 约 700 | |
| 晚 | 小米粥 ＋ 鸡蛋 | ≈420 | |
"""


class TestIngestNutritionItems(unittest.TestCase):
    """v9 / M25：md 是权威，按日整体替换，可从 md 100% 重建。"""

    def setUp(self):
        self.conn, self.path = _tmp_db()
        self.indir = tempfile.mkdtemp()
        self.md = os.path.join(self.indir, "2026-10-21.md")
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(NUTRITION_MD)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.indir, ignore_errors=True)
        shutil.rmtree(os.path.dirname(self.path), ignore_errors=True)

    def _rows(self):
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM nutrition_items WHERE date='2026-10-21' ORDER BY seq")]

    def test_items_written(self):
        ingest_path(self.conn, self.md)
        rows = self._rows()
        self.assertEqual([r["item"] for r in rows],
                         ["燕麦 40g ＋ 牛奶 250ml", "食堂两荤一素", "小米粥 ＋ 鸡蛋"])
        self.assertEqual([r["meal"] for r in rows],
                         ["breakfast", "lunch", "dinner"])
        self.assertEqual([r["kcal"] for r in rows], [380.0, 700.0, 420.0])
        self.assertEqual([r["seq"] for r in rows], [0, 1, 2])

    def test_reingest_idempotent(self):
        ingest_path(self.conn, self.md)
        first = self._rows()
        ingest_path(self.conn, self.md)
        self.assertEqual(first, self._rows())

    def test_removed_line_disappears(self):
        ingest_path(self.conn, self.md)
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(NUTRITION_MD.replace("| 晚 | 小米粥 ＋ 鸡蛋 | ≈420 | |\n", ""))
        ingest_path(self.conn, self.md)
        self.assertEqual(len(self._rows()), 2)

    def test_empty_table_clears_day(self):
        ingest_path(self.conn, self.md)
        empty = NUTRITION_MD.split("| 餐次")[0] + (
            "| 餐次 | 食物 | 估算 kcal | 备注 |\n|---|---|---|---|\n| 早 |  |  |  |\n"
        )
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(empty)
        ingest_path(self.conn, self.md)
        self.assertEqual(self._rows(), [])

    def test_no_section_leaves_existing_rows(self):
        """文件压根没有该附录 → 不动库（区别于「附录存在但为空」）。"""
        ingest_path(self.conn, self.md)
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(NUTRITION_MD.split("## 附录 · 食物明细")[0])
        ingest_path(self.conn, self.md)
        self.assertEqual(len(self._rows()), 3)

    def test_does_not_touch_scores(self):
        """明细不参与四维评分（G5）。"""
        ingest_path(self.conn, self.md)
        before = dict(self.conn.execute(
            "SELECT health_score, work_score, learn_score, life_score, system_score "
            "FROM daily_reviews WHERE date='2026-10-21'").fetchone())
        with open(self.md, "w", encoding="utf-8") as f:
            f.write(NUTRITION_MD.replace(
                "| 晚 | 小米粥 ＋ 鸡蛋 | ≈420 | |",
                "| 晚 | 火锅 | 2000 | 估算 |"))
        ingest_path(self.conn, self.md)
        after = dict(self.conn.execute(
            "SELECT health_score, work_score, learn_score, life_score, system_score "
            "FROM daily_reviews WHERE date='2026-10-21'").fetchone())
        self.assertEqual(before, after)


LEARNING_PATH_CURRICULUM = """---
path: econ-macro
label: 宏观经济学
aliases: [宏观, 宏观经济]
status: active
start: 2026-12-01
weekly_hours: 4
---

## M01 基础 ｜ 先修：无
- [ ] U01 GDP ｜ 1h ｜ 教材
"""


def _learning_md(topic_line: str) -> str:
    return (
        SAMPLE_MD
        + "\n## 附录 · 学习记录\n\n"
        + f"- {topic_line}\n"
    )


class TestIngestLearningPathTopics(unittest.TestCase):
    """LP-C6：路径别名命中 → topic_key=path；静态冲突优先；无路径目录行为不变。"""

    def setUp(self):
        self.conn, self.path = _tmp_db()
        self.indir = tempfile.mkdtemp()
        self.paths_root = tempfile.mkdtemp()

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.indir, ignore_errors=True)
        shutil.rmtree(self.paths_root, ignore_errors=True)
        shutil.rmtree(os.path.dirname(self.path), ignore_errors=True)

    def _write_md(self, text: str) -> str:
        p = os.path.join(self.indir, "2026-08-05.md")
        with open(p, "wb") as f:
            f.write(text.replace("\r\n", "\n").encode("utf-8"))
        return p

    def _write_path(self, curriculum: str, dirname: str = "econ-macro") -> None:
        d = os.path.join(self.paths_root, dirname)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "02-课程体系.md"), "wb") as f:
            f.write(curriculum.replace("\r\n", "\n").encode("utf-8"))

    def _logs(self):
        return [dict(r) for r in self.conn.execute(
            "SELECT topic_key, topic, minutes, src FROM learning_logs "
            "WHERE date='2026-08-05' ORDER BY topic_key"
        )]

    def test_alias_maps_to_path_key(self):
        self._write_path(LEARNING_PATH_CURRICULUM)
        md = self._write_md(
            _learning_md("主题：宏观｜时长：60min｜来源：course｜产出：M01-U01 笔记")
        )
        ingest_path(self.conn, md, learning_paths_root=self.paths_root)
        rows = self._logs()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["topic_key"], "econ-macro")
        self.assertEqual(rows[0]["topic"], "宏观经济学")
        self.assertEqual(rows[0]["minutes"], 60.0)
        self.assertEqual(rows[0]["src"], "course")

    def test_static_topic_wins_on_conflict(self):
        conflict = LEARNING_PATH_CURRICULUM.replace("econ-macro", "python").replace(
            "宏观经济学", "假 Python"
        ).replace("宏观, 宏观经济", "PyFake")
        self._write_path(conflict, dirname="python")
        md = self._write_md(
            _learning_md("主题：Python｜时长：30min｜来源：self｜产出：练习")
        )
        ingest_path(self.conn, md, learning_paths_root=self.paths_root)
        rows = self._logs()
        self.assertEqual(rows[0]["topic_key"], "python")
        self.assertEqual(rows[0]["topic"], "Python")

    def test_no_paths_dir_matches_historical_static(self):
        md = self._write_md(
            _learning_md("主题：英语｜时长：20min｜来源：self")
        )
        missing = os.path.join(self.paths_root, "does-not-exist")
        ingest_path(self.conn, md, learning_paths_root=missing)
        rows = self._logs()
        self.assertEqual(rows[0]["topic_key"], "english")
        self.assertEqual(rows[0]["topic"], "英语")


if __name__ == "__main__":
    unittest.main()
