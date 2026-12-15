"""P4.3: mi_fitness_export（合成夹具；真实导出包列名待校验）。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from review_tool.integrations.importers.mi_fitness_export import (
    DEFAULT_MI_COLUMN_MAP,
    MiFitnessExportImporter,
)
from review_tool.integrations.importers.registry import ImporterRegistry

_FIX = Path(__file__).resolve().parents[1] / "fixtures" / "importers"


class TestMiFitnessExport(unittest.TestCase):
    def setUp(self):
        self.imp = MiFitnessExportImporter()

    def test_sniff_by_filename_and_parse(self):
        p = _FIX / "mi_fitness_sample.csv"
        # 夹具文件名不含 mi 提示 → 复制到带提示的临时名
        with tempfile.TemporaryDirectory() as tmp:
            named = Path(tmp) / "mi_fitness_export_2099.csv"
            named.write_bytes(p.read_bytes())
            self.assertTrue(self.imp.sniff(named, named.read_bytes()[:160]))
            recs = list(self.imp.parse(named))
        by = {}
        for r in recs:
            by.setdefault(r.date, {})[r.field] = r.value
        self.assertEqual(by["2099-03-01"]["sleep_h"], 6.8)
        self.assertEqual(by["2099-03-01"]["steps"], 10234)
        self.assertEqual(by["2099-03-01"]["heart_rate"], 58)
        self.assertEqual(by["2099-03-01"]["deep_sleep_pct"], 28)
        self.assertEqual(by["2099-03-02"]["sleep_h"], 7.1)

    def test_custom_column_map(self):
        imp = MiFitnessExportImporter({
            **DEFAULT_MI_COLUMN_MAP,
            "我的步数": "steps",
        })
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "zepp_day.csv"
            p.write_text("日期,我的步数\n2099-04-01,42\n", encoding="utf-8")
            self.assertTrue(imp.sniff(p, p.read_bytes()[:80]))
            recs = list(imp.parse(p))
        self.assertEqual(recs[0].field, "steps")
        self.assertEqual(recs[0].value, 42)

    def test_missing_date_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "xiaomi_bad.csv"
            p.write_text("步数,心率\n100,60\n", encoding="utf-8")
            with self.assertRaises(ValueError) as cm:
                list(self.imp.parse(p))
            self.assertIn("日期", str(cm.exception))

    def test_no_sniff_without_mi_hint(self):
        # 通用健康 CSV 不应被误认为 mi_fitness（无文件名提示时）
        p = _FIX / "health_sample.csv"
        self.assertFalse(self.imp.sniff(p, p.read_bytes()[:120]))


class TestMiFitnessRegistryOrder(unittest.TestCase):
    def test_mi_filename_wins_over_health_connect(self):
        from review_tool.integrations.importers.health_connect_csv import (
            register as reg_csv,
        )
        from review_tool.integrations.importers.mi_fitness_export import (
            register as reg_mi,
        )

        reg = ImporterRegistry()
        reg_mi(reg)
        reg_csv(reg)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "mi_fitness_day.csv"
            p.write_text(
                "日期,步数\n2099-05-01,1000\n",
                encoding="utf-8",
            )
            picked = reg.sniff(p)
        self.assertEqual(picked.name, "mi_fitness_export")


if __name__ == "__main__":
    unittest.main()
