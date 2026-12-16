"""Review modality: what the model can actually see.

A command transport sends text and refuses page images. The route files and the
stored prompt packet keep the vision wording, so an HTTP transport and a vision
stage still read those bytes. The command transport rewrites figure-inspection
sentences in the user message it sends, and the run records ``modality: text``.

The rank formula does not read this flag. A later Gate 1 comparison is
``scripts/modality_rank_compare.py``. That script does not call a model.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from .hashing import canonical_json, sha256_bytes

TEXT = "text"
VISION = "vision"

TEXT_ONLY_FIGURE_NOTICE = (
    "Figures are not available on this text-only review. "
    "Do not claim to have inspected them. "
    "Judge only from captions and the manuscript text."
)

FIGURE_INSPECTION_HEADING = "## Figures (mandatory inspection)"
TEXT_ONLY_FIGURE_HEADING = "## Figures (not available)"

# The prompt_packet stage writes this paragraph for every vision-capable packet.
# Command transports replace it. Keep the wording here so the generator and the
# replacement cannot drift.
FIGURE_INSPECTION_PARAGRAPH = (
    "Open the original PDF page image for every numbered figure and table graphic. "
    "A caption restated from Source Text is not inspection. Each figure-backed issue "
    "must name the figure id, the page, and one visible mark that is not in the caption."
)
TEXT_ONLY_FIGURE_PARAGRAPH = (
    TEXT_ONLY_FIGURE_NOTICE
    + " Do not cite a page image or a visible mark that is not written in the text."
)

VISUAL_ROUTE_FIGURE_LINE = (
    "- This visual route must cover every inventoried Figure. "
    "Skipping a teaser or qualitative panel is a review defect."
)
TEXT_ONLY_VISUAL_ROUTE_LINE = (
    "- This route cannot see figure graphics. "
    + TEXT_ONLY_FIGURE_NOTICE
)

PDF_BULLET_REPLACEMENT = (
    "- PDF: not attached on this text-only review. Do not open it and do not invent visual evidence."
)
_PDF_BULLET = re.compile(r"^- PDF: `[^`]+`$", re.MULTILINE)

# Closed-book, metric, reproducibility, and SAR sentences are copied from the
# packaged prompts. Tests assert each old string is still in its file, so an
# edit of the vision prompt fails until the text-only replacement is updated.
CLOSED_BOOK_FIGURE_PARAGRAPH = (
    "If a sibling PDF exists, open every page that contains a numbered figure or table graphic. "
    "Caption paraphrase is not inspection. A claim that is only supported by a plot, diagram, "
    "or photo is unsupported until you cite a visible mark on that page."
)
METRIC_FIGURE_PARAGRAPH = (
    "When a metric or trade-off is shown only in a figure, read the PDF page: axes, units, legends, "
    "error bars, and overlaid published points. Do not treat a caption or a restated FLOP number "
    "as a reading of the plot."
)
TEXT_ONLY_METRIC_PARAGRAPH = (
    "When a metric or trade-off is shown only in a figure, "
    + TEXT_ONLY_FIGURE_NOTICE
    + " Do not treat a caption or a restated FLOP number as a reading of the plot."
)
REPRO_FIGURE_SENTENCE = "Inspect the PDF page before treating them as evidence."
TEXT_ONLY_REPRO_SENTENCE = (
    TEXT_ONLY_FIGURE_NOTICE
    + " Treat a qualitative figure as evidence only when the manuscript text says how it was sampled."
)
SAR_FIGURE_BULLET = (
    "- Figure-backed claims (qualitative examples, trade-off plots, robot photos, architecture cartoons) "
    "require PDF page inspection. A caption restated from manuscript.txt is not evidence that the figure was read."
)
TEXT_ONLY_SAR_BULLET = (
    "- Figure-backed claims (qualitative examples, trade-off plots, robot photos, architecture cartoons) "
    "cannot be checked on this text-only review. "
    + TEXT_ONLY_FIGURE_NOTICE
)
VISUAL_QA_OPENING = (
    "Inspect every rendered manuscript page at readable scale. Check clipping, overlap, missing glyphs, "
    "orphaned captions, broken tables, metadata inconsistencies, highlights, tracked changes, affiliations, "
    "correspondence markers, and page-number references."
)
TEXT_ONLY_VISUAL_QA_OPENING = (
    TEXT_ONLY_FIGURE_NOTICE
    + " Rendered pages were not shown, so do not judge clipping, overlap, glyphs, or other ink."
)
VISUAL_QA_LAYOUT = (
    "This route is layout QA. For scientific reading of plots, diagrams, and photos (axes, legends, overlays, "
    "whether the ink supports the citing sentence), use figure_grounded_v1."
)
TEXT_ONLY_VISUAL_QA_LAYOUT = "This route cannot see page ink. " + TEXT_ONLY_FIGURE_NOTICE
VISUAL_QA_FIRST_READ = (
    "First-read writing: describe what a first-time reader sees on the page before you name the defect. "
    "Cite the page. Fill `FirstReadNote` on issues."
)
TEXT_ONLY_VISUAL_QA_FIRST_READ = (
    "First-read writing: restate the layout claim from the manuscript text. "
    "Do not claim to have seen the page. Fill `FirstReadNote` on issues."
)
VISUAL_QA_FINDINGS = (
    "Visual findings must cite page numbers and must not be used to infer scientific facts that are not visible on the page."
)
TEXT_ONLY_VISUAL_QA_FINDINGS = (
    "Do not cite a page image. " + TEXT_ONLY_FIGURE_NOTICE
)
VISUAL_QA_BINDING = (
    "A multimodal finding must carry `page_image_sha256` and a `visible_mark` that is not the caption."
)
TEXT_ONLY_VISUAL_QA_BINDING = (
    "Do not emit `page_image_sha256` or a visible mark. Page images were not shown."
)

TEXT_ONLY_FIGURE_GROUNDED = (
    "Figures are not available on this text-only review. Do not claim to have inspected them. "
    "Judge only from captions and the manuscript text.\n\n"
    "For each Figure N or Table N named in the text, say whether the caption and the citing sentences "
    "agree, and what the text does not establish because the graphic was not shown. Do not cite a page "
    "image, a bbox, a page_image_sha256, or a visible mark that is not written in the text.\n\n"
    "Return schema-valid review issues bound to evidence IDs. Do not return free-form prose as the only result."
)

# What the command transport changes. HTTP, agent file-handoff, and visual_inspect
# do not use this table. The forecast system prompt and forecast_task_text are not
# in it.
TEXT_ONLY_PROMPT_CHANGES: tuple[dict[str, str], ...] = (
    {
        "transport": "command",
        "prompt": "prompts/closed_book_v1.md",
        "section": "route instructions",
        "change": "sibling-PDF figure-inspection paragraph",
    },
    {
        "transport": "command",
        "prompt": "prompt packet figures section",
        "section": "generated after the source text",
        "change": "mandatory page-image inspection block",
    },
    {
        "transport": "command",
        "prompt": "prompts/metric_protocol_v1.md",
        "section": "route instructions",
        "change": "read-the-PDF-page paragraph",
    },
    {
        "transport": "command",
        "prompt": "prompts/reproducibility_v1.md",
        "section": "route instructions",
        "change": "inspect-the-PDF-page sentence",
    },
    {
        "transport": "command",
        "prompt": "prompts/sar_grounded_review_v1.md",
        "section": "route instructions",
        "change": "figure-backed claims require PDF page inspection",
    },
    {
        "transport": "command",
        "prompt": "prompts/figure_grounded_v1.md",
        "section": "route instructions",
        "change": "entire visual-inspection prompt",
    },
    {
        "transport": "command",
        "prompt": "prompts/visual_qa_v1.md",
        "section": "route instructions",
        "change": "rendered-page inspection and page-image binding",
    },
)

_REWRITABLE_TITLES = frozenset({"route instructions"})
_FIGURES_TITLE_PREFIX = "figures ("


def review_modality(*, command: object | None) -> str:
    """Command transports are text-only. An HTTP chat transport can carry page images."""
    return TEXT if command else VISION


def _packaged_prompt(name: str) -> str:
    from importlib.resources import files

    return files("autopaperreview").joinpath("prompts", name).read_text(encoding="utf-8").strip()


def _replacement_pairs() -> tuple[tuple[str, str], ...]:
    """Old vision sentences and the text-only sentences that replace them.

    ``figure_grounded_v1.md`` is replaced as a whole, from the file the packet
    copies, so a text-only transport cannot send a newer inspection sentence
    that this table forgot. The other rows are single paragraphs.
    """
    figure_block = f"{FIGURE_INSPECTION_HEADING}\n\n{FIGURE_INSPECTION_PARAGRAPH}"
    text_block = f"{TEXT_ONLY_FIGURE_HEADING}\n\n{TEXT_ONLY_FIGURE_PARAGRAPH}"
    return (
        (_packaged_prompt("figure_grounded_v1.md"), TEXT_ONLY_FIGURE_GROUNDED),
        (figure_block, text_block),
        (FIGURE_INSPECTION_HEADING, TEXT_ONLY_FIGURE_HEADING),
        (FIGURE_INSPECTION_PARAGRAPH, TEXT_ONLY_FIGURE_PARAGRAPH),
        (VISUAL_ROUTE_FIGURE_LINE, TEXT_ONLY_VISUAL_ROUTE_LINE),
        (CLOSED_BOOK_FIGURE_PARAGRAPH, TEXT_ONLY_FIGURE_NOTICE),
        (METRIC_FIGURE_PARAGRAPH, TEXT_ONLY_METRIC_PARAGRAPH),
        (REPRO_FIGURE_SENTENCE, TEXT_ONLY_REPRO_SENTENCE),
        (SAR_FIGURE_BULLET, TEXT_ONLY_SAR_BULLET),
        (VISUAL_QA_OPENING, TEXT_ONLY_VISUAL_QA_OPENING),
        (VISUAL_QA_LAYOUT, TEXT_ONLY_VISUAL_QA_LAYOUT),
        (VISUAL_QA_FIRST_READ, TEXT_ONLY_VISUAL_QA_FIRST_READ),
        (VISUAL_QA_FINDINGS, TEXT_ONLY_VISUAL_QA_FINDINGS),
        (VISUAL_QA_BINDING, TEXT_ONLY_VISUAL_QA_BINDING),
    )


def text_only_instruction_sha256() -> str:
    """Digest of the sentences a command transport sends instead of figure inspection.

    The vision prompt files are not part of the digest. Editing one of them does
    not change the text-only user message, because that file is replaced by the
    fixed sentence below. Editing a replacement does change the digest, and the
    command stage signature includes it so a cached judgment is not reused.
    """
    payload = {
        "notice": TEXT_ONLY_FIGURE_NOTICE,
        "pdf_bullet": PDF_BULLET_REPLACEMENT,
        "replacements": [new for _old, new in _replacement_pairs()],
    }
    return sha256_bytes(canonical_json(payload).encode("utf-8"))


def _section_title(part: str) -> str | None:
    stripped = part.lstrip("\n")
    if not stripped.startswith("## "):
        return None
    return stripped.split("\n", 1)[0][3:].strip().casefold()


def _rewrite_part(part: str) -> str:
    title = _section_title(part)
    if title is None or title in _REWRITABLE_TITLES or title.startswith(_FIGURES_TITLE_PREFIX):
        rewritten = part
        for old, new in _replacement_pairs():
            rewritten = rewritten.replace(old, new)
        if title is not None and title.startswith(_FIGURES_TITLE_PREFIX):
            rewritten = _PDF_BULLET.sub(PDF_BULLET_REPLACEMENT, rewritten)
        return rewritten
    return part


def _rewrite_sections(text: str) -> str:
    parts = re.split(r"(?=\n## )", text)
    return "".join(_rewrite_part(part) for part in parts)


def apply_review_modality(packet: str, modality: str) -> str:
    """Return the packet a transport should send.

    ``vision`` returns ``packet`` unchanged. ``text`` replaces figure-inspection
    sentences in the route instructions and in the figures section. The source
    text, listed contributions, and retrieved excerpts are not edited, even when
    they contain the same sentence.
    """
    if modality == VISION:
        return packet
    if modality != TEXT:
        raise ValueError(f"modality must be {TEXT!r} or {VISION!r}")
    from .model_exec import _SOURCE_TEXT_HEADING, _source_span

    span = _source_span(packet)
    if span is None:
        return _rewrite_sections(packet)
    body_start, body_end = span
    prefix_end = body_start - len(_SOURCE_TEXT_HEADING)
    if prefix_end < 0 or packet[prefix_end:body_start] != _SOURCE_TEXT_HEADING:
        return _rewrite_sections(packet)
    prefix = _rewrite_sections(packet[:prefix_end])
    suffix = _rewrite_sections(packet[body_end:])
    return prefix + packet[prefix_end:body_end] + suffix


def forecast_scoring_user_text(
    packet: str,
    *,
    modality: str,
    grounded_weaknesses: bool = False,
) -> str:
    """The forecast user message for one modality.

    This is the same join ``_forecast_samples`` sends: the modality-adjusted
    packet after ``full_text_packet``, then ``forecast_task_text``. The system
    prompt is not included.
    """
    from .model_exec import forecast_task_text, full_text_packet

    adjusted = apply_review_modality(packet, modality)
    shown, _record = full_text_packet(adjusted)
    return shown + "\n\n" + forecast_task_text(grounded_weaknesses=grounded_weaknesses)


def synthetic_forecast_packet() -> str:
    """An M0-shaped packet with a synthetic manuscript. No paper text."""
    closed = _packaged_prompt("closed_book_v1.md")
    source = (
        "Synthetic method counts eight tokens on a toy split.\n"
        "See Figure 1 for a bar that this packet only names in text.\n"
    )
    figures = "\n".join(
        [
            "",
            FIGURE_INSPECTION_HEADING,
            "",
            FIGURE_INSPECTION_PARAGRAPH,
            "",
            "- PDF: `manuscript.pdf`",
            "- PDF SHA-256: `" + ("ab" * 32) + "`",
            "- Caption inventory from extracted text: Figure 1",
            VISUAL_ROUTE_FIGURE_LINE,
        ]
    )
    return (
        "\n".join(
            [
                "# Review Route M0: Structured closed-book review",
                "",
                "## Route Instructions",
                "",
                closed,
                "",
                "## Source Text",
                "",
                source.rstrip("\n"),
                figures,
                "",
                "## Listed contributions (audit each one)",
                "",
                "- Extracted candidates: none.",
            ]
        )
        + "\n"
    )


def prompt_digest_report(*, grounded_weaknesses: bool = False) -> dict[str, Any]:
    """SHA-256 of the forecast prompts each transport would send. No model call."""
    from .model_exec import forecast_task_text, judgment_system_prompt

    packet = synthetic_forecast_packet()
    system = judgment_system_prompt("forecast")
    task = forecast_task_text(grounded_weaknesses=grounded_weaknesses)
    vision = forecast_scoring_user_text(packet, modality=VISION, grounded_weaknesses=grounded_weaknesses)
    text = forecast_scoring_user_text(packet, modality=TEXT, grounded_weaknesses=grounded_weaknesses)
    return {
        "grounded_weaknesses": grounded_weaknesses,
        "system_sha256": sha256_bytes(system.encode("utf-8")),
        "task_sha256": sha256_bytes(task.encode("utf-8")),
        "system_unchanged_across_transports": True,
        "task_unchanged_across_transports": True,
        "vision_user_sha256": sha256_bytes(vision.encode("utf-8")),
        "text_user_sha256": sha256_bytes(text.encode("utf-8")),
        "user_messages_differ": vision != text,
        "vision_asks_for_figure_inspection": (
            CLOSED_BOOK_FIGURE_PARAGRAPH in vision and FIGURE_INSPECTION_PARAGRAPH in vision
        ),
        "text_asks_for_figure_inspection": (
            CLOSED_BOOK_FIGURE_PARAGRAPH in text or FIGURE_INSPECTION_PARAGRAPH in text
        ),
        "text_notice_present": TEXT_ONLY_FIGURE_NOTICE in text,
        "figure_instruction_sha256": text_only_instruction_sha256(),
        "prompts_changed_for_command": list(TEXT_ONLY_PROMPT_CHANGES),
        "prompts_changed_for_http": [],
        "rank_formula": "unchanged; modality is not an input to rate_venue",
    }


def _load_rank_rows(cache: Path) -> dict[str, dict[str, Any]]:
    """Rank rows keyed by cache directory name. The caller must not print the keys."""
    rows: dict[str, dict[str, Any]] = {}
    for score_path in sorted(cache.glob("papers/*/project/our_score.json")):
        directory_id = score_path.parents[1].name
        try:
            score = json.loads(score_path.read_text(encoding="utf-8"))
            human = json.loads((score_path.parents[1] / "heldout" / "human.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(score, dict) or not isinstance(human, dict):
            continue
        decision = human.get("decision")
        ratings = human.get("ratings")
        rank = score.get("rank_score")
        if decision not in {"accept", "reject"} or not isinstance(ratings, list) or len(ratings) < 2:
            continue
        if isinstance(rank, bool) or not isinstance(rank, (int, float)):
            continue
        try:
            means = [float(item) for item in ratings]
        except (TypeError, ValueError):
            continue
        stratum = human.get("stratum") or score.get("stratum") or "all"
        rows[directory_id] = {
            "rank_score": float(rank),
            "human_mean": sum(means) / len(means),
            "label": 1 if decision == "accept" else 0,
            "stratum": str(stratum),
        }
    return rows


def compare_rank_caches(
    before: Path,
    after: Path,
    *,
    resamples: int = 4000,
    seed: int = 20261029,
) -> dict[str, Any]:
    """Aggregate rank comparison of two local caches. The result has no paper ids.

    The paired difference is after minus before. This does not call a model and
    does not decide a promotion.
    """
    root = Path(__file__).resolve().parents[2]
    if (root / "benchmarks" / "promotion" / "paired_bootstrap.py").is_file():
        root_text = str(root)
        if root_text not in sys.path:
            sys.path.insert(0, root_text)
    from benchmarks.promotion.paired_bootstrap import paired_difference

    from .public_calibration import assert_local_only
    from .rank_metrics import agreement

    before_root = assert_local_only(Path(before))
    after_root = assert_local_only(Path(after))
    left = _load_rank_rows(before_root)
    right = _load_rank_rows(after_root)
    shared = sorted(set(left) & set(right))
    mismatch = 0
    rows: list[dict[str, Any]] = []
    for key in shared:
        if left[key]["human_mean"] != right[key]["human_mean"] or left[key]["label"] != right[key]["label"]:
            mismatch += 1
            continue
        rows.append(
            {
                "before_score": left[key]["rank_score"],
                "after_score": right[key]["rank_score"],
                "human_mean": left[key]["human_mean"],
                "label": left[key]["label"],
                "stratum": left[key]["stratum"],
            }
        )
    if len(rows) < 2:
        raise ValueError("need at least two papers with a rank and a human rating in both caches")

    def _arm(name: str) -> dict[str, Any]:
        scores = [row["before_score"] if name == "before" else row["after_score"] for row in rows]
        point = agreement(scores, [row["human_mean"] for row in rows], [row["label"] for row in rows])
        return {key: point[key] for key in ("n", "spearman", "kendall", "auc", "mae")}

    def _diff(statistic: str):
        def metric(sample: list[dict[str, Any]]) -> float | None:
            before_point = agreement(
                [row["before_score"] for row in sample],
                [row["human_mean"] for row in sample],
                [row["label"] for row in sample],
            )
            after_point = agreement(
                [row["after_score"] for row in sample],
                [row["human_mean"] for row in sample],
                [row["label"] for row in sample],
            )
            left_value = before_point[statistic]
            right_value = after_point[statistic]
            if left_value is None or right_value is None:
                return None
            return float(right_value) - float(left_value)

        return metric

    differences = {
        statistic: paired_difference(rows, _diff(statistic), resamples=resamples, seed=seed)
        for statistic in ("spearman", "kendall", "auc", "mae")
    }
    return {
        "n": len(rows),
        "only_before": len(set(left) - set(right)),
        "only_after": len(set(right) - set(left)),
        "human_mismatch": mismatch,
        "resamples": resamples,
        "seed": seed,
        "difference": "after_minus_before",
        "before": _arm("before"),
        "after": _arm("after"),
        "after_minus_before": differences,
        "model_calls": 0,
    }
