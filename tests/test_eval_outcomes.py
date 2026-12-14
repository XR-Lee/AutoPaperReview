"""Synthetic checks that error-state scores stay out of accuracy summaries."""

from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from autopaperreview.cvpr_probe import decop_accuracy, load_probe_summary
from autopaperreview.cvpr_tier import write_report
from autopaperreview.eval_outcomes import (
    record_blocks_accuracy,
    parsed_row_terminal,
    summarize_labels,
)
from autopaperreview.public_calibration import PublicCalibrationError, write_report as write_calibration


def _rank_eval():
    path = Path(__file__).resolve().parents[1] / "scripts" / "rank_eval.py"
    spec = importlib.util.spec_from_file_location("rank_eval_outcomes", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _calibration_paper(cache: Path, forum_id: str, *, state: str, our_bin: int, score_error: str | None = None) -> None:
    paper = cache / "papers" / forum_id
    project = paper / "project"
    project.mkdir(parents=True)
    (paper / "status.json").write_text(
        json.dumps({"forum_id": forum_id, "state": state}), encoding="utf-8"
    )
    score = {
        "project_id": "pub-" + forum_id,
        "forum_id": forum_id,
        "title": "Synthetic note",
        "our_bin": our_bin,
        "cap_ids": [],
        "pdf_source": "fixture",
    }
    if score_error:
        score["error"] = score_error
    (project / "our_score.json").write_text(json.dumps(score), encoding="utf-8")
    held = paper / "heldout"
    held.mkdir()
    (held / "human.json").write_text(
        json.dumps({"decision": "accept", "ratings": [6, 8]}), encoding="utf-8"
    )


def _rank_paper(
    cache: Path,
    forum_id: str,
    score: float,
    decision: str,
    ratings: list[int],
    *,
    state: str = "scored",
) -> None:
    paper = cache / "papers" / forum_id
    project = paper / "project"
    held = paper / "heldout"
    project.mkdir(parents=True)
    held.mkdir()
    (project / "our_score.json").write_text(
        json.dumps(
            {
                "forum_id": forum_id,
                "rank_score": score,
                "our_bin": int(score),
                "title": "Synthetic fixture",
            }
        ),
        encoding="utf-8",
    )
    (paper / "status.json").write_text(
        json.dumps({"state": state, "forum_id": forum_id}), encoding="utf-8"
    )
    (held / "human.json").write_text(
        json.dumps({"decision": decision, "ratings": ratings}), encoding="utf-8"
    )


def _cvpr_cache(root: Path, rows: list[dict]) -> Path:
    cache = root / "cache"
    parsed = cache / "runs" / "local-model" / "parsed"
    parsed.mkdir(parents=True)
    (cache / "heldout").mkdir()
    papers = {}
    for row in rows:
        tier = str(row.get("predicted_tier") or "poster")
        papers[str(row["paper_id"])] = tier if tier in {"reject", "poster", "highlight", "oral"} else "poster"
    (cache / "heldout" / "tiers.json").write_text(json.dumps({"papers": papers}), encoding="utf-8")
    (cache / "runs" / "local-model" / "manifest.json").write_text(
        json.dumps({"model_id": "local-model", "backend": "command", "holistic_mode": "mean"}),
        encoding="utf-8",
    )
    for index, row in enumerate(rows):
        (parsed / f"{index}.json").write_text(json.dumps(row), encoding="utf-8")
    return cache


class OutcomeCensusTests(unittest.TestCase):
    def test_labels_balance_and_an_empty_accuracy_stays_empty(self) -> None:
        summary = summarize_labels(["scored", "eval_error", "abstained", "unscorable", "incomplete", "skipped"])
        self.assertEqual(summary["planned"], 6)
        self.assertEqual(sum(summary["counts"].values()), 6)
        self.assertTrue(summary["balanced"])
        empty = summarize_labels(["eval_error", "eval_error"], accuracy=0.0)
        self.assertIsNone(empty["accuracy"])
        self.assertEqual(empty["error_rate"], 1.0)
        again = summarize_labels(["eval_error", "eval_error"], accuracy=0.0)
        self.assertEqual(again, empty)
        self.assertTrue(record_blocks_accuracy({"state": "error"}, {"rank_score": 2.0}))
        self.assertTrue(record_blocks_accuracy({"state": "scored"}, {"error": "stale"}))
        self.assertFalse(record_blocks_accuracy(None, {"rank_score": 2.0}))
        self.assertEqual(
            parsed_row_terminal(
                {"paper_id": "fixture", "score": 9.0, "predicted_tier": "poster", "error": "stale"},
                tier_known=True,
            ),
            "eval_error",
        )

    def test_calibration_all_fail_still_writes_a_summary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary) / "cache"
            _calibration_paper(cache, "fixture-err", state="error", our_bin=3)
            output = cache / "calibration_report.md"
            metrics = write_calibration(cache, output)
            self.assertEqual(metrics["n"], 0)
            self.assertIsNone(metrics["accuracy"])
            self.assertEqual(metrics["error_count"], 1)
            self.assertEqual(metrics["error_rate"], 1.0)
            self.assertEqual(metrics["planned"], 1)
            self.assertTrue(metrics["outcomes_balanced"])
            self.assertEqual(sum(metrics["outcomes"].values()), 1)
            text = output.read_text(encoding="utf-8")
            self.assertIn("| Accuracy |  |", text)
            self.assertNotIn("fixture-err", text)
            again = write_calibration(cache, output)
            self.assertEqual(again["outcomes"], metrics["outcomes"])
            self.assertEqual(again["accuracy"], metrics["accuracy"])

    def test_a_score_level_error_does_not_enter_calibration_accuracy(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary) / "cache"
            _calibration_paper(cache, "fixture-stale", state="scored", our_bin=3, score_error="stale execution")
            _calibration_paper(cache, "fixture-ok", state="scored", our_bin=6)
            metrics = write_calibration(cache, cache / "calibration_report.md")
            self.assertEqual(metrics["n"], 1)
            self.assertEqual(metrics["error_count"], 1)
            self.assertAlmostEqual(metrics["error_rate"], 0.5)
            text = (cache / "calibration_report.md").read_text(encoding="utf-8")
            self.assertNotIn("fixture-stale", text)
            self.assertIn("fixture-ok", text)

    def test_an_empty_calibration_cache_still_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary) / "cache"
            cache.mkdir()
            with self.assertRaises(PublicCalibrationError):
                write_calibration(cache, cache / "calibration_report.md")


