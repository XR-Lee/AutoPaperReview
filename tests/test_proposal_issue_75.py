"""Regression tests for the non-paid proposal-harness follow-ups in issue 75."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unicodedata
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from autopaperreview.cli import build_parser, main
from autopaperreview.proposal import claim_review, file_io, preference, priority, reviewer_panel as panel
from autopaperreview.proposal.data import digest, label_leak_in, write
from autopaperreview.proposal.exemplars import packet
from autopaperreview.proposal.file_io import PROPOSAL_PLATFORM_ERROR, require_proposal_platform
from autopaperreview.proposal.leak_audit import HISTORY_PROMPT, LeakBlocked, PROMPT
from autopaperreview.proposal.priority import text_packet

ROOT = Path(__file__).resolve().parents[1]
PLAN = "Could violet tags index archival baskets by location?"
CROSS_FIELD = {"problem": "submission status:", "approach": "accepted"}


def _anchored_predict(root, proposals):
    ids = [f"synthetic-{index:02d}" for index in range(100)]
    write(root / "bank.json", [
        {
            "title": f"Kelp note {index}",
            "abstract": f"Peer note {index}.",
            "year": 2020,
            "revision_ms": 5,
            "forum": f"history-{index}",
            "split": "dev",
            "available_ms": 5,
            "key": f"hist-{index}",
            "opinion_ms": 4,
            "target": 1 + (index % 5),
            "proposal": {"problem": f"Ocean buoy {index} tracks kelp drift."},
            "opinions": ["A synthetic opinion."],
        }
        for index in range(8)
    ])
    write(root / "profile.json", {
        "ranker": {"method": "mean", "names": ["anchored"]},
        "prompts": {"match": digest(priority.PROMPTS["match"])},
    })
    write(root / "cohort.json", {
        "version": 1,
        "cases": [
            {"forum": fid, "split": "test", "year": 2024, "cutoff_ms": 50}
            for fid in ids
        ],
        "ids_sha256": digest(sorted(ids)),
    })
    write(root / "blind.json", [
        {
            "forum": fid,
            "proposal": proposals[index],
            "title": f"Bay label {index}",
            "abstract": f"Queue note {index}.",
        }
        for index, fid in enumerate(ids)
    ])
    output = root / "predictions.json"
    return [
        "proposal-review", "predict-rank",
        "--manifest", str(root / "cohort.json"),
        "--proposals", str(root / "blind.json"),
        "--profile", str(root / "profile.json"),
        "--work", str(root / "work"),
        "--output", str(output),
        "--jobs", "1",
    ], output


def _example(key, problem):
    return {
        "key": key,
        "split": "dev",
        "year": 2020,
        "revision_ms": 10,
        "opinion_ms": 11,
        "target": 3,
        "proposal": {"problem": problem},
        "excerpts": ["A synthetic opinion."],
    }


def _distinct(_body):
    return {"relation": "distinct"}


class LeakBlockedBatchTests(TestCase):
    def test_bare_id_and_cross_field_leaks_block_one_row(self):
        self.assertFalse(label_leak_in("violetbead"))
        with self.assertRaises(LeakBlocked) as bare:
            text_packet("violetbead")
        self.assertIn("identity leak", str(bare.exception))

        self.assertFalse(label_leak_in(CROSS_FIELD))
        with self.assertRaises(LeakBlocked) as joined:
            text_packet(CROSS_FIELD)
        self.assertIn("identity leak", str(joined.exception))

        kept = {"problem": "Index the trays.", "mechanism": "Label the bins."}
        self.assertEqual(text_packet(kept)["problem"], "Index the trays.")
        with self.assertRaises(ValueError) as plain:
            text_packet({"not_a_field": "Index beads."})
        self.assertNotIsInstance(plain.exception, LeakBlocked)
        self.assertIn("provide proposal fields only", str(plain.exception))
        with self.assertRaises(TypeError):
            text_packet(3)

    def test_predict_rank_keeps_the_other_forums(self):
        def transport(_argv, *, system, prompt, **_options):
            if system in (HISTORY_PROMPT, PROMPT):
                return '{"verdict":"clean"}', 0.01
            body = json.loads(prompt)
            return json.dumps({
                "favorable": "Concrete plan.",
                "unfavorable": "Thin comparison.",
                "wins": dict.fromkeys(body["examples"], 0.5),
                "estimate": 3.0,
                "confidence": 0.5,
            }), 0.01

        with TemporaryDirectory(prefix="apr-issue75-batch-") as folder:
            root = Path(folder)
            proposals = [
                "violetbead" if index == 0
                else CROSS_FIELD if index == 1
                else f"Warehouse bay {index} keeps maple ribbons."
                for index in range(100)
            ]
            argv, output = _anchored_predict(root, proposals)
            err = io.StringIO()
            with (
                redirect_stderr(err),
                redirect_stdout(io.StringIO()),
                patch("autopaperreview.command_transport.run_command", side_effect=transport),
                patch("autopaperreview.proposal.stages.run_command", side_effect=transport),
            ):
                code = main(argv)
            self.assertEqual(code, 0, err.getvalue())
            self.assertIn("leak audit blocked 2 of 100", err.getvalue())
            by_forum = {row["forum"]: row for row in json.loads(output.read_text(encoding="utf-8"))}
            self.assertEqual(by_forum["synthetic-00"]["status"], "leak_blocked")
            self.assertIsNone(by_forum["synthetic-00"]["overall"])
            self.assertEqual(by_forum["synthetic-01"]["status"], "leak_blocked")
            self.assertIsNone(by_forum["synthetic-01"]["overall"])
            self.assertIsInstance(by_forum["synthetic-02"]["overall"], (int, float))

    def test_a_failed_batch_leaves_an_existing_predictions_file(self):
        with TemporaryDirectory(prefix="apr-issue75-stale-") as folder:
            root = Path(folder)
            proposals = [
                "" if index == 0 else f"Warehouse bay {index} keeps maple ribbons."
                for index in range(100)
            ]
            argv, output = _anchored_predict(root, proposals)
            output.write_bytes(b"STALE\n")
            err = io.StringIO()
            with redirect_stderr(err), redirect_stdout(io.StringIO()):
                code = main(argv)
            self.assertEqual(code, 2, err.getvalue())
            self.assertIn("empty proposal", err.getvalue())
            self.assertEqual(output.read_bytes(), b"STALE\n")


class LegacyReceiptTests(TestCase):
    def _strip(self, module, stage, body, payload):
        judge = lambda _body: {"verdict": "clean"}
        wrapped = json.dumps({
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": payload,
        })
        layout = "claims" if module is claim_review else "panel"
        with TemporaryDirectory(prefix="apr-issue75-fd9799e-") as folder:
            root = Path(folder)
            with patch.object(module, "run_command", return_value=(wrapped, 0.01)):
                key, first = module.request(stage, body, root, False, leak_judge=judge)
            new_path = root / layout / stage / f"{key}.json"
            stored = json.loads(new_path.read_text(encoding="utf-8"))
            legacy_body = {name: stored[name] for name in ("request", "state", "output")}
            self.assertEqual(set(legacy_body), {"request", "state", "output"})
            legacy = root / stage / f"{key}.json"
            legacy.parent.mkdir(parents=True, exist_ok=True)
            legacy.write_text(
                json.dumps(legacy_body, sort_keys=True, indent=2) + "\n", encoding="utf-8"
            )
            original = legacy.read_bytes()
            new_path.unlink()
            with patch.object(module, "run_command", side_effect=AssertionError("model")):
                again_key, again = module.request(stage, body, root, False, leak_judge=judge)
            self.assertEqual(again_key, key)
            self.assertEqual(again["output"], first["output"])
            self.assertEqual(legacy.read_bytes(), original)
            self.assertEqual(set(json.loads(new_path.read_text(encoding="utf-8"))), set(legacy_body))
            self.assertNotEqual(new_path.resolve(), legacy.resolve())
            with patch.object(module, "run_command", side_effect=AssertionError("model")):
                offline_key, offline = module.request(stage, body, root, True, leak_judge=judge)
            self.assertEqual(offline_key, key)
            self.assertEqual(offline["output"], first["output"])
            self.assertEqual(legacy.read_bytes(), original)

    def test_fd9799e_claims_and_panel_are_replayed(self):
        self._strip(claim_review, "forecast", {"c1": PLAN}, {"c1": [50, 30, 1]})
        self._strip(
            panel, "forecast", {"s1": PLAN},
            [{"n": 20, "grade": 3, "pro": None, "con": None}],
        )

    def test_a_present_unusable_receipt_is_not_called_missing(self):
        judge = lambda _body: {"verdict": "clean"}
        wrapped = json.dumps({
            "type": "result", "subtype": "success", "is_error": False,
            "result": {"c1": [50, 30, 1]},
        })
        with TemporaryDirectory(prefix="apr-issue75-unusable-") as folder:
            root = Path(folder)
            with patch.object(claim_review, "run_command", return_value=(wrapped, 0.01)):
                key, _first = claim_review.request(
                    "forecast", {"c1": PLAN}, root, False, leak_judge=judge,
                )
            path = root / "claims" / "forecast" / f"{key}.json"
            stored = json.loads(path.read_text(encoding="utf-8"))
            stored.pop("reply")
            stored.pop("reply_sha256")
            stored["note"] = "kept"
            path.write_text(json.dumps(stored), encoding="utf-8")
            with patch.object(claim_review, "run_command", side_effect=AssertionError("model")):
                with self.assertRaises(ValueError) as caught:
                    claim_review.request("forecast", {"c1": PLAN}, root, True, leak_judge=judge)
            self.assertIn("is not reusable", str(caught.exception))
            self.assertNotIn("missing cached", str(caught.exception))


class PublishFollowUpTests(TestCase):
    def test_the_next_publish_removes_abandoned_staging(self):
        with TemporaryDirectory(prefix="apr-issue75-staging-") as folder:
            root = Path(folder)
            dead = root / ".apr-staging-deadbeef"
            nested = dead / "nested"
            nested.mkdir(parents=True)
            (nested / "partial.txt").write_text("x", encoding="utf-8")
            decoy = root / ".apr-staging-notdir"
            decoy.write_text("leave", encoding="utf-8")
            kept = root / ".apr-preserved-keep"
            kept.mkdir()
            (kept / "note.txt").write_text("keep", encoding="utf-8")
            path = root / "report.json"
            file_io.write_text(path, "NEW\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "NEW\n")
            self.assertFalse(dead.exists())
            self.assertEqual(decoy.read_text(encoding="utf-8"), "leave")
            self.assertEqual((kept / "note.txt").read_text(encoding="utf-8"), "keep")
            self.assertEqual(
                [path for path in root.glob(".apr-staging-*") if path.is_dir()],
                [],
            )

    def test_publish_uses_the_destination_filesystem(self):
        shm = Path("/dev/shm")
        if not shm.is_dir():
            self.skipTest("tmpfs is absent")
        with TemporaryDirectory(prefix="apr-issue75-xdev-") as folder:
            if os.stat(folder).st_dev == shm.stat().st_dev:
                self.skipTest("temporary directory is on the same filesystem as tmpfs")
            dest = Path(folder) / "out.json"
            previous = tempfile.tempdir
            tempfile.tempdir = str(shm)
            try:
                file_io.write_text(dest, "CROSS\n")
            finally:
                tempfile.tempdir = previous
            self.assertEqual(dest.read_text(encoding="utf-8"), "CROSS\n")
            self.assertFalse(list(Path(folder).glob(".apr-staging-*")))


class ExemplarOrderTests(TestCase):
    def test_canonical_keys_share_one_quartile_order(self):
        names = ["apple", "mango", "melon", "olive", "peach", "plum", "quince"]
        accented = "é-ledger"
        query = {"problem": "Index violet beads on the oak ledger."}
        violet = "Violet beads label one cloth sample beside a warm lamp."

        def rows(key):
            built = [_example(name, f"Catalogue cloth sample {name} by paper tab shape.") for name in names]
            built.append(_example(key, violet))
            return built

        bounds = {"target_year": 2024, "cutoff_ms": 20, "history_judge": _distinct}
        nfc = packet(query, rows(accented), **bounds)
        nfd = packet(query, rows(unicodedata.normalize("NFD", accented)), **bounds)
        self.assertEqual(nfc["examples"], nfd["examples"])
        rendered = json.dumps(nfc)
        self.assertEqual(rendered.count("Violet beads"), 1)

    def test_mixed_key_types_sort(self):
        rows = [_example(index, f"Catalogue cloth sample {index} by paper tab shape.") for index in range(7)]
        rows.append(_example("shelf", "Catalogue cloth sample shelf by paper tab shape."))
        query = {"problem": "Index trays by paper tab shape."}
        built = packet(query, rows, target_year=2024, cutoff_ms=20, history_judge=_distinct)
        self.assertEqual(len(built["examples"]), 4)
        wide = [_example(index, f"Catalogue cloth sample {index} by paper tab shape.") for index in range(14)]
        wide.append(_example("shelf", "Catalogue cloth sample shelf by paper tab shape."))
        shown, _grades = preference.panel(
            query, wide, 0, target_year=2024, cutoff_ms=20, history_judge=_distinct,
        )
        self.assertEqual(len(shown), 6)


class PlatformCheckTests(TestCase):
    def test_this_linux_passes(self):
        require_proposal_platform()
        score = build_parser().parse_args(["proposal-review", "score", "idea.md", "--work", "work"])
        self.assertTrue(score.proposal_harness)
        plugins = build_parser().parse_args(["plugins"])
        self.assertFalse(getattr(plugins, "proposal_harness", False))

    def test_other_platforms_and_a_missing_rename_fail(self):
        with patch("autopaperreview.proposal.file_io.sys.platform", "darwin"):
            with self.assertRaises(ImportError) as caught:
                require_proposal_platform()
        self.assertEqual(str(caught.exception), PROPOSAL_PLATFORM_ERROR)
        with patch("autopaperreview.proposal.file_io.ctypes.CDLL", return_value=object()):
            with self.assertRaises(ImportError) as caught:
                require_proposal_platform()
        self.assertEqual(str(caught.exception), PROPOSAL_PLATFORM_ERROR)

    def test_proposal_command_fails_before_work_when_fcntl_is_absent(self):
        script = (
            "import builtins, sys\n"
            "from pathlib import Path\n"
            "real = builtins.__import__\n"
            "def blocked(name, globals=None, locals=None, fromlist=(), level=0):\n"
            "    if name == 'fcntl':\n"
            "        raise ModuleNotFoundError('No module named fcntl')\n"
            "    return real(name, globals, locals, fromlist, level)\n"
            "builtins.__import__ = blocked\n"
            "sys.modules.pop('fcntl', None)\n"
            "from autopaperreview.cli import main\n"
            "work = Path(sys.argv[1])\n"
            "proposal = Path(sys.argv[2])\n"
            "code = main(['proposal-review', 'score', str(proposal), '--work', str(work)])\n"
            "print('proposal', code)\n"
            "print('work', work.exists())\n"
            "print('plugins', main(['plugins']))\n"
        )
        with TemporaryDirectory(prefix="apr-issue75-platform-") as folder:
            root = Path(folder)
            work = root / "work"
            proposal = root / "idea.md"
            proposal.write_text("Index trays.\n", encoding="utf-8")
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT / "src")
            completed = subprocess.run(
                [sys.executable, "-c", script, str(work), str(proposal)],
                cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=60,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn(PROPOSAL_PLATFORM_ERROR, completed.stderr)
        self.assertIn("proposal 2", completed.stdout)
        self.assertIn("work False", completed.stdout)
        self.assertIn("plugins 0", completed.stdout)

    def test_linux_proposal_command_passes_the_platform_check(self):
        with TemporaryDirectory(prefix="apr-issue75-linux-") as folder:
            root = Path(folder)
            err = io.StringIO()
            with redirect_stderr(err), redirect_stdout(io.StringIO()):
                code = main([
                    "proposal-review", "score", str(root / "missing.md"),
                    "--work", str(root / "work"),
                ])
        self.assertEqual(code, 2)
        self.assertNotIn(PROPOSAL_PLATFORM_ERROR, err.getvalue())
