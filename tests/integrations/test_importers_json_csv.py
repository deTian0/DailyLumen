"""P4.2: generic_json + health_connect_csv（合成夹具）。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from review_tool.integrations.importers.generic_json import (
    DEFAULT_JSON_FIELD_MAP,
    GenericJsonImporter,
)
from review_tool.integrations.importers.health_connect_csv import (
    HealthConnectCsvImporter,
)
from review_tool.integrations.importers.registry import ImporterRegistry

_FIX = Path(__file__).resolve().parents[1] / "fixtures" / "importers"


class TestGenericJson(unittest.TestCase):
    def setUp(self):
        self.imp = GenericJsonImporter()

    def test_sniff_and_parse_object(self):
        p = _FIX / "sample_day.json"
        head = p.read_bytes()[:64]
        self.assertTrue(self.imp.sniff(p, head))
        recs = list(self.imp.parse(p))
        fields = {r.field: r.value for r in recs}
        self.assertEqual(fields["sleep_h"], 7.5)
        self.assertEqual(fields["steps"], 8000)
        self.assertNotIn("未知列", fields)
        self.assertEqual(recs[0].date, "2099-01-06")

    def test_records_wrap_and_bom(self):
        p = _FIX / "records_wrap.json"
        recs = list(self.imp.parse(p))
        by_day = {}
        for r in recs:
            by_day.setdefault(r.date, {})[r.field] = r.value
        self.assertEqual(by_day["2099-01-08"]["diet_kcal"], 1800)
        self.assertEqual(by_day["2099-01-09"]["phone_h"], 3.2)

        with tempfile.TemporaryDirectory() as tmp:
            bom = Path(tmp) / "bom.json"
            bom.write_bytes(b"\xef\xbb\xbf" + b'{"date":"2099-01-01","sleep_h":6}')
            self.assertTrue(self.imp.sniff(bom, bom.read_bytes()[:8]))
            self.assertEqual(list(self.imp.parse(bom))[0].value, 6)

    def test_missing_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.json"
            p.write_text('{"sleep_h": 1}', encoding="utf-8")
            with self.assertRaises(ValueError):
                list(self.imp.parse(p))

    def test_custom_map(self):
        imp = GenericJsonImporter({**DEFAULT_JSON_FIELD_MAP, "my_sleep": "sleep_h"})
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "c.json"
            p.write_text('{"date":"2099-02-01","my_sleep":8}', encoding="utf-8")
            self.assertEqual(list(imp.parse(p))[0].value, 8)


class TestHealthConnectCsv(unittest.TestCase):
    def setUp(self):
        self.imp = HealthConnectCsvImporter()

    def test_bom_chinese_headers(self):
        p = _FIX / "health_sample.csv"
        self.assertTrue(self.imp.sniff(p, p.read_bytes()[:120]))
        recs = list(self.imp.parse(p))
        by = {}
        for r in recs:
            by.setdefault(r.date, {})[r.field] = r.value
        self.assertEqual(by["2099-01-06"]["sleep_h"], 6.5)
        self.assertEqual(by["2099-01-06"]["steps"], 12345)
        self.assertEqual(by["2099-01-06"]["heart_rate"], 62)
        self.assertEqual(by["2099-01-07"]["sleep_h"], 7.25)

    def test_missing_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "health.csv"
            p.write_text("foo,bar\n1,2\n", encoding="utf-8")
            with self.assertRaises(ValueError) as cm:
                list(self.imp.parse(p))
            self.assertIn("日期", str(cm.exception))

    def test_date_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "steps_export.csv"
            p.write_text(
                "Date,Steps\n01/15/2099,500\n2099-01-16T08:00:00,600\n",
                encoding="utf-8",
            )
            # sniff by filename hint
            self.assertTrue(self.imp.sniff(p, p.read_bytes()[:80]))
            recs = list(self.imp.parse(p))
            days = {r.date for r in recs}
            self.assertIn("2099-01-15", days)
            self.assertIn("2099-01-16", days)


class TestRegistryIntegration(unittest.TestCase):
    def test_default_sniff_picks_importers(self):
        # 触发默认登记
        from review_tool.integrations.importers import generic_json as _  # noqa: F401
        from review_tool.integrations.importers import health_connect_csv as _2  # noqa: F401

        reg = ImporterRegistry()
        from review_tool.integrations.importers.generic_json import register as reg_json
        from review_tool.integrations.importers.health_connect_csv import (
            register as reg_csv,
        )

        reg_json(reg)
        reg_csv(reg)
        j = reg.sniff(_FIX / "sample_day.json")
        self.assertEqual(j.name, "generic_json")
        c = reg.sniff(_FIX / "health_sample.csv")
        self.assertEqual(c.name, "health_connect_csv")


if __name__ == "__main__":
    unittest.main()