class RankAndCvprFailureTests(unittest.TestCase):
    def test_rank_all_fail_rejects_and_drops_stale_scores(self) -> None:
        rank_eval = _rank_eval()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cache = root / "cache"
            _rank_paper(cache, "synthetic-rank-a", 2.0, "reject", [1, 3], state="error")
            _rank_paper(cache, "synthetic-rank-b", 8.0, "accept", [8, 8], state="error")
            output = root / "rank.json"
            stdout = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(io.StringIO()):
                code = rank_eval.main(
                    ["--cache", str(cache), "--output", str(output), "--fixed-set", "none", "--resamples", "10"]
                )
            self.assertEqual(code, 2)
            text = stdout.getvalue() + output.read_text(encoding="utf-8")
            self.assertIn("accuracy=empty", stdout.getvalue())
            self.assertNotIn("synthetic-rank-a", text)
            self.assertNotIn("synthetic-rank-b", text)
            self.assertNotIn("2.0", text)
            self.assertNotIn("8.0", text)
            body = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(body["n"], 0)
            self.assertIsNone(body["accuracy"])
            self.assertEqual(body["rows"], [])
            self.assertEqual(body["error_count"], 2)
            self.assertEqual(body["error_rate"], 1.0)
            self.assertEqual(body["planned"], 2)
            self.assertTrue(body["outcomes_balanced"])
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                rank_eval.main(
                    ["--cache", str(cache), "--output", str(output), "--fixed-set", "none", "--resamples", "10"]
                )
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["outcomes"], body["outcomes"])
            stale = root / "stale"
            _rank_paper(stale, "synthetic-stale-a", 2.0, "reject", [1, 3])
            _rank_paper(stale, "synthetic-stale-b", 8.0, "accept", [8, 8])
            for forum_id in ("synthetic-stale-a", "synthetic-stale-b"):
                path = stale / "papers" / forum_id / "project" / "our_score.json"
                score = json.loads(path.read_text(encoding="utf-8"))
                score["error"] = "stale execution"
                path.write_text(json.dumps(score), encoding="utf-8")
            stale_output = root / "stale.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rank_eval.main(
                    ["--cache", str(stale), "--output", str(stale_output), "--fixed-set", "none", "--resamples", "10"]
                )
            self.assertEqual(code, 2)
            stale_body = json.loads(stale_output.read_text(encoding="utf-8"))
            self.assertEqual(stale_body["n"], 0)
            self.assertIsNone(stale_body["accuracy"])
            self.assertEqual(stale_body["rows"], [])
            self.assertEqual(stale_body["error_count"], 2)
            self.assertNotIn("2.0", stale_output.read_text(encoding="utf-8"))
            self.assertNotIn("8.0", stale_output.read_text(encoding="utf-8"))

    def test_rank_keeps_scored_rows_and_counts_the_error(self) -> None:
        rank_eval = _rank_eval()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cache = root / "cache"
            _rank_paper(cache, "synthetic-rank-low", 1.0, "reject", [1, 3])
            _rank_paper(cache, "synthetic-rank-high", 4.0, "accept", [8, 8])
            _rank_paper(cache, "synthetic-rank-bad", 9.5, "accept", [8, 8], state="error")
            locked = root / "locked.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rank_eval.main(
                    ["--cache", str(cache), "--output", str(locked), "--fixed-set", "none", "--resamples", "10"]
                )
            self.assertEqual(code, 2)
            self.assertFalse(locked.is_file())
            output = root / "explore.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rank_eval.main(
                    [
                        "--cache",
                        str(cache),
                        "--output",
                        str(output),
                        "--fixed-set",
                        "none",
                        "--explore",
                        "--resamples",
                        "10",
                    ]
                )
            self.assertEqual(code, 0)
            body = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(body["confirmation"], "explore")
            self.assertEqual(body["n"], 2)
            self.assertEqual(body["error_count"], 1)
            self.assertEqual(body["planned"], 3)
            self.assertTrue(body["outcomes_balanced"])
            self.assertEqual(sum(body["outcomes"].values()), 3)
            blob = output.read_text(encoding="utf-8")
            self.assertNotIn("9.5", blob)
            self.assertNotIn("synthetic-rank-bad", blob)

    def test_locked_mode_refuses_a_shrunk_denominator(self) -> None:
        rank_eval = _rank_eval()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cache = root / "cache"
            _rank_paper(cache, "synthetic-rank-a", 2.0, "reject", [1, 3])
            _rank_paper(cache, "synthetic-rank-b", 8.0, "accept", [8, 10])
            _rank_paper(cache, "synthetic-rank-c", 5.0, "accept", [6, 6])
            complete = root / "complete.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rank_eval.main(
                    ["--cache", str(cache), "--output", str(complete), "--fixed-set", "none", "--resamples", "8"]
                )
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(complete.read_text(encoding="utf-8"))["n"], 3)
            (cache / "papers" / "synthetic-rank-c" / "heldout" / "human.json").unlink()
            missing = root / "missing.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rank_eval.main(
                    ["--cache", str(cache), "--output", str(missing), "--fixed-set", "none", "--resamples", "8"]
                )
            self.assertEqual(code, 2)
            self.assertFalse(missing.is_file())
            short = root / "short"
            _rank_paper(short, "synthetic-rank-a", 2.0, "reject", [1, 3])
            _rank_paper(short, "synthetic-rank-b", 8.0, "accept", [8, 10])
            _rank_paper(short, "synthetic-rank-c", 5.0, "accept", [6, 6])
            human = short / "papers" / "synthetic-rank-c" / "heldout" / "human.json"
            human.write_text(json.dumps({"decision": "accept", "ratings": [6]}), encoding="utf-8")
            short_output = root / "short.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rank_eval.main(
                    ["--cache", str(short), "--output", str(short_output), "--fixed-set", "none", "--resamples", "8"]
                )
            self.assertEqual(code, 2)
            self.assertFalse(short_output.is_file())
            listed = root / "listed"
            _rank_paper(listed, "synthetic-rank-a", 2.0, "reject", [1, 3])
            _rank_paper(listed, "synthetic-rank-b", 8.0, "accept", [8, 10])
            id_file = root / "ids.json"
            id_file.write_text(
                json.dumps(["synthetic-rank-a", "synthetic-rank-b", "synthetic-rank-missing"]),
                encoding="utf-8",
            )
            listed_output = root / "listed.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rank_eval.main(
                    [
                        "--cache",
                        str(listed),
                        "--ids",
                        str(id_file),
                        "--output",
                        str(listed_output),
                        "--fixed-set",
                        "none",
                        "--resamples",
                        "8",
                    ]
                )
            self.assertEqual(code, 2)
            self.assertFalse(listed_output.is_file())

    def test_failed_and_abstained_scores_stay_out_of_accuracy(self) -> None:
        rank_eval = _rank_eval()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for state, marker in (("failed", "9.0"), ("abstained", "9.0")):
                cache = root / state
                _rank_paper(cache, "synthetic-rank-low", 2.0, "reject", [1, 3])
                _rank_paper(cache, "synthetic-rank-held", 9.0, "accept", [8, 10], state=state)
                _rank_paper(cache, "synthetic-rank-high", 8.0, "accept", [8, 8])
                output = root / f"{state}.json"
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    code = rank_eval.main(
                        ["--cache", str(cache), "--output", str(output), "--fixed-set", "none", "--resamples", "8"]
                    )
                self.assertEqual(code, 2)
                self.assertFalse(output.is_file())
                explore = root / f"{state}-explore.json"
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    code = rank_eval.main(
                        [
                            "--cache",
                            str(cache),
                            "--output",
                            str(explore),
                            "--fixed-set",
                            "none",
                            "--explore",
                            "--resamples",
                            "8",
                        ]
                    )
                self.assertEqual(code, 0)
                body = json.loads(explore.read_text(encoding="utf-8"))
                self.assertEqual(body["confirmation"], "explore")
                self.assertEqual(body["n"], 2)
                self.assertEqual(body["planned"], 3)
                self.assertTrue(body["outcomes_balanced"])
                if state == "failed":
                    self.assertEqual(body["outcomes"]["eval_error"], 1)
                else:
                    self.assertEqual(body["outcomes"]["abstained"], 1)
                blob = explore.read_text(encoding="utf-8")
                self.assertNotIn(marker, blob)
                self.assertNotIn("synthetic-rank-held", blob)
            failed_only = root / "failed-only"
            _rank_paper(failed_only, "synthetic-rank-a", 2.0, "reject", [1, 3], state="failed")
            _rank_paper(failed_only, "synthetic-rank-b", 8.0, "accept", [8, 8], state="failed")
            failed_output = root / "failed-only.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rank_eval.main(
                    [
                        "--cache",
                        str(failed_only),
                        "--output",
                        str(failed_output),
                        "--fixed-set",
                        "none",
                        "--resamples",
                        "8",
                    ]
                )
            self.assertEqual(code, 2)
            failed_body = json.loads(failed_output.read_text(encoding="utf-8"))
            self.assertEqual(failed_body["n"], 0)
            self.assertIsNone(failed_body["accuracy"])
            self.assertEqual(failed_body["error_count"], 2)
            self.assertEqual(failed_body["rows"], [])
            self.assertNotIn("2.0", failed_output.read_text(encoding="utf-8"))
            self.assertNotIn("8.0", failed_output.read_text(encoding="utf-8"))
            abstain_only = root / "abstain-only"
            _rank_paper(abstain_only, "synthetic-rank-a", 2.0, "reject", [1, 3], state="abstained")
            _rank_paper(abstain_only, "synthetic-rank-b", 8.0, "accept", [8, 8], state="abstained")
            abstain_output = root / "abstain-only.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rank_eval.main(
                    [
                        "--cache",
                        str(abstain_only),
                        "--output",
                        str(abstain_output),
                        "--fixed-set",
                        "none",
                        "--resamples",
                        "8",
                    ]
                )
            self.assertEqual(code, 2)
            abstain_body = json.loads(abstain_output.read_text(encoding="utf-8"))
            self.assertEqual(abstain_body["n"], 0)
            self.assertIsNone(abstain_body["accuracy"])
            self.assertEqual(abstain_body["outcomes"]["abstained"], 2)
            self.assertEqual(abstain_body["rows"], [])
            again = root / "abstain-again.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                rank_eval.main(
                    [
                        "--cache",
                        str(abstain_only),
                        "--output",
                        str(again),
                        "--fixed-set",
                        "none",
                        "--resamples",
                        "8",
                    ]
                )
            self.assertEqual(
                json.loads(again.read_text(encoding="utf-8"))["outcomes"],
                abstain_body["outcomes"],
            )
            calibration = root / "calibration"
            _calibration_paper(calibration, "fixture-fail", state="failed", our_bin=3)
            _calibration_paper(calibration, "fixture-abs", state="abstained", our_bin=8)
            _calibration_paper(calibration, "fixture-ok", state="scored", our_bin=6)
            metrics = write_calibration(calibration, calibration / "calibration_report.md")
            self.assertEqual(metrics["n"], 1)
            self.assertEqual(metrics["error_count"], 1)
            self.assertEqual(metrics["outcomes"]["abstained"], 1)
            self.assertEqual(metrics["outcomes"]["scored"], 1)
            self.assertEqual(metrics["planned"], 3)
            self.assertTrue(metrics["outcomes_balanced"])
            self.assertIsNone(metrics["accuracy"])
            text = (calibration / "calibration_report.md").read_text(encoding="utf-8")
            self.assertNotIn("fixture-fail", text)
            self.assertNotIn("fixture-abs", text)
            repeated = write_calibration(calibration, calibration / "calibration_report.md")
            self.assertEqual(repeated["outcomes"], metrics["outcomes"])
            self.assertEqual(repeated["n"], metrics["n"])

    def test_cvpr_stale_error_score_leaves_the_denominator(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            cache = _cvpr_cache(
                Path(temporary),
                [
                    {"paper_id": "syn-poster", "score": 3.0, "predicted_tier": "poster"},
                    {"paper_id": "syn-oral", "score": 8.0, "predicted_tier": "oral"},
                    {
                        "paper_id": "syn-stale",
                        "score": 9.0,
                        "predicted_tier": "poster",
                        "error": "leftover score",
                    },
                ],
            )
            output = cache / "report.md"
            payload = write_report(cache, output, resamples=8, seed=1)
            metrics = payload["models"]["local-model"]["metrics"]
            self.assertEqual(metrics["n"], 2)
            self.assertEqual(metrics["error_count"], 1)
            self.assertIsNotNone(metrics["accuracy"])
            self.assertEqual(metrics["planned"], 3)
            self.assertTrue(metrics["outcomes_balanced"])
            blob = output.read_text(encoding="utf-8") + output.with_suffix(".analysis.csv").read_text(encoding="utf-8")
            self.assertNotIn("9.0", blob)
            again = write_report(cache, output, resamples=8, seed=1)
            self.assertEqual(
                again["models"]["local-model"]["metrics"]["outcomes"],
                metrics["outcomes"],
            )

    def test_cvpr_all_fail_keeps_a_structured_summary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            cache = _cvpr_cache(
                Path(temporary),
                [
                    {"paper_id": "syn-a", "score": 9.0, "predicted_tier": "poster", "status": "error"},
                    {"paper_id": "syn-b", "score": 1.0, "predicted_tier": "oral", "status": "error"},
                ],
            )
            output = cache / "report.md"
            payload = write_report(cache, output, resamples=8, seed=1)
            metrics = payload["models"]["local-model"]["metrics"]
            self.assertEqual(metrics["n"], 0)
            self.assertIsNone(metrics["accuracy"])
            self.assertEqual(metrics["error_count"], 2)
            self.assertEqual(metrics["error_rate"], 1.0)
            self.assertEqual(metrics["planned"], 2)
            self.assertTrue(metrics["outcomes_balanced"])
            self.assertEqual(sum(metrics["outcomes"].values()), 2)
            blob = output.read_text(encoding="utf-8") + output.with_suffix(".analysis.csv").read_text(encoding="utf-8")
            self.assertNotIn("9.0", blob)

    def test_blank_probe_choices_are_errors_and_failed_items_stay_out_of_recognition(self) -> None:
        summary = decop_accuracy(["", "", "", ""], ["A", "B", "C", "D"])
        self.assertIsNone(summary["accuracy"])
        self.assertEqual(summary["error_rate"], 1.0)
        self.assertEqual(summary["scored"] + summary["error_count"], summary["total"])
        self.assertEqual(summary["planned"], summary["total"])
        self.assertTrue(summary["balanced"])
        with tempfile.TemporaryDirectory() as temporary:
            material = Path(temporary)
            probe = material / "probes" / "local-model"
            probe.mkdir(parents=True)
            (material / "probe_keys").mkdir()
            (probe / "predictions.json").write_text(
                json.dumps(
                    {
                        "model_id": "local-model",
                        "items": [],
                        "error_items": [
                            {
                                "handoff_id": "abc123abc123",
                                "reason": "probe_failed",
                                "status": "error",
                                "template": "P-A",
                                "scores": {"title": 1.0},
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            (material / "probe_keys" / "local-model.json").write_text(
                json.dumps(
                    {
                        "items": [
                            {"handoff_id": "abc123abc123", "paper_id": "fixture-paper", "kind": "real"}
                        ]
                    }
                ),
                encoding="utf-8",
            )
            loaded = load_probe_summary(material)
            model = loaded["models"]["local-model"]
            self.assertEqual(model["papers"], {})
            self.assertIsNone(model["accuracy"])
            self.assertEqual(model["outcomes"]["eval_error"], 1)
            self.assertEqual(model["outcomes"]["scored"], 0)
            self.assertTrue(model["outcomes_balanced"])
            self.assertEqual(model["planned"], 1)


if __name__ == "__main__":
    unittest.main()
