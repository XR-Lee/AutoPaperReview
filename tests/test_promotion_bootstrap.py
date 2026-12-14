"""Synthetic checks for the promotion paired bootstrap. No manuscripts."""

from __future__ import annotations

import unittest

from autopaperreview.rank_metrics import (
    SAMPLING_FLOOR,
    assess_interval,
    bootstrap_interval,
    format_interval,
)
from benchmarks.promotion.paired_bootstrap import (
    intervals_allow_pass,
    paired_difference,
    stratified_indexes,
    worse_beyond_interval,
)


class PromotionBootstrapTest(unittest.TestCase):
    def test_draws_keep_each_stratum_size(self) -> None:
        strata = ["b", "a", "b", "a", "a"]
        draws = stratified_indexes(strata, resamples=20, seed=20261029)
        self.assertEqual(len(draws), 20)
        for indexes in draws:
            self.assertEqual(len(indexes), 5)
            names = [strata[index] for index in indexes]
            self.assertEqual(names.count("a"), 3)
            self.assertEqual(names.count("b"), 2)

    def test_identical_arms_have_a_zero_interval(self) -> None:
        rows = [
            {"stratum": "low", "pre": 1.0, "main": 1.0},
            {"stratum": "low", "pre": 2.0, "main": 2.0},
            {"stratum": "high", "pre": 3.0, "main": 3.0},
            {"stratum": "high", "pre": 4.0, "main": 4.0},
        ]

        def diff(sample):
            return sum(row["pre"] for row in sample) / len(sample) - sum(row["main"] for row in sample) / len(sample)

        interval = paired_difference(rows, diff, resamples=50, seed=20261029)
        self.assertEqual(interval["point"], 0.0)
        self.assertEqual(interval["low"], 0.0)
        self.assertEqual(interval["high"], 0.0)
        self.assertFalse(worse_beyond_interval(interval, higher_is_better=True))

    def test_a_constant_drop_is_worse_for_a_higher_is_better_metric(self) -> None:
        rows = [
            {"stratum": "only", "pre": 0.0, "main": 1.0},
            {"stratum": "only", "pre": 0.0, "main": 1.0},
        ]

        def diff(sample):
            return sum(row["pre"] - row["main"] for row in sample) / len(sample)

        interval = paired_difference(rows, diff, resamples=30, seed=1)
        self.assertEqual(interval["point"], -1.0)
        self.assertLess(interval["high"], 0.0)
        self.assertTrue(worse_beyond_interval(interval, higher_is_better=True))
        self.assertFalse(worse_beyond_interval(interval, higher_is_better=False))

    def test_undefined_interval_counts_as_worse(self) -> None:
        self.assertTrue(worse_beyond_interval({"low": None, "high": None}, higher_is_better=True))


