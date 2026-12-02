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
        self.assertEqual(summary["n"], 12)
        self.assertEqual((summary["ties"], summary["improved"], summary["worse"]), (8, 3, 1))
        self.assertEqual(summary["mcnemar_exact_two_sided"], 0.625)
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

    def test_eval_errors_stay_in_the_denominator(self):
        choice = {}
        RUN.record_failure(choice, choice=True)
        self.assertEqual(choice["correct"], False)
        self.assertTrue(choice["counts_in_denominator"])
        free = {}
        RUN.record_failure(free, choice=False)
        self.assertEqual(free["grade"], "unevaluated")
        self.assertTrue(free["counts_in_denominator"])


if __name__ == "__main__":
    unittest.main()
