"""Text-only transports must not be told to inspect figures they cannot see.

Synthetic manuscript text only. No model API.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import unittest
from importlib.resources import files
from pathlib import Path

from autopaperreview.modality import (
    CLOSED_BOOK_FIGURE_PARAGRAPH,
    FIGURE_INSPECTION_PARAGRAPH,
    METRIC_FIGURE_PARAGRAPH,
    REPRO_FIGURE_SENTENCE,
    SAR_FIGURE_BULLET,
    TEXT,
    TEXT_ONLY_FIGURE_NOTICE,
    VISION,
    VISUAL_QA_BINDING,
    VISUAL_QA_OPENING,
    apply_review_modality,
    compare_rank_caches,
    forecast_scoring_user_text,
    prompt_digest_report,
    synthetic_forecast_packet,
    text_only_instruction_sha256,
)
from autopaperreview.model_exec import (
    OpenAICompatibleAdapter,
    _source_span,
    forecast_task_text,
    full_text_packet,
    judgment_system_prompt,
)
from autopaperreview.pipeline import run_pipeline
from autopaperreview.rating import rate_venue
from autopaperreview.reporting import render_markdown
from autopaperreview.rubrics import COEFFICIENT_SET, FUSION_COEFFICIENT_SET
from tests.test_command_transport import CommandTransportCase
from tests.test_model_exec import MANUSCRIPT, _chat, _contribution, _text_request
from tests.test_rating import _all, _package

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "modality_rank_compare.py"

DISHONEST = (
    "open every page",
    "Open the original PDF page image",
    "read the PDF page",
    "Inspect the PDF page",
    "require PDF page inspection",
    "Inspect every numbered figure",
    "Inspect every rendered manuscript page",
    "mandatory inspection",
    "Bind the finding to a rendered page image",
    "visible mark that is not in the caption",
    "must carry `page_image_sha256`",
)


def _prompt(name: str) -> str:
    return files("autopaperreview").joinpath("prompts", name).read_text(encoding="utf-8")


def _route_packet(body: str) -> str:
    return "\n".join(["# Review", "", "## Route Instructions", "", body.strip(), ""])


class ModalityRewriteTests(unittest.TestCase):
    def test_packaged_prompts_still_ask_a_vision_model_to_inspect_figures(self) -> None:
        closed = _prompt("closed_book_v1.md")
        self.assertIn(CLOSED_BOOK_FIGURE_PARAGRAPH, closed)
        self.assertIn(FIGURE_INSPECTION_PARAGRAPH, synthetic_forecast_packet())
        self.assertIn(METRIC_FIGURE_PARAGRAPH, _prompt("metric_protocol_v1.md"))
        self.assertIn(REPRO_FIGURE_SENTENCE, _prompt("reproducibility_v1.md"))
        self.assertIn(SAR_FIGURE_BULLET, _prompt("sar_grounded_review_v1.md"))
        self.assertIn("Inspect every numbered figure", _prompt("figure_grounded_v1.md"))
        self.assertIn(VISUAL_QA_OPENING, _prompt("visual_qa_v1.md"))
        self.assertIn("format_check", _prompt("visual_qa_v1.md"))

    def test_vision_packet_is_the_same_object(self) -> None:
        packet = synthetic_forecast_packet()
        self.assertIs(apply_review_modality(packet, VISION), packet)

    def test_text_rewrite_is_limited_to_instructions_and_is_idempotent(self) -> None:
        plant = CLOSED_BOOK_FIGURE_PARAGRAPH
        packet = synthetic_forecast_packet().replace(
            "See Figure 1 for a bar that this packet only names in text.",
            "See Figure 1 for a bar that this packet only names in text.\n" + plant + "\n- PDF: `kept.pdf`",
        ).replace(
            "- Extracted candidates: none.",
            "- Extracted candidates: none.\n" + plant,
        )
        rewritten = apply_review_modality(packet, TEXT)
        self.assertEqual(apply_review_modality(rewritten, TEXT), rewritten)
        self.assertIn(TEXT_ONLY_FIGURE_NOTICE, rewritten)
        self.assertIn("## Figures (not available)", rewritten)
        self.assertNotIn("## Figures (mandatory inspection)", rewritten)
        self.assertIn("- PDF: not attached on this text-only review.", rewritten)
        self.assertIn("- PDF: `kept.pdf`", rewritten)
        self.assertNotIn("- PDF: `manuscript.pdf`", rewritten)
        body_start, body_end = _source_span(rewritten)
        source = rewritten[body_start:body_end]
        self.assertIn(plant, source)
        self.assertNotIn(TEXT_ONLY_FIGURE_NOTICE, source)
        listed = rewritten.split("## Listed contributions (audit each one)", 1)[1]
        self.assertIn(plant, listed)
        instructions = rewritten.split("## Route Instructions", 1)[1].split("## Source Text", 1)[0]
        figures = rewritten.split("## Figures (not available)", 1)[1].split("## Listed contributions", 1)[0]
        for region in (instructions, figures):
            for phrase in DISHONEST:
                self.assertNotIn(phrase, region, phrase)
        shown, _record = full_text_packet(rewritten)
        self.assertIn(TEXT_ONLY_FIGURE_NOTICE, shown)
        self.assertIn("Synthetic method counts eight tokens", shown)
        shown_start, shown_end = _source_span(shown)
        self.assertNotIn(TEXT_ONLY_FIGURE_NOTICE, shown[shown_start:shown_end])

    def test_visual_routes_keep_the_format_contract_and_drop_page_inspection(self) -> None:
        grounded = apply_review_modality(_route_packet(_prompt("figure_grounded_v1.md")), TEXT)
        self.assertIn("schema-valid review issues", grounded)
        self.assertNotIn("Inspect every numbered figure", grounded)
        self.assertNotIn("Bind the finding to a rendered page image", grounded)
        visual = apply_review_modality(_route_packet(_prompt("visual_qa_v1.md")), TEXT)
        self.assertIn("format_check", visual)
        self.assertIn("iclr2027.json", visual)
        self.assertNotIn(VISUAL_QA_OPENING, visual)
        self.assertNotIn(VISUAL_QA_BINDING, visual)
        self.assertIn("Do not emit `page_image_sha256`", visual)
        for name, phrase in (
            ("metric_protocol_v1.md", "read the PDF page"),
            ("reproducibility_v1.md", "Inspect the PDF page"),
            ("sar_grounded_review_v1.md", "require PDF page inspection"),
            ("closed_book_v1.md", "open every page"),
        ):
            rewritten = apply_review_modality(_route_packet(_prompt(name)), TEXT)
            self.assertNotIn(phrase, rewritten, name)
            self.assertIn(TEXT_ONLY_FIGURE_NOTICE, rewritten, name)

    def test_forecast_user_text_changes_and_the_task_and_system_prompt_do_not(self) -> None:
        packet = synthetic_forecast_packet()
        vision = forecast_scoring_user_text(packet, modality=VISION)
        text = forecast_scoring_user_text(packet, modality=TEXT)
        self.assertIn("Synthetic method counts eight tokens", vision)
        self.assertIn("Synthetic method counts eight tokens", text)
        self.assertIn("open every page", vision)
        self.assertIn(FIGURE_INSPECTION_PARAGRAPH, vision)
        self.assertNotIn("open every page", text)
        self.assertNotIn(FIGURE_INSPECTION_PARAGRAPH, text)
        self.assertIn(TEXT_ONLY_FIGURE_NOTICE, text)
        self.assertNotEqual(vision, text)
        self.assertEqual(judgment_system_prompt("forecast"), judgment_system_prompt("forecast"))
        self.assertEqual(forecast_task_text(), forecast_task_text(grounded_weaknesses=False))
        report = prompt_digest_report()
        self.assertTrue(report["user_messages_differ"])
        self.assertFalse(report["text_asks_for_figure_inspection"])
        self.assertTrue(report["vision_asks_for_figure_inspection"])
        self.assertEqual(report["prompts_changed_for_http"], [])
        self.assertTrue(report["prompts_changed_for_command"])
        digest = text_only_instruction_sha256()
        self.assertEqual(digest, text_only_instruction_sha256())
        self.assertEqual(len(digest), 64)
        int(digest, 16)

    def test_modality_does_not_change_the_rank_formula(self) -> None:
        panels = [
            {
                "sample": 0,
                "reviews": [
                    {"role": "specialist", "rating": 5, "confidence": 4, "expected": 5.4, "peak": 0.5, "probabilities": [0.0, 0.1, 0.5, 0.3, 0.1, 0.0]},
                    {"role": "other", "rating": 6, "confidence": 3, "expected": 6.4, "peak": 0.5, "probabilities": [0.0, 0.0, 0.2, 0.5, 0.3, 0.0]},
                    {"role": "senior", "rating": 3, "confidence": 3, "expected": 3.4, "peak": 0.6, "probabilities": [0.1, 0.6, 0.3, 0.0, 0.0, 0.0]},
                ],
                "forecast_mean": 5.0667,
                "vote_mean": 4.6667,
                "high": 6.4,
                "low": 3.4,
                "off_scale": 0,
                "renormalized": 1,
                "mode_mismatch": 0,
                "chair_mean": 5.2,
                "decision": 3.0,
            }
        ]
        metadata = {
            "holistic_rating": {
                "rating": 3.0,
                "samples": [3.0],
                "forecast_mean": 5.0667,
                "forecast_samples": [5.0667],
                "vote_mean": 4.6667,
                "vote_samples": [4.6667],
                "chair_mean": 5.2,
                "chair_samples": [5.2],
                "high_samples": [6.4],
                "low_samples": [3.4],
                "forecast_panels": panels,
                "main_text": {"source_chars": 1000, "shown_chars": 1000, "cut": "none"},
                "verified": True,
                "mode": "forecast",
            }
        }
        plain = _package("forecast", _all(8)).model_copy(
            update={"dimension_scores": [], "metadata": metadata}
        )
        marked = plain.model_copy(update={"metadata": {**metadata, "modality": TEXT}})
        left = rate_venue(plain, coefficient_set=FUSION_COEFFICIENT_SET)
        right = rate_venue(marked, coefficient_set=FUSION_COEFFICIENT_SET)
        self.assertAlmostEqual(left.value, 5.0667)
        self.assertAlmostEqual(right.value, 5.0667)
        self.assertEqual(left.metadata["venue_bin"], 5)
        self.assertEqual(right.metadata["venue_bin"], 5)
        self.assertEqual(left.metadata["rank_score"], right.metadata["rank_score"])
        self.assertEqual(left.metadata["visual_status"], "unchecked")
        self.assertNotIn("modality", left.metadata)
        markdown = render_markdown(marked, languages=["en"])
        self.assertIn("Review modality: `text`", markdown)
        self.assertIn("Figures were not shown", markdown)
        untouched = render_markdown(plain, languages=["en"])
        self.assertNotIn("Review modality", untouched)
        scored = marked.model_copy(update={"overall_score": right})
        scored_md = render_markdown(scored, languages=["en"])
        self.assertIn("Review modality: `text`", scored_md)
        self.assertIn("Rank score", scored_md)
        self.assertNotIn("- Weighted mean:", scored_md)
        self.assertNotIn("- Binding:", scored_md)
        capped = rate_venue(_package("cap-modality", _all(8)), coefficient_set=COEFFICIENT_SET)
        capped_pkg = _package("cap-modality", _all(8)).model_copy(
            update={"overall_score": capped, "metadata": {"modality": TEXT}}
        )
        capped_md = render_markdown(capped_pkg, languages=["en"])
        self.assertIn("- Binding: weighted", capped_md)
        self.assertIn("- Raw score:", capped_md)
        self.assertIn("Review modality: `text`", capped_md)
        chinese = render_markdown(capped_pkg, language="zh-Hans")
        self.assertIn("决定项：weighted", chinese)
        self.assertIn("审稿模态：`text`", chinese)


class TransportModalityTests(CommandTransportCase):
    def _packet_request(self, **metadata: object):
        packet = synthetic_forecast_packet()
        request = _text_request(**metadata).model_copy(
            update={"packets": {"M7": packet}, "source_text": MANUSCRIPT}
        )
        return packet, request

    def test_http_transport_keeps_the_figure_inspection_wording(self) -> None:
        bodies: list[bytes] = []

        def transport(request, timeout):
            del timeout
            bodies.append(request.data)
            return _chat(_contribution())

        _packet, request = self._packet_request()
        scratch = self.root / "http-scratch"
        scratch.mkdir()
        result = OpenAICompatibleAdapter(transport).execute(request, scratch)
        self.assertNotIn("modality", result.metadata)
        self.assertNotIn("modality", result.package.metadata)
        body = bodies[0].decode("utf-8")
        self.assertIn("open every page", body)
        self.assertIn(FIGURE_INSPECTION_PARAGRAPH, body)
        self.assertNotIn(TEXT_ONLY_FIGURE_NOTICE, body)

    def test_command_transport_sends_the_honest_instruction_and_records_text(self) -> None:
        _packet, request = self._packet_request(
            base_url="",
            command=self.command(),
            model="synthetic-cli",
            allow_remote=True,
            network_policy="allow",
        )
        scratch = self.root / "command-scratch"
        scratch.mkdir()
        result = OpenAICompatibleAdapter().execute(request, scratch)
        prompt = self.calls()[0]["prompt"]
        self.assertIn(TEXT_ONLY_FIGURE_NOTICE, prompt)
        self.assertNotIn("open every page", prompt)
        self.assertNotIn(FIGURE_INSPECTION_PARAGRAPH, prompt)
        self.assertIn("## Figures (not available)", prompt)
        self.assertEqual(result.metadata["modality"], TEXT)
        self.assertEqual(result.package.metadata["modality"], TEXT)
        self.assertEqual(result.metadata["egress"], "command")


class CommandPipelineModalityTests(CommandTransportCase):
    def test_stored_packet_keeps_inspection_and_the_run_records_text(self) -> None:
        workspace = self.root / "project"
        (workspace / "prompts").mkdir(parents=True)
        (workspace / "manuscript.txt").write_text(MANUSCRIPT + "\nSee Figure 1.\n", encoding="utf-8")
        (workspace / "prompts" / "closed_book_v1.md").write_text(_prompt("closed_book_v1.md"), encoding="utf-8")
        config = workspace / "review.toml"
        config.write_text(
            textwrap.dedent(
                f"""
                schema_version = 1

                [project]
                id = "synthetic-modality"
                title = "Synthetic modality"
                source = "manuscript.txt"
                run_root = ".runs"
                default_language = "en"
                network_policy = "allow"

                [[routes]]
                id = "M0"
                name = "Structured closed-book review"
                kind = "prompt"
                prompt = "prompts/closed_book_v1.md"
                prompt_version = "1.1"

                [[stages]]
                id = "ingest"
                type = "ingest"

                [[stages]]
                id = "prompt_packets"
                type = "prompt_packet"
                depends_on = ["ingest"]
                [stages.params]
                include_source_text = true

                [[stages]]
                id = "review"
                type = "execute_review"
                depends_on = ["prompt_packets"]
                [stages.params]
                adapter = "autopaperreview.model_exec:OpenAICompatibleAdapter"
                command = {json.dumps(self.command())}
                model = "synthetic-cli"
                allow_remote = true
                requires_network = true
                judgments = ["contributions"]
                timeout_seconds = 30

                [[stages]]
                id = "report"
                type = "report"
                depends_on = ["review"]
                """
            ).strip()
            + "\n",
            encoding="utf-8",
        )
        manifest = run_pipeline(config)
        review = manifest.stage("review")
        assert review is not None
        self.assertEqual(review.metadata["modality"], TEXT)
        self.assertEqual(manifest.metadata["modality"], TEXT)
        stored = next((workspace / ".runs").rglob("M0.md"))
        stored_text = stored.read_text(encoding="utf-8")
        self.assertIn("open every page", stored_text)
        self.assertIn("mandatory inspection", stored_text)
        self.assertNotIn(TEXT_ONLY_FIGURE_NOTICE, stored_text)
        prompt = self.calls()[0]["prompt"]
        self.assertIn(TEXT_ONLY_FIGURE_NOTICE, prompt)
        self.assertNotIn("open every page", prompt)
        self.assertNotIn("Open the original PDF page image", prompt)
        self.assertIn("## Figures (not available)", prompt)
        package = json.loads(next((workspace / ".runs").rglob("package.json")).read_text(encoding="utf-8"))
        self.assertEqual(package["metadata"]["modality"], TEXT)
        summary = json.loads(next((workspace / ".runs").rglob("summary.json")).read_text(encoding="utf-8"))
        self.assertEqual(summary["modality"], TEXT)
        report = next((workspace / ".runs").rglob("review_report.md")).read_text(encoding="utf-8")
        self.assertIn("Review modality: `text`", report)
        self.assertIn("Do not claim to have inspected them", prompt)
        again = run_pipeline(config)
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue(again.stage("review").metadata["cache_hit"])
        self.assertEqual(again.metadata["modality"], TEXT)


class RankCompareScriptTests(unittest.TestCase):
    def _write_cache(self, root: Path, rows: dict[str, tuple[float, str, list[float]]]) -> None:
        for name, (score, decision, ratings) in rows.items():
            paper = root / "papers" / name
            (paper / "project").mkdir(parents=True)
            (paper / "heldout").mkdir()
            (paper / "project" / "our_score.json").write_text(
                json.dumps({"rank_score": score}),
                encoding="utf-8",
            )
            (paper / "heldout" / "human.json").write_text(
                json.dumps({"decision": decision, "ratings": ratings, "stratum": "all"}),
                encoding="utf-8",
            )

    def test_compare_prints_aggregates_only(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before = root / "before"
            after = root / "after"
            self._write_cache(
                before,
                {
                    "synthetic-a": (4.0, "reject", [3.0, 4.0]),
                    "synthetic-b": (7.5, "accept", [7.0, 8.0]),
                    "synthetic-c": (6.0, "accept", [6.0, 6.0]),
                },
            )
            self._write_cache(
                after,
                {
                    "synthetic-a": (5.0, "reject", [3.0, 4.0]),
                    "synthetic-b": (6.0, "accept", [7.0, 8.0]),
                },
            )
            report = compare_rank_caches(before, after, resamples=40, seed=20261029)
            text = json.dumps(report)
            self.assertEqual(report["n"], 2)
            self.assertEqual(report["only_before"], 1)
            self.assertEqual(report["only_after"], 0)
            self.assertEqual(report["model_calls"], 0)
            self.assertEqual(report["difference"], "after_minus_before")
            self.assertIn("spearman", report["after_minus_before"])
            self.assertNotIn("synthetic-a", text)
            self.assertNotIn("synthetic-b", text)
            self.assertNotIn("synthetic-c", text)
            output = root / "out.json"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--before",
                    str(before),
                    "--after",
                    str(after),
                    "--output",
                    str(output),
                    "--resamples",
                    "40",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertNotIn("synthetic-a", completed.stdout)
            self.assertNotIn("synthetic-a", output.read_text(encoding="utf-8"))
            digest = subprocess.run(
                [sys.executable, str(SCRIPT), "--prompt-digest"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(digest.returncode, 0, digest.stderr)
            payload = json.loads(digest.stdout)
            self.assertTrue(payload["user_messages_differ"])
            self.assertNotEqual(payload["vision_user_sha256"], payload["text_user_sha256"])
            self.assertEqual(payload["prompts_changed_for_http"], [])
            refused = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--before",
                    str(ROOT / "README.md"),
                    "--after",
                    str(after),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(refused.returncode, 0)


if __name__ == "__main__":
    unittest.main()
