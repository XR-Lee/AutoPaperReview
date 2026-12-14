"""Read-only checks that published numbers name their tree and their source file."""

from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class DocumentConsistencyTests(unittest.TestCase):
    def test_fixed_eval_records_that_pr_40_merged(self) -> None:
        text = (ROOT / "docs" / "fixed-eval.md").read_text(encoding="utf-8")
        self.assertTrue("2026-10-30" in text, "fixed-eval.md does not date the PR #40 merge")
        self.assertTrue("PR #40" in text, "fixed-eval.md does not name PR #40")
        self.assertNotIn("is not merged", text)
        self.assertNotIn("is not copied", text)

    def test_readers_can_tell_the_tag_from_main_and_pre_release(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        chinese = (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
        metrics = (ROOT / "docs" / "metrics.md").read_text(encoding="utf-8")
        branching = (ROOT / "docs" / "branching.md").read_text(encoding="utf-8")
        features = (ROOT / "docs" / "features.md").read_text(encoding="utf-8")
        roadmap = (ROOT / "docs" / "roadmap.md").read_text(encoding="utf-8")
        named = {
            "README.md": readme,
            "docs/metrics.md": metrics,
            "docs/branching.md": branching,
            "docs/features.md": features,
            "docs/roadmap.md": roadmap,
        }
        for name, text in named.items():
            self.assertTrue("pre-release" in text, f"{name} does not name pre-release")
            self.assertTrue("#93" in text, f"{name} does not name #93")
            self.assertTrue("skipped" in text.casefold(), f"{name} does not say Gate 2 was skipped")
        self.assertTrue("pre-release" in chinese, "README.zh-CN.md does not name pre-release")
        self.assertTrue("#93" in chinese, "README.zh-CN.md does not name #93")
        self.assertTrue("跳过" in chinese, "README.zh-CN.md does not say Gate 2 was skipped")
        self.assertTrue("0.1.11" in readme and "0.1.11" in chinese, "a README omits tag 0.1.11")

    def test_headline_gate_numbers_are_in_the_named_reports(self) -> None:
        metrics = (ROOT / "docs" / "metrics.md").read_text(encoding="utf-8")
        gate1 = (
            ROOT / "benchmarks" / "promotion" / "reports" / "2026-11-25-gate1-grok192-candidate-vs-main.md"
        ).read_text(encoding="utf-8")
        gate2 = (
            ROOT / "benchmarks" / "promotion" / "reports" / "2026-11-25-gate2-opus-holdout-candidate-vs-main.md"
        ).read_text(encoding="utf-8")
        self.assertTrue("2026-11-25-gate1-grok192-candidate-vs-main.md" in metrics, "metrics.md does not cite the Gate 1 report")
        self.assertTrue("2026-11-25-gate2-opus-holdout-candidate-vs-main.md" in metrics, "metrics.md does not cite the Gate 2 report")
        for token in ("0.6467", "0.8446", "490/576"):
            self.assertTrue(token in metrics and token in gate1, f"{token} is not in both metrics.md and the Gate 1 report")
        for token in ("0.6168", "62/72"):
            self.assertTrue(token in metrics and token in gate2, f"{token} is not in both metrics.md and the Gate 2 report")

    def test_grok_holdout_auc_intervals_name_different_sources(self) -> None:
        holdout = json.loads((ROOT / "docs" / "assets" / "holdout15-aggregate.json").read_text(encoding="utf-8"))
        ablation = json.loads((ROOT / "docs" / "assets" / "ablation-aggregate.json").read_text(encoding="utf-8"))
        exact = holdout["APR_main_r11_forecast_k1"]["holdout_grok47"]
        recorded = ablation["holdout15_grok47"]["r11 forecast-k1"]
        self.assertEqual(exact["auc_ci"], [0.5185185185185185, 1.0])
        self.assertEqual(recorded["auc_ci"], [0.537, 1.0])
        self.assertNotEqual(exact["auc_ci"], recorded["auc_ci"])
        self.assertIn("ablation-aggregate.json", exact["auc_ci_source"])
        self.assertIn("holdout15-aggregate.json", recorded["auc_ci_source"])
        self.assertIn("apr_grok47", exact["auc_ci_source"])
