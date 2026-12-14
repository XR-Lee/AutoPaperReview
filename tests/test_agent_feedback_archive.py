"""Replay of the archived feedback pilot and the deterministic benchmark exit."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = _load("score_archive", ROOT / "benchmarks/agent_feedback/score_archive.py")
SCREEN = _load("agent_feedback_deterministic", ROOT / "benchmarks/agent_feedback/deterministic.py")
RUN = _load("agent_feedback_run", ROOT / "benchmarks/agent_feedback/run.py")


class ArchivedPilotTests(unittest.TestCase):
    def test_paired_choice_is_not_significant(self):
        results = ARCHIVE.json.loads(
            (ROOT / "benchmarks/agent_feedback/results.json").read_text(encoding="utf-8")
        )
        summary = ARCHIVE.paired_choice(results)
        self.assertEqual(summary["n"], 11)
        self.assertEqual((summary["ties"], summary["improved"], summary["worse"]), (8, 3, 0))
        self.assertEqual(summary["error_count"], 1)
        self.assertAlmostEqual(summary["error_rate"], 1 / 12)
        self.assertEqual(summary["mcnemar_exact_two_sided"], 0.25)
        low, high = summary["paired_wald_95"]
        self.assertLess(low, 0)
        self.assertGreater(high, 0)
        self.assertFalse(summary["significant"])
        self.assertFalse(summary["second_grader"])

    def test_deterministic_benchmark_exits_nonzero_on_mismatch(self):
        match = {"expected": ["I001"], "actual": ["I001"], "literal_quotes": 1}
        mismatch = {"expected": [], "actual": ["I001"], "literal_quotes": 1}
        self.assertFalse(SCREEN.comparison_failed([match]))
        self.assertTrue(SCREEN.comparison_failed([mismatch]))
        self.assertTrue(SCREEN.comparison_failed([{"expected": [], "actual": [], "literal_quotes": 1}]))

    def test_eval_errors_leave_the_denominator(self):
        choice = {"correct": False}
        RUN.record_failure(choice, choice=True)
        self.assertNotIn("correct", choice)
        self.assertFalse(choice["counts_in_denominator"])
        self.assertTrue(choice["eval_error"])
        free = {"grade": "unevaluated"}
        RUN.record_failure(free, choice=False)
        self.assertNotIn("grade", free)
        self.assertFalse(free["counts_in_denominator"])
        wrong = ARCHIVE.paired_choice(
            {
                "choice": {
                    "baseline": {
                        "trials": [
                            {"case": "toy", "version": "original", "revision": "kept", "correct": False}
                        ]
                    },
                    "disjoint_evidence_and_dispatch": {
                        "trials": [
                            {"case": "toy", "version": "original", "revision": "edited", "correct": True}
                        ]
                    },
                }
            }
        )
        self.assertEqual(wrong["n"], 1)
        self.assertEqual(wrong["error_count"], 0)
        self.assertEqual(wrong["improved"], 1)
        failed = ARCHIVE.paired_choice(
            {
                "choice": {
                    "baseline": {
                        "trials": [
                            {"case": "toy", "version": "original", "revision": "kept", "correct": True}
                        ]
                    },
                    "disjoint_evidence_and_dispatch": {
                        "trials": [
                            {"case": "toy", "version": "original", "revision": None, "correct": None}
                        ]
                    },
                }
            }
        )
        self.assertEqual(failed["n"], 0)
        self.assertEqual(failed["error_count"], 1)
        self.assertEqual(failed["error_rate"], 1.0)


class ArchiveValidityTests(unittest.TestCase):
    def _pair(self, baseline: dict, final: dict) -> dict:
        return {
            "choice": {
                "baseline": {"trials": [{"case": "toy", "version": "original", **baseline}]},
                "disjoint_evidence_and_dispatch": {
                    "trials": [{"case": "toy", "version": "original", **final}]
                },
            }
        }

    def test_archive_replay_keeps_both_denominators(self) -> None:
        results = ARCHIVE.json.loads(
            (ROOT / "benchmarks/agent_feedback/results.json").read_text(encoding="utf-8")
        )
        summary = ARCHIVE.paired_choice(results)
        self.assertEqual(summary["scheduled"], 12)
        self.assertEqual(summary["scheduled_successes"], 11)
        self.assertAlmostEqual(summary["scheduled_success_rate"], 11 / 12)
        self.assertEqual(summary["unjudged"], 0)
        self.assertEqual(summary["conditional_accuracy"], 1.0)
        self.assertEqual(summary["planned"], 12)
        self.assertEqual(sum(summary["outcomes"].values()), 12)
        self.assertTrue(summary["outcomes_balanced"])
        self.assertEqual(summary["outcomes"]["scored"], 11)
        self.assertEqual(summary["outcomes"]["eval_error"], 1)
        again = ARCHIVE.paired_choice(results)
        self.assertEqual(again["outcomes"], summary["outcomes"])

    def test_mcnemar_probability_stays_inside_the_unit_interval(self) -> None:
        self.assertEqual(ARCHIVE._mcnemar_exact(1, 1), 1.0)
        self.assertEqual(ARCHIVE._mcnemar_exact(3, 0), 0.25)
        for improved in range(13):
            for worse in range(13):
                probability = ARCHIVE._mcnemar_exact(improved, worse)
                self.assertGreaterEqual(probability, 0.0)
                self.assertLessEqual(probability, 1.0)
                if improved == worse:
                    self.assertEqual(probability, 1.0)
        with self.assertRaises(ValueError):
            ARCHIVE._mcnemar_exact(-1, 0)
        with self.assertRaises(TypeError):
            ARCHIVE._mcnemar_exact(True, False)

    def test_missing_result_or_judgment_is_not_a_conditional_error(self) -> None:
        missing_bit = ARCHIVE.paired_choice(
            self._pair({"revision": "kept", "correct": False}, {"revision": "edited"})
        )
        missing_result = ARCHIVE.paired_choice(
            self._pair({"revision": "kept", "correct": True}, {"correct": True})
        )
        none_with_revision = ARCHIVE.paired_choice(
            self._pair({"revision": "kept", "correct": True}, {"revision": "edited", "correct": None})
        )
        for summary in (missing_bit, missing_result, none_with_revision):
            self.assertEqual(summary["n"], 0)
            self.assertEqual(summary["unjudged"], 1)
            self.assertEqual(summary["error_count"], 0)
            self.assertIsNone(summary["conditional_accuracy"])
            self.assertIsNone(summary["paired_difference_mean"])
            self.assertFalse(summary["significant"])
        stale = ARCHIVE.paired_choice(
            self._pair(
                {"revision": "kept", "correct": True},
                {"revision": "edited", "correct": True, "error": "stale"},
            )
        )
        self.assertEqual(stale["n"], 0)
        self.assertEqual(stale["error_count"], 1)
        self.assertEqual(stale["scheduled_successes"], 0)
        choice = {"correct": False}
        RUN.record_failure(choice, choice=True)
        self.assertEqual(choice["terminal"], "eval_error")

    def test_readme_reports_both_denominators(self) -> None:
        text = (ROOT / "benchmarks/agent_feedback/README.md").read_text(encoding="utf-8")
        self.assertIn("error_rate=1/12", text)
        self.assertIn("11/12", text)
        self.assertNotIn("应计入失败分母", text)


if __name__ == "__main__":
    unittest.main()
