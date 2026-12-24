"""Synthetic checks for the small-sample sequential evaluation protocol."""

from __future__ import annotations

import importlib.util
import io
import json
import math
import random
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from autopaperreview.input_view import same_input_comparison, text_record
from autopaperreview.rank_metrics import TIER_ORDER
from autopaperreview.sequential_eval import (
    KILL_Z_4,
    KILL_Z_5,
    LOOKS_4,
    LOOKS_5,
    TARGET_GAIN,
    WIN_Z_4,
    WIN_Z_5,
    SequentialEvalError,
    directional_gain,
    drift_watch,
    forecast_prefix_mean,
    jackknife_se,
    nested_stratified_sample,
    screen_candidate,
    sequential_verdict,
    t_crit_mean_shift,
    variance_ratio_crit,
)

ROOT = Path(__file__).resolve().parents[1]


def _rank_eval():
    path = ROOT / "scripts" / "rank_eval.py"
    spec = importlib.util.spec_from_file_location("rank_eval_sequential", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("rank_eval.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _human_for_tier(tier: str) -> float:
    return {
        "clear_reject": 2.5,
        "borderline_reject": 4.6,
        "borderline_accept": 6.2,
        "clear_accept": 8.1,
    }[tier]


def _pool(per_tier: int = 48, *, seed: int = 7, noise: float = 0.05) -> list[dict]:
    rng = random.Random(seed)
    rows: list[dict] = []
    for tier in TIER_ORDER:
        base = _human_for_tier(tier)
        for index in range(per_tier):
            human = base + rng.uniform(-0.15, 0.15)
            ref = human + rng.uniform(-0.2, 0.2)
            rows.append(
                {
                    "id": f"syn-{tier}-{index:02d}",
                    "tier": tier,
                    "human_mean": human,
                    "accept": human >= 5.5,
                    "s_ref": ref,
                    "s_new": ref + rng.uniform(-noise, noise),
                    "forecast_samples": [ref, ref + 0.1, ref - 0.05],
                    "rank_score": ref,
                    "candidates": {"forecast-k1": ref},
                }
            )
    return rows


class CriticalValueTests(unittest.TestCase):
    def test_documented_checkpoints_match_the_general_cuts(self) -> None:
        self.assertAlmostEqual(t_crit_mean_shift(24), 2.81, places=2)
        self.assertAlmostEqual(variance_ratio_crit(24), 1.79, places=2)
        self.assertAlmostEqual(variance_ratio_crit(48), 1.53, delta=0.01)
        self.assertGreater(t_crit_mean_shift(24), t_crit_mean_shift(48))
        self.assertGreater(variance_ratio_crit(24), variance_ratio_crit(48))


class JackknifeTests(unittest.TestCase):
    def test_stratified_jackknife_matches_the_mean_formula(self) -> None:
        rows = []
        values = {
            "clear_reject": [1.0, 2.0, 3.0, 4.0],
            "borderline_reject": [2.0, 2.5, 3.5, 5.0],
            "borderline_accept": [4.0, 4.5, 5.5, 6.0],
            "clear_accept": [6.0, 7.0, 8.0, 9.0],
        }
        for tier, scores in values.items():
            for index, score in enumerate(scores):
                rows.append({"id": f"syn-{tier}-{index}", "tier": tier, "s_new": score})

        def mean_score(sample):
            return sum(float(row["s_new"]) for row in sample) / len(sample)

        se = jackknife_se(rows, mean_score)
        # Recreate the declared stratified formula and the ordinary mean SE.
        full = mean_score(rows)
        leave = []
        for index in range(len(rows)):
            kept = rows[:index] + rows[index + 1 :]
            leave.append(mean_score(kept))
        variance = 0.0
        for tier in TIER_ORDER:
            indexes = [i for i, row in enumerate(rows) if row["tier"] == tier]
            n_h = len(indexes)
            mean_h = sum(leave[i] for i in indexes) / n_h
            variance += ((n_h - 1) / n_h) * sum((leave[i] - mean_h) ** 2 for i in indexes)
        self.assertAlmostEqual(se, math.sqrt(variance), places=12)
        self.assertGreater(se, 0.0)
        self.assertTrue(math.isfinite(full))

    def test_raw_small_n_is_rejected_below_three_rows(self) -> None:
        rows = [
            {"id": "syn-a", "tier": "clear_reject", "s_new": 1.0},
            {"id": "syn-b", "tier": "clear_accept", "s_new": 2.0},
        ]
        with self.assertRaises(SequentialEvalError):
            jackknife_se(rows, lambda sample: 1.0)


class DriftWatchTests(unittest.TestCase):
    def test_quiet_paired_scores_are_ok(self) -> None:
        report = drift_watch(_pool(noise=0.01), msd_ref=0.05, n=24, rotation=0)
        self.assertEqual(report["status"], "OK")
        self.assertFalse(report["alarm"])
        self.assertEqual(report["n"], 24)
        self.assertAlmostEqual(report["t_crit"], 2.81, places=2)
        self.assertAlmostEqual(report["variance_ratio_crit"], 1.79, places=2)

    def test_parse_failure_alarms_and_escalates(self) -> None:
        rows = _pool()
        sample = nested_stratified_sample(rows, 24, rotation=0)
        failed_id = sample[0]["id"]
        for row in rows:
            if row["id"] == failed_id:
                row["parse_failure"] = True
        report = drift_watch(rows, msd_ref=0.05, n=24)
        self.assertEqual(report["status"], "ALARM_ESCALATE_48")
        self.assertIn("pipeline_or_parse_failure", report["reasons"])

    def test_mean_shift_alarms(self) -> None:
        rows = _pool(noise=0.0)
        for row in rows:
            row["s_new"] = float(row["s_ref"]) + 1.5
        report = drift_watch(rows, msd_ref=0.05, n=24)
        self.assertTrue(report["alarm"])
        self.assertIn("mean_shift", report["reasons"])
        self.assertEqual(report["status"], "ALARM_ESCALATE_48")

    def test_variance_inflation_alarms(self) -> None:
        rows = _pool(noise=0.0)
        rng = random.Random(11)
        for row in rows:
            row["s_new"] = float(row["s_ref"]) + rng.choice((-2.0, 2.0))
        report = drift_watch(rows, msd_ref=0.05, n=24)
        self.assertTrue(report["alarm"])
        self.assertIn("variance_inflation", report["reasons"])

    def test_escalation_status_follows_the_look(self) -> None:
        rows = _pool(noise=0.0)
        for row in rows:
            row["s_new"] = float(row["s_ref"]) + 1.5
        self.assertEqual(drift_watch(rows, msd_ref=0.05, n=48)["status"], "ALARM_ESCALATE_96")
        self.assertEqual(drift_watch(rows, msd_ref=0.05, n=96)["status"], "REBUILD_BASELINE")

    def test_rotation_changes_the_base_group_and_stays_nested(self) -> None:
        rows = _pool()
        first = [row["id"] for row in nested_stratified_sample(rows, 24, rotation=0)]
        rotated = [row["id"] for row in nested_stratified_sample(rows, 24, rotation=1)]
        wider = [row["id"] for row in nested_stratified_sample(rows, 48, rotation=0)]
        self.assertEqual(len(first), 24)
        self.assertNotEqual(first, rotated)
        self.assertTrue(set(first).issubset(set(wider)))
        again = [row["id"] for row in nested_stratified_sample(rows, 24, rotation=0)]
        self.assertEqual(first, again)


class SequentialVerdictTests(unittest.TestCase):
    def test_four_look_boundaries_and_default_targets(self) -> None:
        self.assertEqual(LOOKS_4, (24, 48, 96, 192))
        self.assertEqual(WIN_Z_4, (6.23, 4.33, 2.96, 1.97))
        self.assertEqual(KILL_Z_4, (2.07, 1.99, 1.77, 1.56))
        self.assertEqual(TARGET_GAIN, {"spearman": 0.06, "auc": 0.05, "mae": 0.06})

    def test_five_look_boundaries(self) -> None:
        self.assertEqual(LOOKS_5, (24, 48, 96, 192, 400))
        self.assertEqual(WIN_Z_5[0], math.inf)
        self.assertEqual(WIN_Z_5[1:], (6.36, 4.43, 3.03, 1.97))
        self.assertEqual(KILL_Z_5, (2.33, 2.26, 2.03, 1.79, 1.55))

    def test_win_kill_harm_continue_and_inconclusive(self) -> None:
        win = sequential_verdict(n=24, gain=0.70, se=0.10, metric="spearman")
        self.assertEqual(win["verdict"], "WIN")
        kill = sequential_verdict(n=24, gain=-0.30, se=0.10, metric="spearman")
        self.assertEqual(kill["verdict"], "KILL")
        harm = sequential_verdict(
            n=24,
            gain=0.01,
            se=0.10,
            metric="spearman",
            guardrail_z={"mae": -6.23},
        )
        self.assertEqual(harm["verdict"], "HARM")
        cont = sequential_verdict(n=24, gain=0.02, se=0.10, metric="spearman")
        self.assertEqual(cont["verdict"], "CONTINUE")
        final = sequential_verdict(n=192, gain=0.02, se=0.10, metric="spearman")
        self.assertEqual(final["verdict"], "INCONCLUSIVE")

    def test_five_look_cannot_win_at_the_first_look(self) -> None:
        report = sequential_verdict(n=24, gain=5.0, se=0.01, metric="spearman", five_look=True)
        self.assertNotEqual(report["verdict"], "WIN")
        later = sequential_verdict(n=48, gain=0.70, se=0.10, metric="spearman", five_look=True)
        self.assertEqual(later["verdict"], "WIN")
        kill = sequential_verdict(n=24, gain=-0.30, se=0.10, metric="spearman", five_look=True)
        self.assertEqual(kill["verdict"], "KILL")
        last = sequential_verdict(n=400, gain=0.01, se=0.05, metric="spearman", five_look=True)
        self.assertEqual(last["verdict"], "INCONCLUSIVE")

    def test_mae_gain_is_baseline_minus_candidate(self) -> None:
        rows = _pool(per_tier=6, noise=0.0)
        for row in rows:
            row["s_new"] = float(row["human_mean"])
            row["s_ref"] = float(row["human_mean"]) + 0.8
        gain = directional_gain(rows, "mae")
        self.assertIsNotNone(gain)
        self.assertGreater(gain, 0.0)


class NestedOrderingTests(unittest.TestCase):
    def test_candidate_seeds_change_the_first_look_and_stay_nested(self) -> None:
        rows = _pool()
        left = screen_candidate(rows, candidate_id="cand-alpha", n=24)
        right = screen_candidate(rows, candidate_id="cand-beta", n=24)
        left48 = screen_candidate(rows, candidate_id="cand-alpha", n=48)
        self.assertEqual(len(left["sample_ids"]), 24)
        self.assertNotEqual(left["sample_ids"], right["sample_ids"])
        self.assertTrue(set(left["sample_ids"]).issubset(set(left48["sample_ids"])))
        again = screen_candidate(rows, candidate_id="cand-alpha", n=24)
        self.assertEqual(left["sample_ids"], again["sample_ids"])
        self.assertIn(left["verdict"], {"WIN", "KILL", "HARM", "CONTINUE", "INCONCLUSIVE"})


class ForecastReadoutTests(unittest.TestCase):
    def test_prefix_means_are_explicit_and_k1_stays_the_first_sample(self) -> None:
        record = {"forecast_samples": [4.0, 6.0, 8.0], "rank_score": 4.0, "candidates": {}}
        self.assertEqual(forecast_prefix_mean(record, 1), 4.0)
        self.assertEqual(forecast_prefix_mean(record, 2), 5.0)
        self.assertEqual(forecast_prefix_mean(record, 3), 6.0)
        self.assertEqual(record["rank_score"], 4.0)

    def test_rank_eval_research_readout_does_not_change_the_locked_default(self) -> None:
        rank = _rank_eval()
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary) / "cache"
            for forum_id, samples, ratings in (
                ("syn-k-aa", [3.0, 5.0, 7.0], [1, 3]),
                ("syn-k-bb", [8.0, 6.0, 4.0], [8, 10]),
            ):
                project = cache / "papers" / forum_id / "project"
                held = cache / "papers" / forum_id / "heldout"
                project.mkdir(parents=True)
                held.mkdir()
                (project / "our_score.json").write_text(
                    json.dumps(
                        {
                            "forum_id": forum_id,
                            "rank_score": samples[0],
                            "our_bin": 5,
                            "candidates": {"forecast-k1": samples[0]},
                            "forecast_samples": samples,
                        }
                    ),
                    encoding="utf-8",
                )
                (held / "human.json").write_text(
                    json.dumps(
                        {
                            "decision": "accept" if ratings[0] >= 6 else "reject",
                            "ratings": ratings,
                        }
                    ),
                    encoding="utf-8",
                )
            locked_out = Path(temporary) / "locked.json"
            with redirect_stdout(io.StringIO()):
                code = rank.main(
                    [
                        "--cache",
                        str(cache),
                        "--output",
                        str(locked_out),
                        "--fixed-set",
                        "none",
                        "--resamples",
                        "5",
                    ]
                )
            locked = json.loads(locked_out.read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(locked["confirmation"], "not_confirmed")
            self.assertEqual(locked["rows"][0]["rank_score"], 3.0)
            research_out = Path(temporary) / "k2.json"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = rank.main(
                    [
                        "--cache",
                        str(cache),
                        "--output",
                        str(research_out),
                        "--fixed-set",
                        "none",
                        "--resamples",
                        "5",
                        "--readout",
                        "forecast-k2",
                    ]
                )
            research = json.loads(research_out.read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(research["confirmation"], "research")
            scores = sorted(row["rank_score"] for row in research["rows"])
            self.assertEqual(scores, [4.0, 7.0])
            self.assertIn("readout=forecast-k2", stdout.getvalue())
            self.assertNotIn("syn-k-aa", stdout.getvalue())


class RequestShaTests(unittest.TestCase):
    def test_missing_request_sha_does_not_break_a_visible_body_match(self) -> None:
        body = text_record("Synthetic visible body.")
        left = {"visible_body": body, "task_text": text_record("task"), "system_prompt": text_record("system")}
        report = same_input_comparison([(left, dict(left))])
        self.assertTrue(report["same_input_pass"])
        self.assertEqual(report["request_compared"], 0)
        self.assertTrue(report["request_sha256_pass"])
        self.assertEqual(report["packet_shell_mismatches"], 0)

    def test_packet_shell_mismatch_is_flagged_when_both_digests_exist(self) -> None:
        body = text_record("Synthetic visible body.")
        left = {
            "visible_body": body,
            "task_text": text_record("task"),
            "system_prompt": text_record("system"),
            "request_sha256": "a" * 64,
        }
        right = dict(left)
        right["request_sha256"] = "b" * 64
        report = same_input_comparison([(left, right)])
        self.assertTrue(report["same_input_pass"])
        self.assertEqual(report["request_mismatched"], 1)
        self.assertEqual(report["packet_shell_mismatches"], 1)
        self.assertFalse(report["request_sha256_pass"])
        matched = same_input_comparison([(left, dict(left))])
        self.assertTrue(matched["request_sha256_pass"])
        self.assertEqual(matched["request_match_rate"], 1.0)


class SequentialCliTests(unittest.TestCase):
    def test_rank_eval_sequential_mode_prints_status_only(self) -> None:
        rank = _rank_eval()
        rows = _pool(noise=0.01)
        with tempfile.TemporaryDirectory() as temporary:
            pairs = Path(temporary) / "pairs.json"
            output = Path(temporary) / "drift.json"
            pairs.write_text(json.dumps({"msd_ref": 0.05, "papers": rows}), encoding="utf-8")
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = rank.main(
                    [
                        "--protocol",
                        "sequential",
                        "--task",
                        "drift",
                        "--pairs",
                        str(pairs),
                        "--output",
                        str(output),
                        "--n",
                        "24",
                    ]
                )
            saved = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(saved["status"], "OK")
            self.assertIn("status=OK", stdout.getvalue())
            self.assertNotIn("syn-clear_reject-00", stdout.getvalue())
            self.assertNotIn("sample_ids", saved)


class TypeIMonteCarloTests(unittest.TestCase):
    def test_four_look_type_i_error_stays_controlled_under_the_null(self) -> None:
        wins = 0
        trials = 40
        for trial in range(trials):
            rng = random.Random(1000 + trial)
            rows = []
            for tier in TIER_ORDER:
                base = _human_for_tier(tier)
                for index in range(48):
                    human = base + rng.uniform(-0.2, 0.2)
                    shared = human + rng.gauss(0.0, 0.7)
                    rows.append(
                        {
                            "id": f"syn-{tier}-{index:02d}",
                            "tier": tier,
                            "human_mean": human,
                            "accept": human >= 5.5,
                            "s_ref": shared + rng.gauss(0.0, 0.25),
                            "s_new": shared + rng.gauss(0.0, 0.25),
                        }
                    )
            verdict = "CONTINUE"
            for look in LOOKS_4:
                report = screen_candidate(
                    rows,
                    candidate_id=f"null-{trial}",
                    n=look,
                    metric="spearman",
                    guardrails=(),
                )
                verdict = report["verdict"]
                if verdict != "CONTINUE":
                    break
            if verdict == "WIN":
                wins += 1
        rate = wins / trials
        self.assertLessEqual(rate, 0.05, f"4-look Type-I WIN rate {rate} exceeds 0.05")


if __name__ == "__main__":
    unittest.main()
