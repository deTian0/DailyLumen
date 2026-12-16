"""P0.2: FieldSpec/TemplateSpec 与 KIND_FIELD_ALLOWLIST 旧键兼容。"""
from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError

from review_tool.core import llm_contract as lc
from review_tool.core.vision_templates import (
    DIET_DAY,
    KIND_ALIASES,
    MI_SLEEP_DAY,
    SCREEN_TIME_APP_LIST,
    SCREEN_TIME_DAY,
    TEMPLATES_BY_KIND,
    FieldSpec,
    resolve_template,
    template_as_dict,
)
from review_tool.pipeline.vision_intake import KIND_FIELD_ALLOWLIST, VISION_KINDS


class TestTemplateSpecs(unittest.TestCase):
    def test_mi_sleep_required_and_ranges(self):
        names = MI_SLEEP_DAY.field_names()
        self.assertIn("sleep_h", names)
        self.assertIn("bedtime", names)
        self.assertIn("deep_sleep_pct", names)
        self.assertIn("awake_count", names)
        self.assertIn("sleep_quality", names)
        self.assertIn("sleep_efficiency_pct", names)
        self.assertIn("bedtime_dev_min", names)
        self.assertEqual(set(MI_SLEEP_DAY.required_names()), {"date", "sleep_h", "bedtime"})
        sleep_h = MI_SLEEP_DAY.get("sleep_h")
        assert sleep_h is not None
        self.assertEqual(sleep_h.min, 0.01)
        self.assertEqual(sleep_h.max, 14.0)
        wake = MI_SLEEP_DAY.get("wake_time")
        assert wake is not None
        self.assertTrue(wake.allow_estimate)
        eff = MI_SLEEP_DAY.get("sleep_efficiency_pct")
        assert eff is not None
        self.assertEqual(eff.min, 0.0)
        self.assertEqual(eff.max, 100.0)
        dev = MI_SLEEP_DAY.get("bedtime_dev_min")
        assert dev is not None
        self.assertEqual(dev.type, "regularity_min")
        self.assertEqual(dev.min, -180.0)
        self.assertEqual(dev.max, 180.0)

    def test_screen_templates(self):
        self.assertIn("phone_h", SCREEN_TIME_DAY.required_names())
        self.assertIn("app_usage", SCREEN_TIME_APP_LIST.required_names())
        phone = SCREEN_TIME_DAY.get("phone_h")
        assert phone is not None
        self.assertEqual(phone.max, 24.0)

    def test_frozen(self):
        with self.assertRaises(FrozenInstanceError):
            MI_SLEEP_DAY.kind = "x"  # type: ignore[misc]
        f = FieldSpec(
            name="x", type="float", unit=None, min=None, max=None,
            required=False, allow_estimate=False,
        )
        with self.assertRaises(FrozenInstanceError):
            f.name = "y"  # type: ignore[misc]

    def test_resolve_aliases(self):
        self.assertIs(resolve_template("mi-sleep"), MI_SLEEP_DAY)
        self.assertIs(resolve_template("sleep"), MI_SLEEP_DAY)
        self.assertIs(resolve_template("screen-day"), SCREEN_TIME_DAY)
        self.assertIs(resolve_template("screen"), SCREEN_TIME_DAY)
        self.assertIs(resolve_template("screen-apps"), SCREEN_TIME_APP_LIST)
        self.assertIs(resolve_template("diet"), DIET_DAY)
        self.assertIsNone(resolve_template("auto"))
        self.assertIsNone(resolve_template("unknown-kind"))

    def test_registry_complete(self):
        for spec in (MI_SLEEP_DAY, SCREEN_TIME_DAY, SCREEN_TIME_APP_LIST, DIET_DAY):
            self.assertIs(TEMPLATES_BY_KIND[spec.kind], spec)
            d = template_as_dict(spec)
            self.assertEqual(d["kind"], spec.kind)
            self.assertEqual(len(d["fields"]), len(spec.fields))


class TestKindAllowlistCompat(unittest.TestCase):
    """旧 CLI kind 白名单键与字段不得被本轮模板声明破坏。"""

    def test_legacy_vision_kinds_unchanged(self):
        # 旧四键必须仍在；本轮可追加 mi-sleep / screen-day / screen-apps
        for k in ("auto", "diet", "sleep", "screen"):
            self.assertIn(k, VISION_KINDS)
            self.assertIn(k, KIND_FIELD_ALLOWLIST)

    def test_legacy_allowlist_field_tuples(self):
        self.assertEqual(KIND_FIELD_ALLOWLIST["auto"], lc.CONTRACT_DATA_FIELDS)
        self.assertEqual(KIND_FIELD_ALLOWLIST["diet"], lc.DIET_FIELDS + ("体重_kg",))
        self.assertEqual(KIND_FIELD_ALLOWLIST["sleep"], lc.SLEEP_FIELDS)
        self.assertEqual(KIND_FIELD_ALLOWLIST["screen"], ("手机屏幕_h",))

    def test_new_aliases_do_not_remove_legacy(self):
        for legacy in ("auto", "diet", "sleep", "screen"):
            self.assertIn(legacy, KIND_ALIASES)


if __name__ == "__main__":
    unittest.main()
