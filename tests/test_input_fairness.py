"""E1–E4 regressions. Synthetic manuscripts and caches only."""

from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from autopaperreview.hashing import sha256_bytes
from autopaperreview.iclr_anonymize import anonymize_iclr_submission, residual_markers, residual_total
from autopaperreview.input_view import compare_views, same_input_comparison, text_record
from autopaperreview.model_exec import full_text_packet
from autopaperreview.public_calibration import ScoreRow, _write_project, repo_root, summarize
from autopaperreview.rank_metrics import RankScoreError, locked_rank_score
from autopaperreview.rubrics import COEFFICIENT_SET, FUSION_COEFFICIENT_SET

SENTINEL = "Lattice-7 holds at 0.91 on the toy stencil."
GRANT = "Synthetic Grant Agency award SG-000"
_IDENTITY = (
    "arXiv:2401.00001v1 [cs.LG] 1 Jan 2024\n\n"
    "Published as a conference paper at ICLR 2024\n\n"
    "Toy Title\n\n"
    "Ada Example\nUniversity of North Nowhere\nada.example@nowhere.edu\n"
    "https://github.com/ada-example/prism-sort\n\n"
    "Abstract. A synthetic abstract about Lattice-7.\n\n"
    "Introduction\nThe method is described before the grant.\n\n"
)