class IntervalValidityTest(unittest.TestCase):
    """Non-finite and empty intervals cannot be read as an absence of degradation."""

    def _finite_rows(self):
        return [
            {"stratum": "low", "pre": 1.0, "main": 1.0},
            {"stratum": "low", "pre": 2.0, "main": 2.5},
            {"stratum": "high", "pre": 3.0, "main": 2.0},
            {"stratum": "high", "pre": 4.0, "main": 4.5},
        ]

    def test_finite_inputs_keep_the_same_interval(self) -> None:
        def diff(sample):
            return sum(row["pre"] - row["main"] for row in sample) / len(sample)

        interval = paired_difference(self._finite_rows(), diff, resamples=40, seed=20261029)
        self.assertAlmostEqual(interval["point"], 0.0, places=12)
        self.assertAlmostEqual(interval["low"], -0.378125, places=12)
        self.assertAlmostEqual(interval["high"], 0.5, places=12)
        self.assertEqual(interval["defined_resamples"], 40)
        self.assertEqual(interval["resamples"], 40)
        self.assertIn("(40/40)", format_interval(interval))
        self.assertTrue(interval["comparable"])
        self.assertIsNone(SAMPLING_FLOOR)
        self.assertFalse(interval["sampling_floor_applied"])

    def test_perfect_spearman_keeps_its_finite_interval_and_shows_the_fraction(self) -> None:
        interval = bootstrap_interval(
            [1, 3, 5, 8], [2, 4, 6, 9], [0, 0, 1, 1], "spearman", resamples=50, seed=1
        )
        self.assertAlmostEqual(interval["point"], 0.9999999999999998, places=12)
        self.assertAlmostEqual(interval["low"], 0.9999999999999998, places=12)
        self.assertAlmostEqual(interval["high"], 1.0000000000000002, places=12)
        self.assertEqual(interval["defined_resamples"], 47)
        rendered = format_interval(interval)
        self.assertIn("(47/50)", rendered)
        self.assertNotIn("degenerate", rendered)
        gate = intervals_allow_pass([(interval, True)])
        self.assertTrue(gate["pass"])
        self.assertIsNone(gate["sampling_floor"])
        self.assertFalse(gate["sampling_floor_applied"])

    def test_a_zero_width_finite_interval_stays_comparable_and_is_marked(self) -> None:
        rows = [
            {"stratum": "low", "pre": 1.0, "main": 1.0},
            {"stratum": "high", "pre": 2.0, "main": 2.0},
        ]

        def diff(sample):
            return sum(row["pre"] - row["main"] for row in sample) / len(sample)

        interval = paired_difference(rows, diff, resamples=20, seed=1)
        self.assertEqual((interval["point"], interval["low"], interval["high"]), (0.0, 0.0, 0.0))
        self.assertTrue(interval["degenerate"])
        self.assertIn("degenerate", format_interval(interval))
        self.assertFalse(worse_beyond_interval(interval, higher_is_better=True))

    def test_nonfinite_reversed_and_empty_intervals_are_rejected(self) -> None:
        cases = [
            ({"low": float("nan"), "high": float("nan")}, True),
            ({"low": float("nan"), "high": float("nan")}, False),
            ({"low": float("inf"), "high": float("inf")}, True),
            ({"low": float("-inf"), "high": float("-inf")}, False),
            ({"low": 2.0, "high": 1.0}, True),
            ({"low": 0.0, "high": 0.1, "defined_resamples": 0, "resamples": 10}, True),
            ({"low": -0.1, "high": 0.0, "defined_resamples": 0, "resamples": 10}, False),
            ({"low": True, "high": False}, True),
            (
                {
                    "point": float("nan"),
                    "low": -0.2,
                    "high": 0.2,
                    "defined_resamples": 10,
                    "resamples": 10,
                },
                True,
            ),
        ]
        for interval, higher in cases:
            self.assertTrue(worse_beyond_interval(interval, higher_is_better=higher))
            self.assertFalse(intervals_allow_pass([(interval, higher)])["pass"])
        # A finite negative interval is real evidence, not a reversed interval.
        finite_gain = {"low": -2.0, "high": -1.0, "defined_resamples": 10, "resamples": 10}
        self.assertFalse(worse_beyond_interval(finite_gain, higher_is_better=False))
        self.assertTrue(intervals_allow_pass([(finite_gain, False)])["pass"])

    def test_a_nonfinite_metric_defines_no_resamples(self) -> None:
        rows = [
            {"stratum": "only", "pre": 1.0, "main": 1.0},
            {"stratum": "only", "pre": 2.0, "main": 2.0},
        ]
        interval = paired_difference(rows, lambda _sample: float("nan"), resamples=5, seed=1)
        self.assertEqual(interval["defined_resamples"], 0)
        self.assertFalse(interval["comparable"])
        self.assertTrue(worse_beyond_interval(interval, higher_is_better=True))

    def test_a_missing_required_interval_cannot_pass(self) -> None:
        rows = [
            {"stratum": "only", "pre": 1.0, "main": 0.0},
            {"stratum": "only", "pre": 1.0, "main": 0.0},
        ]

        def diff(sample):
            return sum(row["pre"] - row["main"] for row in sample) / len(sample)

        good = paired_difference(rows, diff, resamples=10, seed=1)
        self.assertTrue(intervals_allow_pass([(good, True)])["pass"])
        blocked = intervals_allow_pass([(good, True), (None, True)])
        self.assertFalse(blocked["pass"])
        self.assertEqual(blocked["blocked"], 1)
        empty = intervals_allow_pass([])
        self.assertFalse(empty["pass"])
        self.assertEqual(empty["reason"], "no_required_intervals")
        drop = paired_difference(
            [{"stratum": "only", "pre": 0.0, "main": 1.0}, {"stratum": "only", "pre": 0.0, "main": 1.0}],
            diff,
            resamples=10,
            seed=1,
        )
        self.assertFalse(intervals_allow_pass([(drop, True)])["pass"])
        self.assertEqual(intervals_allow_pass([(drop, True)])["worse"], 1)

    def test_a_finite_interval_without_resample_counts_cannot_pass(self) -> None:
        bare = {"point": 0.0, "low": -0.1, "high": 0.1}
        self.assertFalse(assess_interval(bare)["comparable"])
        self.assertFalse(intervals_allow_pass([(bare, True)])["pass"])
        only_defined = {**bare, "defined_resamples": 10}
        self.assertFalse(assess_interval(only_defined)["comparable"])
        counted = {**bare, "defined_resamples": 10, "resamples": 10}
        self.assertTrue(assess_interval(counted)["comparable"])
        self.assertFalse(assess_interval(counted)["degenerate"])
        self.assertTrue(intervals_allow_pass([(counted, False)])["pass"])
        self.assertIn("10/10", format_interval(counted))


if __name__ == "__main__":
    unittest.main()
