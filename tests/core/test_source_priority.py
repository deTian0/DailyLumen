"""P0.5: source_priority.merge — 冲突合并（手填 > 导出 > 截图）。"""
from __future__ import annotations

import unittest
from itertools import permutations

from review_tool.core.records import Record, SourceKind
from review_tool.core.source_priority import DEFAULT_PRIORITY, merge


def _rec(source_kind: SourceKind, value: float | int | str = 6.0, **kwargs) -> Record:
    base = {
        "date": "2026-12-02",
        "field": "sleep_h",
        "value": value,
        "unit": "h",
        "source_kind": source_kind,
        "source_name": f"src-{source_kind.value}",
        "confidence": 0.9,
    }
    base.update(kwargs)
    return Record(**base)


class TestDefaultPriority(unittest.TestCase):
    def test_order(self):
        self.assertEqual(
            DEFAULT_PRIORITY,
            (SourceKind.MANUAL, SourceKind.EXPORT_FILE, SourceKind.SCREENSHOT),
        )


class TestMergeByPriority(unittest.TestCase):
    """三来源两两排列：高优先级胜出，败者进 history。"""

    def test_all_pairwise_permutations(self):
        rank = {k: i for i, k in enumerate(DEFAULT_PRIORITY)}
        for a, b in permutations(DEFAULT_PRIORITY, 2):
            existing = _rec(a, value=1.0)
            incoming = _rec(b, value=2.0)
            chosen, history = merge(existing, incoming)
            if rank[a] < rank[b]:
                self.assertIs(chosen, existing, msg=f"{a} should beat {b}")
                self.assertEqual(history, (incoming,))
            else:
                self.assertIs(chosen, incoming, msg=f"{b} should beat {a}")
                self.assertEqual(history, (existing,))

    def test_manual_beats_export_and_screenshot(self):
        manual = _rec(SourceKind.MANUAL, value=7.0)
        export = _rec(SourceKind.EXPORT_FILE, value=6.5)
        shot = _rec(SourceKind.SCREENSHOT, value=6.0)

        chosen, history = merge(export, manual)
        self.assertIs(chosen, manual)
        self.assertEqual(history, (export,))

        chosen, history = merge(shot, manual)
        self.assertIs(chosen, manual)
        self.assertEqual(history, (shot,))

        # existing 已是 manual 时，低优先级 incoming 进 history
        chosen, history = merge(manual, export)
        self.assertIs(chosen, manual)
        self.assertEqual(history, (export,))

    def test_export_beats_screenshot(self):
        export = _rec(SourceKind.EXPORT_FILE, value=6.5)
        shot = _rec(SourceKind.SCREENSHOT, value=6.0)

        chosen, history = merge(shot, export)
        self.assertIs(chosen, export)
        self.assertEqual(history, (shot,))

        chosen, history = merge(export, shot)
        self.assertIs(chosen, export)
        self.assertEqual(history, (shot,))


class TestSameSourceLaterWins(unittest.TestCase):
    def test_same_source_incoming_overwrites(self):
        for kind in DEFAULT_PRIORITY:
            existing = _rec(kind, value=5.0, source_name="old")
            incoming = _rec(kind, value=8.0, source_name="new")
            chosen, history = merge(existing, incoming)
            self.assertIs(chosen, incoming)
            self.assertEqual(history, (existing,))
            self.assertEqual(chosen.value, 8.0)

    def test_overwritten_kept_in_history(self):
        existing = _rec(SourceKind.MANUAL, value=5.5, source_name="first")
        incoming = _rec(SourceKind.MANUAL, value=6.2, source_name="second")
        chosen, history = merge(existing, incoming)
        self.assertIs(chosen, incoming)
        self.assertEqual(len(history), 1)
        self.assertIs(history[0], existing)
        self.assertEqual(history[0].value, 5.5)
        self.assertEqual(history[0].source_name, "first")


class TestCustomPriority(unittest.TestCase):
    def test_custom_order_reverses_default(self):
        # screenshot 优先于 manual
        custom = (SourceKind.SCREENSHOT, SourceKind.EXPORT_FILE, SourceKind.MANUAL)
        shot = _rec(SourceKind.SCREENSHOT, value=1.0)
        manual = _rec(SourceKind.MANUAL, value=9.0)
        chosen, history = merge(manual, shot, priority=custom)
        self.assertIs(chosen, shot)
        self.assertEqual(history, (manual,))


if __name__ == "__main__":
    unittest.main()
