"""Proposal originality bands stay off the manuscript dimension prompt."""

import shlex
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from autopaperreview.model_exec import (
    _dimensions_user,
    judgment_prompt_fingerprint,
    proposal_originality_bands_text,
    rubric_prompt_text,
    rubric_text_for_packet,
)
from autopaperreview.proposal.priority import grok_command
from autopaperreview.stages.builtin import _packets_use_proposal_originality
from benchmarks.claimnov_pilot.grok_cli import ABSTRACT_CHARS, LR50_MODEL, lr50_grok_argv
from benchmarks.claimnov_pilot.project import write_project

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ROOT / "src" / "autopaperreview" / "prompts"
PAPER_OR6 = "A specific combination whose pieces already exist."
MANUSCRIPT_INTRO = (
    "\n\n## Rubric sar_bands_v1\n"
    "Choose one clause per dimension from the list below. "
    "The clause id in the schema is not a default. "
    "Read every clause and pick the condition the manuscript meets. "
    "Do not pick a lower clause unless that condition is met.\n\n"
)
PAPER_FINGERPRINTS = {
    "default": "7ceb4e932c5591ae0992cbfb60ebe7e60f49178939a0ed031aac5f234500fb0b",
    "grounded": "8e131d113d1cf54f706c070840fcb1702d057f50e4490b193d8b73a13769668b",
    "actions": "55653bd8083a910f8a68a7d463699aabe04ecf8013755a0934833e2131a8c12e",
    "feedback": "2be834acb5b7561b1c986f6ae8126740dc641c756c64d2817edbaa502e779cf2",
}


class ManuscriptPromptTests(unittest.TestCase):
    def test_manuscript_dimension_prompt_is_sar_bands_verbatim(self) -> None:
        packet = "A synthetic manuscript packet.\n- Input mode: manuscript\n"
        user = _dimensions_user(packet)
        self.assertEqual(user, packet + MANUSCRIPT_INTRO + rubric_prompt_text())
        self.assertIn(PAPER_OR6, user)
        self.assertIn("Matched controls, uncertainty", user)
        self.assertNotIn("proposal_originality_bands_v1", user)
        self.assertNotIn("A large pool is not by itself", user)
        decoy = "The notes mention - Input mode: `proposal` inside a sentence.\n"
        self.assertEqual(rubric_text_for_packet(decoy), rubric_prompt_text())

    def test_paper_prompt_fingerprint_is_unchanged(self) -> None:
        self.assertEqual(judgment_prompt_fingerprint(), PAPER_FINGERPRINTS["default"])
        self.assertEqual(
            judgment_prompt_fingerprint(grounded_weaknesses=True),
            PAPER_FINGERPRINTS["grounded"],
        )
        self.assertEqual(
            judgment_prompt_fingerprint(contribution_actions=True),
            PAPER_FINGERPRINTS["actions"],
        )
        self.assertEqual(
            judgment_prompt_fingerprint(contribution_feedback=True),
            PAPER_FINGERPRINTS["feedback"],
        )
        proposal = judgment_prompt_fingerprint(proposal_originality=True)
        self.assertNotEqual(proposal, PAPER_FINGERPRINTS["default"])
        self.assertEqual(proposal, judgment_prompt_fingerprint(proposal_originality=True))


