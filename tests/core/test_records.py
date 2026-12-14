"""P0.1: Record / SourceKind / confidence 约束。"""
from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError

from review_tool.core.records import Record, SourceKind, clamp_confidence


def _rec(**kwargs) -> Record:
    base = {
        "date": "2026-12-02",
        "field": "sleep_h",
        "value": 6.07,
        "unit": "h",
        "source_kind": SourceKind.SCREENSHOT,
        "source_name": "Xiaomi Watch 5",
        "confidence": 0.9,
    }
    base.update(kwargs)
    return Record(**base)


class TestSourceKind(unittest.TestCase):
    def test_values(self):
        self.assertEqual(SourceKind.SCREENSHOT.value, "screenshot")
        self.assertEqual(SourceKind.EXPORT_FILE.value, "export_file")
        self.assertEqual(SourceKind.MANUAL.value, "manual")

    def test_str_enum_comparable(self):
        self.assertEqual(SourceKind("manual"), SourceKind.MANUAL)
        self.assertEqual({SourceKind.MANUAL, SourceKind.SCREENSHOT}, {
            SourceKind.MANUAL,
            SourceKind.SCREENSHOT,
        })


class TestClampConfidence(unittest.TestCase):
    def test_in_range(self):
        self.assertEqual(clamp_confidence(0.0), 0.0)
        self.assertEqual(clamp_confidence(1.0), 1.0)
        self.assertEqual(clamp_confidence(0.42), 0.42)

    def test_clamps_and_rejects_non_finite(self):
        self.assertEqual(clamp_confidence(-0.1), 0.0)
        self.assertEqual(clamp_confidence(1.5), 1.0)
        self.assertEqual(clamp_confidence(float("nan")), 0.0)
        self.assertEqual(clamp_confidence(float("inf")), 0.0)
        self.assertEqual(clamp_confidence("nope"), 0.0)  # type: ignore[arg-type]


class TestRecord(unittest.TestCase):
    def test_frozen(self):
        r = _rec()
        with self.assertRaises(FrozenInstanceError):
            r.value = 7.0  # type: ignore[misc]

    def test_valid_construction(self):
        r = _rec(value="01:22", unit=None, is_estimated=True, is_partial=True)
        self.assertEqual(r.date, "2026-12-02")
        self.assertEqual(r.value, "01:22")
        self.assertIsNone(r.unit)
        self.assertTrue(r.is_estimated)
        self.assertTrue(r.is_partial)

    def test_confidence_clamped_on_init(self):
        self.assertEqual(_rec(confidence=2.0).confidence, 1.0)
        self.assertEqual(_rec(confidence=-1).confidence, 0.0)

    def test_rejects_bad_date(self):
        with self.assertRaises(ValueError):
            _rec(date="2026/12/02")
        with self.assertRaises(ValueError):
            _rec(date="")

    def test_rejects_empty_field_or_source(self):
        with self.assertRaises(ValueError):
            _rec(field="  ")
        with self.assertRaises(ValueError):
            _rec(source_name="")

    def test_rejects_bad_value_type(self):
        with self.assertRaises(TypeError):
            _rec(value=[1, 2])  # type: ignore[arg-type]

    def test_rejects_non_source_kind(self):
        with self.assertRaises(TypeError):
            _rec(source_kind="screenshot")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
