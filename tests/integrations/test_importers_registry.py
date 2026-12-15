"""P4.1: Importer 协议与注册表 sniff。"""
from __future__ import annotations

import tempfile
import unittest
from collections.abc import Iterable
from pathlib import Path

from review_tool.core.records import Record, SourceKind
from review_tool.integrations.importers.base import UnrecognizedImport
from review_tool.integrations.importers.registry import ImporterRegistry


class _JsonStub:
    name = "stub_json"

    def sniff(self, path: Path, head: bytes) -> bool:
        return path.suffix.lower() == ".json" and head.lstrip().startswith((b"{", b"["))

    def parse(self, path: Path) -> Iterable[Record]:
        yield Record(
            date="2099-01-06",
            field="sleep_h",
            value=7.0,
            unit="h",
            source_kind=SourceKind.EXPORT_FILE,
            source_name=path.name,
            confidence=1.0,
        )


class _CsvStub:
    name = "stub_csv"

    def sniff(self, path: Path, head: bytes) -> bool:
        return path.suffix.lower() == ".csv"

    def parse(self, path: Path) -> Iterable[Record]:
        return iter(())


class TestImporterRegistry(unittest.TestCase):
    def setUp(self):
        self.reg = ImporterRegistry()
        self.reg.register(_JsonStub())
        self.reg.register(_CsvStub())

    def test_sniff_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.json"
            p.write_text('{"x": 1}', encoding="utf-8")
            imp = self.reg.sniff(p)
            self.assertEqual(imp.name, "stub_json")
            recs = list(imp.parse(p))
            self.assertEqual(len(recs), 1)
            self.assertEqual(recs[0].source_kind, SourceKind.EXPORT_FILE)

    def test_unrecognized(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "notes.txt"
            p.write_text("hello", encoding="utf-8")
            with self.assertRaises(UnrecognizedImport) as cm:
                self.reg.sniff(p)
            self.assertIn("无法识别", str(cm.exception))

            imp, err = self.reg.sniff_or_error(p)
            self.assertIsNone(imp)
            assert err is not None
            self.assertEqual(err.code, "unrecognized")
            self.assertIn("无法识别", err.message)

    def test_duplicate_register(self):
        with self.assertRaises(ValueError):
            self.reg.register(_JsonStub())

    def test_order_first_match(self):
        # csv stub 后注册；json 不该被 csv 抢走
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.json"
            p.write_text("{}", encoding="utf-8")
            self.assertEqual(self.reg.sniff(p).name, "stub_json")
            c = Path(tmp) / "y.csv"
            c.write_text("a,b\n1,2\n", encoding="utf-8")
            self.assertEqual(self.reg.sniff(c).name, "stub_csv")

    def test_names_and_get(self):
        self.assertEqual(self.reg.names(), ["stub_json", "stub_csv"])
        self.assertIsNotNone(self.reg.get("stub_csv"))
        self.assertIsNone(self.reg.get("nope"))


if __name__ == "__main__":
    unittest.main()