class ProposalBandTests(unittest.TestCase):
    def test_proposal_packet_replaces_only_originality(self) -> None:
        packet = "Title: Synthetic widget counter.\n\n- Input mode: `proposal`\n"
        user = _dimensions_user(packet)
        bands = proposal_originality_bands_text()
        self.assertIn(bands.strip(), user)
        self.assertNotIn(PAPER_OR6, user)
        self.assertIn("Matched controls, uncertainty", user)
        self.assertIn("the proposal meets", user)
        for clause in ("or-2", "or-4", "or-6", "or-8", "or-10"):
            self.assertIn(f"`{clause}`", bands)
        self.assertIn("none of the supplied records states", user)
        paper = rubric_prompt_text()
        self.assertIn(PAPER_OR6, paper)
        self.assertIn("## importance_of_research_question", user)
        self.assertIn("## claims_supported", user)

    def test_dependency_packets_select_the_proposal_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            packet_dir = root / "prompt_packets"
            packet_dir.mkdir()
            (packet_dir / "M7.md").write_text(
                "Synthetic proposal.\n- Input mode: `proposal`\n", encoding="utf-8"
            )
            context = SimpleNamespace(
                stage=SimpleNamespace(depends_on=["prompt_packets"]),
                dependency_dir=lambda stage_id: root / stage_id,
            )
            self.assertTrue(_packets_use_proposal_originality(context))
            (packet_dir / "M7.md").write_text("A synthetic manuscript.\n", encoding="utf-8")
            self.assertFalse(_packets_use_proposal_originality(context))

    def test_real_proposal_packet_uses_the_new_bands(self) -> None:
        from autopaperreview.pipeline import run_pipeline

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_project(
                root,
                project_id="synthetic-proposal",
                proposal_text="Title: Synthetic Widget Counter\n\nAbstract\nCount synthetic widgets.\n",
                pool=[
                    {
                        "id": "synthetic-prior",
                        "title": "Synthetic Prior Note",
                        "abstract": "A prior method for counting synthetic widgets.",
                        "date": "2024-05-01",
                    }
                ],
                cutoff_date="2026-03-01",
                blocked_ids=[],
                prompts=PROMPTS,
                model="grok-4.7-build",
                base_url="http://127.0.0.1:9/v1",
                use_model=False,
            )
            manifest = run_pipeline(root / "review.toml")
            packet = (
                root / ".runs" / manifest.run_id / "stages" / "prompt_packets" / "M7.md"
            ).read_text(encoding="utf-8")
        user = _dimensions_user(packet)
        self.assertIn("- Input mode: `proposal`", packet)
        self.assertIn("A large pool is not by itself", user)
        self.assertNotIn(PAPER_OR6, user)
        self.assertIn("Matched controls, uncertainty", user)


class ClaimNovCommandTests(unittest.TestCase):
    def test_lr50_command_is_local_and_documented(self) -> None:
        argv = lr50_grok_argv()
        self.assertEqual(argv[0], "grok")
        self.assertIn(LR50_MODEL, argv)
        self.assertIn("{system_file}", argv)
        self.assertNotIn("{model}", argv)
        self.assertNotIn("APR_MODEL_API_KEY", shlex.join(argv))
        self.assertEqual(ABSTRACT_CHARS, 280)
        readme = (ROOT / "benchmarks" / "claimnov_pilot" / "README.md").read_text(encoding="utf-8")
        self.assertIn(shlex.join(argv), readme)
        self.assertIn("280", readme)
        self.assertIn("has not been executed", readme)

    def test_review_toml_uses_the_command_without_an_api_key(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_project(
                root,
                project_id="synthetic-proposal",
                proposal_text="Title: Synthetic Widget Counter\n\nAbstract\nCount synthetic widgets.\n",
                pool=[],
                cutoff_date="2026-03-01",
                blocked_ids=[],
                prompts=PROMPTS,
                model=LR50_MODEL,
                base_url="http://127.0.0.1:9/v1",
                use_model=False,
                command=grok_command(),
            )
            text = (root / "review.toml").read_text(encoding="utf-8")
        self.assertIn('model = "grok-4.7-build"', text)
        self.assertIn('"{model}"', text)
        self.assertIn('"{system_file}"', text)
        self.assertIn('input_mode = "proposal"', text)
        self.assertNotIn("APR_MODEL_API_KEY", text)
        self.assertNotIn("base_url", text)
        self.assertIn('network_policy = "allow"', text)
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(ValueError):
                write_project(
                    Path(temporary) / "both",
                    project_id="synthetic-proposal",
                    proposal_text="Count synthetic widgets.\n",
                    pool=[],
                    cutoff_date="2026-03-01",
                    blocked_ids=[],
                    prompts=PROMPTS,
                    model=LR50_MODEL,
                    base_url="http://127.0.0.1:9/v1",
                    use_model=True,
                    command=grok_command(),
                )


if __name__ == "__main__":
    unittest.main()
