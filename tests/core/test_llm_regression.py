"""C6 / J4: LLM 契约版本号与 tests/fixtures/llm/ 离线回归样例集测试。"""
from __future__ import annotations

import glob
import json
import os
import tempfile
import unittest

from review_tool.core.experiments import evaluate, recommend
from review_tool.core.llm_contract import (
    CONTRACT_SCHEMA_VERSION,
    PROMPT_VERSIONS,
    contract_meta,
    parse_model_structured,
)
from review_tool.pipeline.llm_runlog import read_llm_last_run, sanitize_run_record, write_llm_last_run

_FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "..", "fixtures", "llm")


def _load_fixtures() -> list[tuple[str, dict]]:
    paths = sorted(glob.glob(os.path.join(_FIXTURES_DIR, "*.json")))
    out: list[tuple[str, dict]] = []
    for fp in paths:
        with open(fp, encoding="utf-8") as f:
            out.append((fp, json.load(f)))
    return out


class TestLlmContractRegression(unittest.TestCase):
    def test_contract_versions_present(self):
        self.assertTrue(CONTRACT_SCHEMA_VERSION)
        for task in ("vision_auto", "vision_diet", "vision_sleep", "vision_screen", "daily_review", "report_polish"):
            self.assertIn(task, PROMPT_VERSIONS)
            meta = contract_meta(task)
            self.assertEqual(meta["schema_version"], CONTRACT_SCHEMA_VERSION)
            self.assertTrue(meta["prompt_version"].startswith("v"))

    def test_runlog_persists_versions_and_blocks_raw_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "llm_last_run.json")
            sanitized = sanitize_run_record({
                "command": "llm-vision",
                "mode": "deepseek",
                "ok": True,
                "prompt_version": "v1.2",
                "schema_version": CONTRACT_SCHEMA_VERSION,
                "prompt": "SECRET PROMPT BODY",
            })
            self.assertEqual(sanitized["prompt_version"], "v1.2")
            self.assertEqual(sanitized["schema_version"], CONTRACT_SCHEMA_VERSION)
            self.assertNotIn("prompt", sanitized)

            write_llm_last_run(sanitized, path=p)
            back = read_llm_last_run(path=p)
            self.assertIsNotNone(back)
            assert back is not None
            self.assertEqual(back["prompt_version"], "v1.2")
            self.assertEqual(back["schema_version"], CONTRACT_SCHEMA_VERSION)

    def test_all_recorded_fixtures_pass_contract_regression(self):
        fixtures = _load_fixtures()
        self.assertGreaterEqual(len(fixtures), 3, "tests/fixtures/llm/ 应至少含 3 个回归样例")
        vision_n = 0
        exp_n = 0
        for fp, case in fixtures:
            kind = case.get("kind") or "vision"
            with self.subTest(fixture=case.get("name") or fp):
                if kind == "experiments":
                    exp_n += 1
                    self._assert_experiments_fixture(case)
                else:
                    vision_n += 1
                    self._assert_vision_fixture(case)
        self.assertGreaterEqual(vision_n, 3)
        self.assertGreaterEqual(exp_n, 1, "J4：应含 experiments 回归样例")

    def _assert_vision_fixture(self, case: dict) -> None:
        norm, cls = parse_model_structured(case["recorded_response"])
        clean = {k: v for k, v in norm.items() if k != "_unknown"}
        self.assertEqual(clean, case["expected_fields"])
        for opt in case.get("expected_optional_missing_contains") or []:
            self.assertIn(opt, cls["optional_missing"])

    def _assert_experiments_fixture(self, case: dict) -> None:
        task = case.get("task") or ""
        if task == "experiment_recommend" or "signals" in case:
            out = recommend(case["signals"], case.get("history"))
            exp = case["expected"]
            self.assertLessEqual(len(out), exp["max_len"])
            metrics = [p["metric"] for p in out]
            self.assertEqual(metrics, exp["metrics"][: len(metrics)])
            for p in out:
                self.assertEqual(p["direction"], exp["directions"][p["metric"]])
            return
        if task == "experiment_evaluate" or "cases" in case:
            for sub in case["cases"]:
                with self.subTest(case=sub["name"]):
                    r = evaluate(
                        sub["before"],
                        sub["after"],
                        direction=sub["direction"],
                        min_days=sub.get("min_days", 21),
                    )
                    self.assertEqual(r["outcome"], sub["expected_outcome"])
            return
        self.fail(f"未知 experiments 样例结构: {case.get('name')}")


if __name__ == "__main__":
    unittest.main()
