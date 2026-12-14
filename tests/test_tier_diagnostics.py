"""Synthetic tier diagnostics. The public manifest check reports counts only."""

from __future__ import annotations

import unittest


TIERS = ("clear_reject", "borderline_reject", "borderline_accept", "clear_accept")


def _pearson(left: list[float], right: list[float]) -> float:
    count = len(left)
    mean_left = sum(left) / count
    mean_right = sum(right) / count
    numerator = sum((x - mean_left) * (y - mean_right) for x, y in zip(left, right))
    left_scale = sum((x - mean_left) ** 2 for x in left) ** 0.5
    right_scale = sum((y - mean_right) ** 2 for y in right) ** 0.5
    return numerator / (left_scale * right_scale)


class TierDiagnosticTests(unittest.TestCase):
    def test_global_rank_covariance_splits_without_averaging_within_tier_spearman(self) -> None:
        try:
            from autopaperreview.public_calibration import spearman
            from autopaperreview.rank_metrics import _midranks, rank_covariance_decomposition, tier_rank_report
        except ImportError:
            self.fail("tier covariance diagnostics are missing")
        scores = [1.0, 1.0, 2.0, 3.0, 3.0, 4.0, 5.0, 5.0]
        outcomes = [2.0, 3.0, 2.5, 5.0, 4.0, 6.0, 7.0, 6.5]
        tiers = [name for name in TIERS for _repeat in range(2)]
        labels = [0, 0, 0, 1, 0, 1, 1, 1]
        parts = rank_covariance_decomposition(scores, outcomes, tiers)
        self.assertLess(parts["absolute_gap"], 1e-10)
        self.assertAlmostEqual(
            parts["total_covariance"],
            parts["between_covariance"] + parts["within_covariance"],
        )
        self.assertAlmostEqual(spearman(scores, outcomes), _pearson(_midranks(scores), _midranks(outcomes)))
        report = tier_rank_report(scores, outcomes, tiers, labels)
        within_spearman = [
            report["per_tier"][name]["spearman"]
            for name in TIERS
            if report["per_tier"][name]["spearman"] is not None
        ]
        averaged = sum(within_spearman) / len(within_spearman)
        self.assertNotAlmostEqual(parts["within_covariance"], averaged)
        self.assertEqual(set(report["leave_one_tier_out"]), set(TIERS))
        self.assertEqual(report["leave_one_tier_out"]["clear_reject"]["n"], 6)
        self.assertEqual(report["denominators"]["n"], 8)
        self.assertIn("clear_reject vs borderline_reject", report["adjacent_tier_auc"])
        self.assertEqual(
            report["denominators"]["pos_neg_pairs"],
            report["denominators"]["same_tier_pairs"] + report["denominators"]["cross_tier_pairs"],
        )

    def test_public_manifest_structure_reproduces_the_pair_counts(self) -> None:
        try:
            from autopaperreview.fixed_eval import dev_papers
            from autopaperreview.rank_metrics import tier_decision_structure
        except ImportError:
            self.fail("tier structure diagnostics are missing")
        tiers: list[str] = []
        labels: list[int] = []
        for paper in dev_papers():
            decision = str(paper.get("decision"))
            if decision not in {"accept", "reject"}:
                self.fail("dev manifest decision is not accept or reject")
            tiers.append(str(paper["tier"]))
            labels.append(1 if decision == "accept" else 0)
        structure = tier_decision_structure(tiers, labels)
        self.assertEqual(structure["n"], 192)
        self.assertEqual(structure["pos_neg_pairs"], 8432)
        self.assertEqual(structure["same_tier_pairs"], 654)
        self.assertEqual(round(float(structure["tier_diagnostic_auc"]), 5), 0.95541)
        self.assertEqual(structure["n_accept"] + structure["n_reject"], 192)

    def test_rank_eval_attaches_diagnostics_only_for_the_four_tiers(self) -> None:
        try:
            from scripts.rank_eval import tier_diagnostics_for_records
        except ImportError:
            self.fail("rank_eval tier diagnostics are missing")
        records = []
        for index, tier in enumerate(TIERS):
            records.append(
                {
                    "stratum": tier,
                    "accept": index >= 2,
                    "human_mean": 3.0 + index,
                    "rank_score": 1.0 + index,
                }
            )
        records.append(
            {
                "stratum": "clear_accept",
                "accept": True,
                "human_mean": 8.0,
                "rank_score": float("nan"),
            }
        )

        def score_of(record, name):
            if name != "shipped":
                return None
            return record.get("rank_score")

        block = tier_diagnostics_for_records(records, ("shipped",), score_of)
        self.assertIsNotNone(block)
        self.assertEqual(block["structure"]["n"], 5)
        shipped = block["by_score"]["shipped"]
        self.assertEqual(shipped["n_missing_score"], 1)
        self.assertEqual(shipped["n"], 4)
        self.assertLess(shipped["covariance"]["absolute_gap"], 1e-10)
        self.assertIsNone(
            tier_diagnostics_for_records(
                [{"stratum": "other", "accept": False, "human_mean": 1.0, "rank_score": 1.0}],
                ("shipped",),
                score_of,
            )
        )

    def test_reanalysis_keeps_unscored_rows_in_the_structure_only(self) -> None:
        try:
            from benchmarks.promotion.reanalysis_v2 import tier_diagnostics
        except ImportError:
            self.fail("reanalysis tier diagnostics are missing")
        rows = [
            {"tier": "clear_reject", "decision": "reject", "human_mean": 2.0},
            {"tier": "clear_accept", "decision": "accept", "human_mean": 8.0, "rank_score": 7.0},
        ]
        report = tier_diagnostics(rows)
        self.assertEqual(report["n_eligible"], 2)
        self.assertEqual(report["n_scored"], 1)
        self.assertEqual(report["structure"]["n"], 2)
        self.assertEqual(report["rank"]["n"], 1)