def _rank_eval():
    path = repo_root() / "scripts" / "rank_eval.py"
    spec = importlib.util.spec_from_file_location("rank_eval_input_fairness", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("rank_eval.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _audit():
    path = repo_root() / "scripts" / "audit_submission_leaks.py"
    spec = importlib.util.spec_from_file_location("audit_visible_input", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("audit_submission_leaks.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _score(cache: Path, forum_id: str, rank, ratings: list[int]) -> None:
    project = cache / "papers" / forum_id / "project"
    held = cache / "papers" / forum_id / "heldout"
    project.mkdir(parents=True)
    held.mkdir()
    (project / "our_score.json").write_text(
        json.dumps({"forum_id": forum_id, "rank_score": rank, "our_bin": 5, "candidates": {}}),
        encoding="utf-8",
    )
    (held / "human.json").write_text(
        json.dumps({"decision": "accept" if ratings[0] >= 6 else "reject", "ratings": ratings}),
        encoding="utf-8",
    )


class AcknowledgementSectionTests(unittest.TestCase):
    def test_later_scientific_sections_survive_and_funding_text_does_not(self) -> None:
        cases = {
            "numbered_dot": f"Acknowledgements\nWe thank {GRANT}.\n\n4. Experiments\n{SENTINEL}\n",
            "numbered_space": f"Acknowledgements\nWe thank {GRANT}.\n\n4 Experiments\n{SENTINEL}\n",
            "unnumbered": f"Funding\nSupported by {GRANT}.\n\nConclusion\n{SENTINEL}\n",
            "case_upper": f"ACKNOWLEDGEMENTS\nThanks to {GRANT}.\n\nEXPERIMENTS\n{SENTINEL}\n",
            "case_lower": f"acknowledgements\nThanks to {GRANT}.\n\nexperiments\n{SENTINEL}\n",
            "newline_split": f"Acknowledgements\nThanks to {GRANT}.\n\n4.\nExperiments\n{SENTINEL}\n",
            "hyphen_heading": f"Acknowledgements\nThanks to {GRANT}.\n\nExperi-\nments\n{SENTINEL}\n",
            "hyphen_ack": f"Acknowl-\nedgements\nThanks to {GRANT}.\n\nMethods\n{SENTINEL}\n",
            "inline": f"The prelude stands. Acknowledgements. We thank {GRANT}. 5. Conclusion {SENTINEL}\n",
            "eof_science": f"Acknowledgements\nThanks to {GRANT}.\n\nLimitations\n{SENTINEL}\n",
            "crlf": f"Acknowledgements\r\nThanks to {GRANT}.\r\n\r\nResults\r\n{SENTINEL}\r\n",
        }
        for name, body in cases.items():
            with self.subTest(name=name):
                cleaned, _removed = anonymize_iclr_submission(_IDENTITY + body)
                again, _removed_again = anonymize_iclr_submission(cleaned)
                self.assertIn(SENTINEL, cleaned)
                self.assertNotIn("SG-000", cleaned)
                self.assertIn("The method is described before the grant.", cleaned)
                self.assertEqual(residual_total(residual_markers(cleaned)), 0)
                self.assertEqual(again, cleaned)
                if name == "inline":
                    self.assertIn("The prelude stands.", cleaned)

    def test_a_funding_sentence_is_not_a_scientific_heading(self) -> None:
        text = _IDENTITY + (
            f"Acknowledgements\nExperiments were supported by {GRANT}.\n\n"
            "References\n[1] A synthetic neighbor.\n"
        )
        cleaned, _removed = anonymize_iclr_submission(text)
        self.assertNotIn("SG-000", cleaned)
        self.assertNotIn("were supported", cleaned)
        self.assertIn("[1] A synthetic neighbor.", cleaned)
        self.assertEqual(anonymize_iclr_submission(cleaned)[0], cleaned)

    def test_numbered_funding_sentences_stay_in_the_acknowledgement(self) -> None:
        dropped = {
            "numbered_results": (
                f"Acknowledgements\n4. Results were supported by {GRANT}.\n\n"
                "References\n[1] A synthetic neighbor.\n"
            ),
            "letter_experiments": (
                f"Acknowledgements\nA. Experiments were funded by {GRANT}.\n\nMethods\n{SENTINEL}\n"
            ),
            "space_number": (
                f"Acknowledgements\n4 Results were funded by {GRANT}.\n\nMethods\n{SENTINEL}\n"
            ),
            "identity_in_the_sentence": (
                "Acknowledgements\n4. Results were supported by ada.example@nowhere.edu "
                "at the University of North Nowhere.\n\nMethods\n" + SENTINEL + "\n"
            ),
            "inline_then_methods": (
                f"The prelude stands. Acknowledgements. 4. Results were supported by {GRANT}.\n"
                f"Methods\n{SENTINEL}\n"
            ),
        }
        for name, body in dropped.items():
            with self.subTest(name=name):
                cleaned, _removed = anonymize_iclr_submission(_IDENTITY + body)
                again, _removed_again = anonymize_iclr_submission(cleaned)
                self.assertNotIn("SG-000", cleaned)
                self.assertNotIn("nowhere.edu", cleaned)
                self.assertNotIn("University of North Nowhere", cleaned)
                self.assertEqual(residual_total(residual_markers(cleaned)), 0)
                self.assertEqual(again, cleaned)
                if "Methods" in body or "References" in body:
                    self.assertTrue(SENTINEL in cleaned or "[1] A synthetic neighbor." in cleaned)
        kept = {
            "results_show": f"Acknowledgements\nWe thank {GRANT}.\n\n4. Results show that {SENTINEL}\n",
            "were_consistent": (
                f"Acknowledgements\nWe thank {GRANT}.\n\n4. Results were consistent with the toy.\n{SENTINEL}\n"
            ),
            "bare_results": f"Acknowledgements\nWe thank {GRANT}.\n\nResults\n{SENTINEL}\n",
            "singular_result": f"Acknowledgements\nWe thank {GRANT}.\n\nResult\n{SENTINEL}\n",
            "markdown_results": f"Acknowledgements\nWe thank {GRANT}.\n\n## Results\n{SENTINEL}\n",
            "roman_results": f"Acknowledgements\nWe thank {GRANT}.\n\nIV Results\n{SENTINEL}\n",
            "run_in": f"Acknowledgements\nWe thank {GRANT}.\n\n4. Results {SENTINEL}\n",
        }
        for name, body in kept.items():
            with self.subTest(name=name):
                cleaned, _removed = anonymize_iclr_submission(_IDENTITY + body)
                again, _removed_again = anonymize_iclr_submission(cleaned)
                self.assertIn(SENTINEL, cleaned)
                self.assertNotIn("SG-000", cleaned)
                self.assertIn("The method is described before the grant.", cleaned)
                self.assertEqual(residual_total(residual_markers(cleaned)), 0)
                self.assertEqual(again, cleaned)


class VisibleInputTests(unittest.TestCase):
    def test_one_changed_character_blocks_the_same_input_claim(self) -> None:
        source = "Synthetic paragraph about Lattice-7.\nREFERENCES\nSynthetic reference.\n"
        packet = (
            "# Review Route M0\n\n## Source Text\n\n"
            + source
            + "## Figures (mandatory inspection)\n\n- none\n"
        )
        shown, record = full_text_packet(packet)
        self.assertEqual(shown, packet)
        tampered = source.replace("Lattice-7", "Lattice-8", 1)
        left = {
            "before_preprocess": text_record(source),
            "after_preprocess": text_record(source),
            "visible_body": text_record(source.strip()),
            "task_text": text_record("task-a"),
            "system_prompt": text_record("system-a"),
        }
        right = {
            **left,
            "visible_body": text_record(tampered.strip()),
        }
        blocked = same_input_comparison([(left, right)])
        self.assertFalse(blocked["same_input_pass"])
        self.assertEqual(blocked["mismatched"], 1)
        self.assertEqual(blocked["missing"], 0)
        same = same_input_comparison([(left, left)])
        self.assertTrue(same["same_input_pass"])
        self.assertEqual(same["match_rate"], 1.0)
        task_only = same_input_comparison([(left, {**left, "task_text": text_record("task-b")})])
        self.assertTrue(task_only["same_input_pass"])
        self.assertEqual(task_only["field_match_rates"]["visible_body"], 1.0)
        self.assertEqual(task_only["field_match_rates"]["task_text"], 0.0)
        missing = same_input_comparison([(left, None)])
        self.assertFalse(missing["same_input_pass"])
        self.assertEqual(missing["missing"], 1)
        self.assertEqual(record["shown_sha256"], sha256_bytes(source.strip().encode("utf-8")))

    def test_prepare_records_digests_and_not_the_manuscript(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "paper"
            destination.mkdir()
            raw = "Synthetic fetched manuscript before the cleaner.\n"
            prepared = "Synthetic prepared manuscript after the cleaner.\n"
            (destination / "manuscript.raw.txt").write_text(raw, encoding="utf-8")
            (destination / "manuscript.txt").write_text(prepared, encoding="utf-8")
            _write_project(
                destination,
                project_id="pub-synth",
                phase="prepare",
                adapter="agent",
                network_policy="none",
                requires_network=False,
            )
            view = json.loads((destination / "project" / "input_view.json").read_text(encoding="utf-8"))
            encoded = json.dumps(view)
            self.assertNotIn("Synthetic fetched", encoded)
            self.assertNotIn("Synthetic prepared", encoded)
            self.assertEqual(view["before_preprocess"], text_record(raw))
            self.assertEqual(view["after_preprocess"]["chars"], len(anonymize_iclr_submission(prepared)[0]))

    def test_compare_visible_prints_counts_only(self) -> None:
        audit = _audit()
        key = "syn-view-key"
        body = text_record("Synthetic visible body.")
        row = {
            "key": key,
            "visible_body": body,
            "task_text": text_record("task"),
            "system_prompt": text_record("system"),
            "before_preprocess": body,
            "after_preprocess": body,
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            left = root / "left.json"
            right = root / "right.json"
            left.write_text(json.dumps([row]), encoding="utf-8")
            right.write_text(json.dumps([row]), encoding="utf-8")
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = audit.main(["--compare-visible", str(left), str(right)])
            report = json.loads(stdout.getvalue())
            self.assertEqual(code, 0)
            self.assertTrue(report["same_input_pass"])
            self.assertNotIn(key, stdout.getvalue())
            changed = dict(row)
            changed["visible_body"] = text_record("Synthetic visible body!")
            right.write_text(json.dumps([changed]), encoding="utf-8")
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = audit.main(["--compare-visible", str(left), str(right)])
            report = json.loads(stdout.getvalue())
            self.assertEqual(code, 2)
            self.assertFalse(report["same_input_pass"])
            self.assertEqual(report["mismatched"], 1)
            self.assertNotIn(key, stdout.getvalue())
            self.assertEqual(compare_views([row], [changed])["mismatched"], 1)


class LockedDenominatorTests(unittest.TestCase):
    def test_locked_rank_rejects_a_value_off_the_venue_scale(self) -> None:
        self.assertEqual(locked_rank_score(6), 6.0)
        for value in (None, "", float("nan"), float("inf"), 0, 11, True, "6"):
            with self.subTest(value=value):
                with self.assertRaises(RankScoreError) as caught:
                    locked_rank_score(value)
                self.assertNotIn("11", str(caught.exception))
                self.assertNotIn("nan", str(caught.exception).lower())

    def test_invalid_locked_caches_exit_nonzero_and_explore_does_not_pass(self) -> None:
        rank = _rank_eval()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cases = {
                "null": None,
                "nan": float("nan"),
                "inf": float("inf"),
                "zero": 0,
                "eleven": 11,
            }
            for name, rank_value in cases.items():
                with self.subTest(name=name):
                    cache = root / name
                    output = root / f"{name}.json"
                    _score(cache, "syn-good-aa", 4.0, [1, 3])
                    _score(cache, "syn-bad-aa", rank_value, [8, 10])
                    stderr = io.StringIO()
                    with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                        code = rank.main(
                            ["--cache", str(cache), "--output", str(output), "--fixed-set", "none", "--resamples", "5"]
                        )
                    self.assertEqual(code, 2)
                    self.assertFalse(output.is_file())
                    self.assertNotIn("syn-bad-aa", stderr.getvalue())
                    self.assertNotIn("syn-good-aa", stderr.getvalue())
            cache = root / "mismatch"
            output = root / "mismatch.json"
            _score(cache, "syn-dir-aa", 4.0, [1, 3])
            path = cache / "papers" / "syn-dir-aa" / "project" / "our_score.json"
            score = json.loads(path.read_text(encoding="utf-8"))
            score["forum_id"] = "syn-other-bb"
            path.write_text(json.dumps(score), encoding="utf-8")
            _score(cache, "syn-dir-bb", 8.0, [8, 10])
            stderr = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                code = rank.main(
                    ["--cache", str(cache), "--output", str(output), "--fixed-set", "none", "--resamples", "5"]
                )
            self.assertEqual(code, 2)
            self.assertIn("directory", stderr.getvalue())
            self.assertNotIn("syn-other-bb", stderr.getvalue())
            cache = root / "error-state"
            _score(cache, "syn-err-aa", 4.0, [1, 3])
            _score(cache, "syn-err-bb", 8.0, [8, 10])
            (cache / "papers" / "syn-err-aa" / "status.json").write_text(
                json.dumps({"state": "error"}), encoding="utf-8"
            )
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = rank.main(
                    [
                        "--cache",
                        str(cache),
                        "--output",
                        str(root / "error.json"),
                        "--fixed-set",
                        "none",
                        "--resamples",
                        "5",
                    ]
                )
            self.assertEqual(code, 2)
            cache = root / "explore"
            output = root / "explore.json"
            _score(cache, "syn-exp-aa", 3.0, [1, 3])
            _score(cache, "syn-exp-bb", None, [6, 8])
            _score(cache, "syn-exp-cc", 8.0, [8, 10])
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = rank.main(
                    [
                        "--cache",
                        str(cache),
                        "--output",
                        str(output),
                        "--fixed-set",
                        "none",
                        "--explore",
                        "--resamples",
                        "5",
                    ]
                )
            saved = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(saved["confirmation"], "explore")
            self.assertEqual(saved["n"], 3)
            self.assertEqual(saved["metrics"]["shipped"]["n"], 2)
            self.assertIn("confirmation=explore", stdout.getvalue())
            self.assertNotIn("confirmation=pass", stdout.getvalue())
            cache = root / "sound"
            output = root / "sound.json"
            _score(cache, "syn-ok-aa", 3.0, [1, 3])
            _score(cache, "syn-ok-bb", 8.0, [8, 10])
            with redirect_stdout(io.StringIO()):
                code = rank.main(
                    ["--cache", str(cache), "--output", str(output), "--fixed-set", "none", "--resamples", "5"]
                )
            saved = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(saved["confirmation"], "not_confirmed")
            self.assertEqual(saved["n"], saved["metrics"]["shipped"]["n"])


class ProvenanceTests(unittest.TestCase):
    def _stamp(self, ids: list[str], *, grounded: bool = False) -> dict:
        from tests.test_fixed_eval import _formal_provenance

        return {
            "cheap": True,
            "coefficient_set": FUSION_COEFFICIENT_SET,
            "content_sha256": "a" * 64,
            "effort": "high",
            "fixed_set": "iclr-dev",
            "holistic_mode": "forecast",
            "holistic_samples": 1,
            "model_id": "toy",
            "related_work": "off",
            "status": "locked",
            **_formal_provenance(grounded, ids),
        }

    def test_formal_pass_requires_a_complete_stamp_and_labels_a_missing_coefficient(self) -> None:
        rank = _rank_eval()
        ids = ["syn-prov-aa", "syn-prov-bb"]
        manifest = {
            "status": "locked",
            "content_sha256": "a" * 64,
            "iclr": {"papers": [{"forum_id": item, "tier": "toy"} for item in ids]},
        }
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary) / "cache"
            output = Path(temporary) / "out.json"
            _score(cache, ids[0], 3.0, [1, 3])
            _score(cache, ids[1], 8.0, [8, 10])
            args = [
                "--cache",
                str(cache),
                "--output",
                str(output),
                "--fixed-set",
                "iclr-dev",
                "--model-id",
                "toy",
                "--effort",
                "high",
                "--resamples",
                "5",
            ]
            from unittest.mock import patch

            with patch.object(rank, "assert_manifest", return_value=manifest), patch.object(
                rank, "dev_ids", return_value=ids
            ), patch.object(rank, "RANK_BOOTSTRAP", {"resamples": 5}):
                stderr = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                    missing = rank.main(args)
                self.assertEqual(missing, 2)
                self.assertNotIn(ids[0], stderr.getvalue())
                (cache / "fixed-eval-run.json").write_text(json.dumps(self._stamp(ids)), encoding="utf-8")
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    code = rank.main(args)
            saved = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(saved["confirmation"], "pass")
            self.assertEqual(saved["provenance_coverage"], 1.0)
            self.assertEqual(saved["coefficient_set"], FUSION_COEFFICIENT_SET)
            self.assertEqual(saved["coefficient_set_source"], "stamp")
            self.assertEqual(saved["metrics"]["shipped"]["n"], 2)
            self.assertIn("confirmation=pass", stdout.getvalue())
            self.assertNotIn(ids[0], stdout.getvalue())

    def test_a_mixed_coefficient_cache_is_not_a_formal_pass(self) -> None:
        rank = _rank_eval()
        ids = ["syn-mix-aa", "syn-mix-bb"]
        manifest = {
            "status": "locked",
            "content_sha256": "a" * 64,
            "iclr": {"papers": [{"forum_id": item, "tier": "toy"} for item in ids]},
        }
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary) / "cache"
            _score(cache, ids[0], 3.0, [1, 3])
            _score(cache, ids[1], 8.0, [8, 10])
            for forum_id, label in ((ids[0], FUSION_COEFFICIENT_SET), (ids[1], COEFFICIENT_SET)):
                path = cache / "papers" / forum_id / "project" / "our_score.json"
                score = json.loads(path.read_text(encoding="utf-8"))
                score["coefficient_set"] = label
                path.write_text(json.dumps(score), encoding="utf-8")
            (cache / "fixed-eval-run.json").write_text(json.dumps(self._stamp(ids)), encoding="utf-8")
            from unittest.mock import patch

            with patch.object(rank, "assert_manifest", return_value=manifest), patch.object(
                rank, "dev_ids", return_value=ids
            ), patch.object(rank, "RANK_BOOTSTRAP", {"resamples": 5}):
                stderr = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                    code = rank.main(
                        [
                            "--cache",
                            str(cache),
                            "--output",
                            str(Path(temporary) / "out.json"),
                            "--fixed-set",
                            "iclr-dev",
                            "--model-id",
                            "toy",
                            "--effort",
                            "high",
                            "--resamples",
                            "5",
                        ]
                    )
            self.assertEqual(code, 2)
            self.assertIn("coefficient", stderr.getvalue())
            self.assertNotIn(ids[0], stderr.getvalue())

    def test_summarize_groups_a_mixed_coefficient_set(self) -> None:
        rows = [
            ScoreRow(
                project_id="pub-a",
                forum_id="SYNTHA",
                title="Synthetic accept",
                decision="accept",
                human_ratings=[8, 6],
                our_bin=8,
                pdf_source="openreview",
                coefficient_set=FUSION_COEFFICIENT_SET,
            ),
            ScoreRow(
                project_id="pub-b",
                forum_id="SYNTHB",
                title="Synthetic reject",
                decision="reject",
                human_ratings=[3, 3],
                our_bin=3,
                pdf_source="openreview",
                coefficient_set=COEFFICIENT_SET,
            ),
        ]
        metrics = summarize(rows)
        self.assertEqual(metrics["coefficient_set"], "mixed")
        self.assertFalse(metrics["coefficient_set_verified"])
        self.assertEqual(set(metrics["groups"]), {FUSION_COEFFICIENT_SET, COEFFICIENT_SET})
        self.assertTrue(metrics["groups"][FUSION_COEFFICIENT_SET]["coefficient_set_verified"])


if __name__ == "__main__":
    unittest.main()
