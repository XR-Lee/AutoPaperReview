"""Synthetic checks for the standardized experimental data report."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from autopaperreview.exp_report import (
    SECTION_TITLES,
    ExpReportError,
    render_report,
    scan_report_leaks,
    write_report,
)


def _inputs() -> dict[str, dict]:
    return {
        "prereg.json": {
            "experiment_id": "EXP-001",
            "git_commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "git_ref": "pre-release",
            "coefficient_set": "apr-fusion-v1",
            "model": "synthetic-model",
            "effort": "high",
            "channel": "local-fixture",
            "calls_per_paper": 1,
            "switches": {"cheap": True, "holistic_mode": "forecast"},
            "readout": "forecast-k1",
            "expected_delta": {"spearman": 0.06},
            "looks": [24, 48, 96, 192],
            "win_z": [6.23, 4.33, 2.96, 1.97],
            "kill_z": [2.07, 1.99, 1.77, 1.56],
            "alpha": 0.05,
        },
        "metrics.json": {
            "primary": {
                "spearman": {"point": 0.61, "low": 0.50, "high": 0.70},
                "auc": {"point": 0.80, "low": 0.72, "high": 0.88},
                "mae": {"point": 1.10, "low": 1.00, "high": 1.20},
            },
            "secondary": {
                "pearson": 0.60,
                "kendall": 0.45,
                "auc": 0.80,
                "adjacent_tier_auc": {"clear_reject vs borderline_reject": 0.70},
                "mae": 1.10,
                "bias": -0.20,
                "score_sd": 1.4,
                "human_sd": 1.6,
                "mse_decomposition": {"bias2": 0.04, "variance": 0.30, "noise": 0.80},
            },
            "reference": {
                "human_one_vs_rest": 0.55,
                "same_backbone": 0.58,
                "test_retest": 0.90,
                "msd_ref": 0.12,
            },
            "review_quality": {},
            "sequential": {
                "verdict": "CONTINUE",
                "n": 48,
                "look_index": 1,
                "se": 0.04,
                "z": 1.2,
                "win_z": 4.33,
                "kill_z": 1.99,
                "looks": [24, 48, 96, 192],
            },
        },
        "paired.json": {
            "delta": {
                "spearman": {"point": 0.02, "low": -0.01, "high": 0.05},
                "auc": {"point": 0.00, "low": -0.03, "high": 0.03},
                "mae": {"point": -0.01, "low": -0.04, "high": 0.02},
            },
            "jackknife_se": 0.04,
        },
        "cost.json": {
            "calls": 48,
            "cache_hits": 2,
            "input_tokens": 1000,
            "output_tokens": 200,
            "subscription_quota_note": "local fixture; no paid calls",
            "equivalent_api_cost_usd": 0.0,
            "latency_p50_ms": 12,
            "latency_p95_ms": 30,
            "retries": 0,
        },
        "integrity.json": {
            "dataset_digest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "planned": 48,
            "scored": 48,
            "errors": 0,
            "abstain": 0,
            "refusal": 0,
            "visible_body_match_rate": 1.0,
            "request_sha256_match_rate": 1.0,
            "empty_body_count": 0,
            "leak_count": 0,
            "error_rate": 0.0,
        },
    }


class ExpReportTests(unittest.TestCase):
    def test_nine_sections_separate_engineering_gate_from_scientific_verdict(self) -> None:
        payload = _inputs()
        markdown = render_report(
            payload["prereg.json"],
            payload["metrics.json"],
            payload["paired.json"],
            payload["cost.json"],
            payload["integrity.json"],
        )
        for title in SECTION_TITLES:
            self.assertIn(f"## {title}", markdown)
        self.assertIn("Engineering Gate: **PASS**", markdown)
        self.assertIn("Scientific SOTA Verdict: **INCONCLUSIVE**", markdown)
        self.assertIn("subscription quota note", markdown)
        self.assertIn("equivalent API cost estimate", markdown)
        self.assertIn("confidentiality scan: **PASS**", markdown)
        self.assertEqual(scan_report_leaks(markdown), [])
        self.assertNotIn("syn-", markdown)

    def test_red_lines_fail_the_engineering_gate(self) -> None:
        payload = _inputs()
        payload["integrity.json"]["error_rate"] = 0.05
        payload["integrity.json"]["empty_body_count"] = 1
        markdown = render_report(
            payload["prereg.json"],
            payload["metrics.json"],
            payload["paired.json"],
            payload["cost.json"],
            payload["integrity.json"],
        )
        self.assertIn("Engineering Gate: **FAIL**", markdown)
        self.assertIn("| error_rate |", markdown)
        self.assertIn("| FAIL |", markdown)

    def test_missing_preregistration_blocks_the_gate(self) -> None:
        payload = _inputs()
        markdown = render_report(
            {},
            payload["metrics.json"],
            payload["paired.json"],
            payload["cost.json"],
            payload["integrity.json"],
        )
        self.assertIn("Engineering Gate: **BLOCKED**", markdown)

    def test_win_and_loss_map_from_the_sequential_verdict(self) -> None:
        payload = _inputs()
        payload["metrics.json"]["sequential"]["verdict"] = "WIN"
        win = render_report(
            payload["prereg.json"],
            payload["metrics.json"],
            payload["paired.json"],
            payload["cost.json"],
            payload["integrity.json"],
        )
        self.assertIn("Scientific SOTA Verdict: **WIN**", win)
        payload["metrics.json"]["sequential"]["verdict"] = "HARM"
        loss = render_report(
            payload["prereg.json"],
            payload["metrics.json"],
            payload["paired.json"],
            payload["cost.json"],
            payload["integrity.json"],
        )
        self.assertIn("Scientific SOTA Verdict: **LOSS**", loss)

    def test_confidentiality_guard_catches_an_individual_score_row(self) -> None:
        self.assertEqual(scan_report_leaks("rank_score: 6.25\n"), ["per-paper-score"])
        self.assertEqual(scan_report_leaks("msd_ref: 0.1200\n"), [])

    def test_confidentiality_guard_fails_loudly_on_a_paper_id_field(self) -> None:
        payload = _inputs()
        payload["prereg.json"]["channel"] = "forum_id leaked"
        with self.assertRaises(ExpReportError) as caught:
            render_report(
                payload["prereg.json"],
                payload["metrics.json"],
                payload["paired.json"],
                payload["cost.json"],
                payload["integrity.json"],
            )
        self.assertIn("confidentiality scan failed", str(caught.exception))
        self.assertNotIn("leaked", str(caught.exception).split("failed:")[-1])

    def test_write_report_reads_the_five_json_inputs(self) -> None:
        payload = _inputs()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name, body in payload.items():
                (root / name).write_text(json.dumps(body), encoding="utf-8")
            output = root / "EXP-001.md"
            markdown = write_report(root, output)
            self.assertTrue(output.is_file())
            self.assertEqual(output.read_text(encoding="utf-8"), markdown)
            self.assertIn("# EXP-001", markdown)


if __name__ == "__main__":
    unittest.main()
