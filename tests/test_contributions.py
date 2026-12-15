from __future__ import annotations

import unittest
from pathlib import Path

from autopaperreview.contributions import extract_listed_contributions
from autopaperreview.ledger import (
    PENDING_CONTRIBUTION_RISK_EN,
    apply_contribution_audits,
    build_agenda,
    build_ledger_claims,
)
from autopaperreview.literature import generate_related_work_queries
from autopaperreview.related_work import derive_formulation
from autopaperreview.reporting import render_markdown
from autopaperreview.stages.builtin import _contribution_packet_lines
from autopaperreview.export_gate import ExportGateParams, export_gate_errors
from autopaperreview.models import LocalizedText, ReviewPackage, ReviewRoute, RouteKind

from tests.support import make_artifact, make_issue, localized


# Synthetic shapes only. Do not paste sentences from a manuscript into these fixtures.
PAREN_MANUSCRIPT = """
Title: Synthetic Ordering Fixture

Abstract
We propose a method.

Contributions. Our work makes three contributions. (1) We identify ordering of toy pairs as the knob under a fixed budget. (2) We develop a deterministic local step with placeholder matching. (3) We establish a small accuracy trade-off with a three-check protocol.

Related Work
Other methods exist.
"""

DOTTED_MANUSCRIPT = """
Contributions
The main contributions of this work are as follows:

1. We introduce a toy streaming sketch instead of raw tables or logs.
2. We construct a synthetic dataset containing labeled rows and matching notes.
3. We conduct a comparative check demonstrating a 2.50 times slowdown versus the placeholder.

Methodology
System overview follows.
"""

TWO_COLUMN = """
Contributions. Our work makes three contributions. (1) We           whereas side notes adapt
identify ordering of toy pairs as the knob. (2) We develop a        PlaceholderSide learns compact
deterministic local step with restoration. (3) We establish a       codes for this fixture only
longer toy trade-off. Related Work
"""


class ExtractListedContributionsTests(unittest.TestCase):
    def test_paren_enumeration(self) -> None:
        items = extract_listed_contributions(PAREN_MANUSCRIPT)
        self.assertEqual([item["index"] for item in items], [1, 2, 3])
        self.assertIn("ordering of toy pairs", str(items[0]["text"]))
        self.assertIn("deterministic local step", str(items[1]["text"]))
        self.assertIn("three-check", str(items[2]["text"]))

    def test_dotted_enumeration(self) -> None:
        items = extract_listed_contributions(DOTTED_MANUSCRIPT)
        self.assertEqual([item["index"] for item in items], [1, 2, 3])
        self.assertTrue(str(items[0]["text"]).startswith("We introduce"))
        self.assertIn("dataset", str(items[1]["text"]))
        self.assertIn("2.50", str(items[2]["text"]))

    def test_two_column_extract_keeps_left_column(self) -> None:
        items = extract_listed_contributions(TWO_COLUMN)
        self.assertEqual(len(items), 3)
        joined = " ".join(str(item["text"]) for item in items)
        self.assertNotIn("PlaceholderSide", joined)
        self.assertIn("ordering of toy pairs", joined)

    def test_roman_and_bullet_lists(self) -> None:
        roman = (
            "We contribute (i) a synthetic marker that jointly labels pose and delay "
            "on one toy manifold; (ii) a drawing loss that fuses a flat map with masks; "
            "(iii) an offline fixture path over a grid; and (iv) support "
            "for bench-left and bench-right setups.\nRelated Work\n"
        )
        items = extract_listed_contributions("Contributions. " + roman)
        self.assertEqual([item["index"] for item in items], [1, 2, 3, 4])
        bullets = """
Our contributions are:
• a practical toy sketch for a long fixture sequence.
• a geometry-primary frontend that combines a toy aligner with lifted anchors.
• an extensive fixture evaluation on stand-in logs and bench-scale capture.

Related Work
"""
        items = extract_listed_contributions(bullets)
        self.assertEqual([item["index"] for item in items], [1, 2, 3])
        self.assertIn("toy sketch", str(items[0]["text"]))

    def test_unknown_roman_token_does_not_crash(self) -> None:
        text = (
            "Contributions. (vv) this token is not a contribution index and should be skipped entirely. "
            "(i) We define a synthetic task on an invented benchmark with a clear protocol. "
            "(ii) We compare against a matched baseline on that same invented benchmark. "
            "Related Work\n"
        )
        items = extract_listed_contributions(text)
        self.assertEqual([item["index"] for item in items], [1, 2])

    def test_capitalized_non_we_item_stays_in_the_list(self) -> None:
        text = """
Our contributions are threefold: (1) We propose a fixture planner that models a toy signal.
(2) Additional synthetic supervision is designed to characterize a fixture relevance score.
(3) A placeholder forecaster is introduced to predict how that fixture score changes.

Related Work
"""
        items = extract_listed_contributions(text)
        self.assertEqual([item["index"] for item in items], [1, 2, 3])
        self.assertIn("Additional synthetic supervision", str(items[1]["text"]))

    def test_long_listed_contribution_quotes_do_not_block_bilingual_export(self) -> None:
        from autopaperreview.i18n import ensure_package_languages
        from autopaperreview.bilingual_coverage import markdown_bilingual_gaps

        text = """
Contributions
(1) We model a fixture allocation score in a toy query task before a geometric check under two named conditions.
(2) We introduce a synthetic distribution over placeholder evidence and a residual gate driven by a total count.
(3) We introduce a holdout split that removes two labeled groups and report accuracy on that split.

Related Work
"""
        claims = build_ledger_claims(text, manuscript_sha256="c" * 64)
        package = ReviewPackage(
            project_id="long-contrib",
            manuscript=make_artifact(),
            ledger_claims=claims,
        )
        filled = ensure_package_languages(package, ["en", "zh-Hans"])
        self.assertTrue(all(claim.claim.get("zh-Hans") is None for claim in filled.ledger_claims))
        self.assertTrue(all(claim.risk is not None and claim.risk.get("zh-Hans") for claim in filled.ledger_claims))
        markdown = render_markdown(filled, bilingual=True)
        self.assertEqual(markdown_bilingual_gaps(markdown), [])

    def test_synthetic_manuscript_has_no_listed_contributions(self) -> None:
        from pathlib import Path

        text = Path("examples/synthetic/manuscript.txt").read_text(encoding="utf-8")
        self.assertEqual(extract_listed_contributions(text), [])


class ContributionLedgerTests(unittest.TestCase):
    def test_listed_contributions_become_ledger_units_and_agenda(self) -> None:
        claims = build_ledger_claims(PAREN_MANUSCRIPT, manuscript_sha256="a" * 64)
        self.assertEqual([claim.id for claim in claims], ["C1", "C2", "C3"])
        self.assertTrue(all(claim.metadata.get("kind") == "listed_contribution" for claim in claims))
        agenda = build_agenda(claims)
        kinds = {item.metadata.get("kind") for item in agenda}
        self.assertEqual(kinds, {"evidence_completeness", "targeted_retrieval"})
        self.assertEqual(len(agenda), 6)

    def test_queries_include_per_contribution_retrieval(self) -> None:
        queries = generate_related_work_queries(PAREN_MANUSCRIPT)
        ids = [query.id for query in queries]
        self.assertIn("Q-baselines-1", ids)
        self.assertIn("Q-C1-same_problem", ids)
        self.assertIn("Q-C3-related_techniques", ids)
        targeted = [query for query in queries if query.generated_from == "listed_contribution"]
        self.assertEqual(len(targeted), 6)


    def test_covering_issue_replaces_pending_contribution_risk(self) -> None:
        claims = build_ledger_claims(PAREN_MANUSCRIPT, manuscript_sha256="a" * 64)
        self.assertEqual(claims[0].risk.primary, PENDING_CONTRIBUTION_RISK_EN)
        issue = make_issue(
            id="I012",
            location="Contribution 1; Table 1",
            title=localized("Contribution 1 is not isolated"),
            evidence=LocalizedText(
                primary="Tests: Table 1. Comparator: none. Missing: factorial.",
                language="en",
                translations={"zh-Hans": "测了：表 1。对照：无。缺什么：因子实验。"},
            ),
            route_ids=["M7"],
            category="contribution_audit",
        )
        package = ReviewPackage(
            project_id="contrib-audit",
            manuscript=make_artifact(),
            routes=[ReviewRoute(id="M7", name="contribution audit", kind=RouteKind.prompt)],
            ledger_claims=claims,
            issues=[issue],
        )
        filled = apply_contribution_audits(package)
        self.assertEqual(filled.ledger_claims[0].metadata.get("audit"), "checked")
        self.assertIn("Tests: Table 1", filled.ledger_claims[0].risk.primary)
        self.assertNotEqual(filled.ledger_claims[0].risk.primary, PENDING_CONTRIBUTION_RISK_EN)
        self.assertEqual(filled.ledger_claims[1].risk.primary, PENDING_CONTRIBUTION_RISK_EN)
        markdown = render_markdown(filled, bilingual=True)
        listed = markdown.split("## Listed Contributions")[1].split("## ")[0]
        self.assertIn("Tests: Table 1", listed)
        self.assertIn("测了：表 1", listed)
        self.assertNotIn(PENDING_CONTRIBUTION_RISK_EN, listed.split("`C2`")[0])

    def test_rejected_covering_issue_does_not_mark_the_contribution_checked(self) -> None:
        claims = build_ledger_claims(PAREN_MANUSCRIPT, manuscript_sha256="a" * 64)
        rejected = make_issue(
            id="I-old",
            location="Contribution 1; Table 1",
            title=localized("Contribution 1 is not isolated"),
            route_ids=["M7"],
            category="contribution_audit",
            decision="rejected",
        )
        open_issue = make_issue(
            id="I-open",
            location="Contribution 1; Table 1",
            title=localized("Contribution 1 still needs a comparator"),
            category="evaluation",
        )
        rejected_only = ReviewPackage(
            project_id="contrib-closed",
            manuscript=make_artifact(),
            routes=[ReviewRoute(id="M7", name="contribution audit", kind=RouteKind.prompt)],
            ledger_claims=claims,
            issues=[rejected],
        )
        untouched = apply_contribution_audits(rejected_only)
        self.assertNotEqual(untouched.ledger_claims[0].metadata.get("audit"), "checked")
        self.assertEqual(untouched.ledger_claims[0].risk.primary, PENDING_CONTRIBUTION_RISK_EN)
        both = rejected_only.model_copy(update={"issues": [rejected, open_issue]})
        filled = apply_contribution_audits(both)
        self.assertEqual(filled.ledger_claims[0].metadata.get("audit"), "checked")
        self.assertEqual(filled.ledger_claims[0].metadata.get("audit_issue_id"), "I-open")

    def test_report_renders_listed_contributions_section(self) -> None:
        claims = build_ledger_claims(PAREN_MANUSCRIPT, manuscript_sha256="a" * 64)
        package = ReviewPackage(
            project_id="contrib",
            manuscript=make_artifact(),
            ledger_claims=claims,
            issues=[make_issue(location="Contribution 1; Table 1")],
        )
        markdown = render_markdown(package, language="en")
        self.assertIn("## Listed Contributions", markdown)
        self.assertIn("`C1`", markdown)
        self.assertNotIn("## Claim Ledger", markdown)

    def test_export_gate_requires_each_listed_contribution_to_be_covered(self) -> None:
        claims = build_ledger_claims(PAREN_MANUSCRIPT, manuscript_sha256="a" * 64)
        package = ReviewPackage(
            project_id="contrib-gate",
            manuscript=make_artifact(),
            ledger_claims=claims,
            issues=[make_issue(location="Contribution 1")],
        )
        errors = export_gate_errors(package, ExportGateParams(require_contribution_coverage=True))
        self.assertTrue(any("C2" in item and "C3" in item for item in errors))
        package.issues = [
            make_issue(id="I001", location="Contribution 1"),
            make_issue(id="I002", location="Contribution 2; Table 2"),
            make_issue(id="I003", location="C3 ablation"),
        ]
        errors = export_gate_errors(package, ExportGateParams(require_contribution_coverage=True))
        self.assertFalse(any("listed contribution" in item for item in errors))

    def test_contribution_id_matches_beside_chinese_text_but_not_inside_a_longer_id(self):
        from autopaperreview.ledger import covering_contribution_issues

        claims = build_ledger_claims(PAREN_MANUSCRIPT, manuscript_sha256="a" * 64)
        beside = make_issue(id="I-zh", location="贡献C1的证据")
        longer = make_issue(id="I-long", location="See C10 and contribution 10")
        package = ReviewPackage(
            project_id="ids",
            manuscript=make_artifact(),
            ledger_claims=claims,
            issues=[beside, longer],
        )
        self.assertEqual([issue.id for issue in covering_contribution_issues(package, claims[0])], ["I-zh"])


# Synthetic layouts only. Do not adapt a manuscript into these fixtures.
_OFFICIAL = [
    "We release a labelled corpus of short messages",
    "We propose a calibration method for streaming filters",
    "We report a study across four languages",
]
_CAPTION_WORDS = ("normalised", "hashed", "threshold")


def _texts(items: list[dict[str, object]]) -> list[str]:
    return [str(item["text"]) for item in items]


class Issue88ContributionLayoutTests(unittest.TestCase):
    """Caption steps and later procedures must not become C1–Cn.

    The issue repro is the first test. The others are synthetic layouts that
    hit the same extractor: captions, numbered headings, and a real list.
    """

    def test_issue_88_repro_keeps_the_introduction_list(self) -> None:
        text = """Abstract
We study spam filtering. Our main contribution is a careful benchmark.

1. Introduction
Filtering short messages is hard.
Figure 1. Pipeline: (1) messages are normalised, (2) tokens are hashed, (3) a linear model scores them, (4) scores are calibrated, (5) a threshold is applied.
In summary, our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.

2. Related Work
Nothing here.
"""
        items = extract_listed_contributions(text)
        self.assertEqual([item["index"] for item in items], [1, 2, 3])
        self.assertEqual(_texts(items), _OFFICIAL)
        for word in _CAPTION_WORDS:
            self.assertNotIn(word, " ".join(_texts(items)))

    def test_repro_list_is_what_the_ledger_queries_and_packet_audit(self) -> None:
        text = """Abstract
We study spam filtering. Our main contribution is a careful benchmark.

1. Introduction
Filtering short messages is hard.
Figure 1. Pipeline: (1) messages are normalised, (2) tokens are hashed, (3) a linear model scores them, (4) scores are calibrated, (5) a threshold is applied.
In summary, our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.

2. Related Work
Nothing here.
"""
        claims = build_ledger_claims(text, manuscript_sha256="b" * 64)
        self.assertEqual([claim.id for claim in claims], ["C1", "C2", "C3"])
        self.assertEqual([claim.claim.primary for claim in claims], _OFFICIAL)
        self.assertTrue(all(claim.metadata.get("kind") == "listed_contribution" for claim in claims))
        targeted = [
            query.query
            for query in generate_related_work_queries(text)
            if query.generated_from == "listed_contribution"
        ]
        self.assertEqual(len(targeted), 6)
        blob = " ".join(targeted)
        self.assertIn("corpus", blob)
        self.assertIn("calibration", blob)
        for word in _CAPTION_WORDS:
            self.assertNotIn(word, blob)
        packet = "\n".join(_contribution_packet_lines(text))
        self.assertIn("`C1`: We release a labelled corpus of short messages", packet)
        self.assertNotIn("normalised", packet)
        self.assertEqual(derive_formulation(text).contributions, _OFFICIAL)

    def test_long_caption_steps_do_not_displace_a_shorter_claim_list(self) -> None:
        text = """Abstract
We study spam filtering. Our main contribution is a careful benchmark.

1. Introduction
Figure 1. Pipeline: (1) messages are normalised before tokenisation in this caption block, (2) tokens are hashed into a fixed bucket map for the caption, (3) a linear model scores them on the stream in this caption, (4) scores are calibrated against a held-out slice in this caption, (5) a threshold is applied to each score in this caption.
In summary, our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.

2. Related Work
Prior filters exist and must stay out of contribution three.
"""
        self.assertEqual(_texts(extract_listed_contributions(text)), _OFFICIAL)

    def test_caption_after_the_list_does_not_extend_it(self) -> None:
        text = """Our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.
Figure 1. Extra view: (1) messages are normalised before tokenisation in this later caption, (2) tokens are hashed into a fixed bucket map in this later caption, (3) a linear model scores them on the stream in this later caption, (4) scores are calibrated against a held-out slice in this later caption.

2. Related Work
Prior filters exist and must stay out of contribution three.
"""
        items = extract_listed_contributions(text)
        self.assertEqual(_texts(items), _OFFICIAL)
        self.assertNotIn("Prior filters", " ".join(_texts(items)))

    def test_multiline_table_and_figure_captions_are_skipped(self) -> None:
        layouts = {
            "wrapped figure": """Figure 1. Pipeline overview of the toy filter
with five stages drawn left to right.
(1) messages are normalised before tokenisation in this caption block
(2) tokens are hashed into a fixed bucket map for the caption
(3) a linear model scores them on the stream in this caption
In summary, our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.
""",
            "we steps before the lead-in": """Our main contribution is a careful benchmark.
Figure 1. Pipeline.
(1) We normalise messages before they are hashed into buckets for the caption.
(2) We hash tokens into a fixed vocabulary for the caption model.
In summary, our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.
""",
            "table and fig labels": """Table 2. Ablation steps: (1) removing the gate drops the toy accuracy in this caption, (2) removing the loss drops recall in this caption, (3) removing the norm drops stability in this caption.
Fig. 3: Encoder steps: (1) patches are flattened before the toy encoder in this caption, (2) positions are added before the first block in this caption.
Tab. 1. Counts: (1) the train split has forty rows in this caption, (2) the test split has ten rows in this caption.
Our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.
""",
            "same line lead-in": """Figure 1. Pipeline: (1) messages are normalised before tokenisation, (2) tokens are hashed into a fixed map. Our contributions are: (1) We release a labelled corpus of short messages. (2) We propose a calibration method for streaming filters. (3) We report a study across four languages.
""",
        }
        for name, text in layouts.items():
            with self.subTest(name=name):
                self.assertEqual(_texts(extract_listed_contributions(text)), _OFFICIAL)

    def test_figure_between_items_and_a_figure_mention_stay_in_the_list(self) -> None:
        between = """Our contributions are:
(1) We release a labelled corpus of short messages.
Figure 1. Histogram of that corpus across bins.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.
"""
        self.assertEqual(_texts(extract_listed_contributions(between)), _OFFICIAL)
        mentioned = """Our contributions are:
(1) We release a labelled corpus and plot it in Figure 2 for four languages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.
"""
        items = extract_listed_contributions(mentioned)
        self.assertIn("Figure 2", str(items[0]["text"]))
        self.assertEqual(len(items), 3)
        reference = """See Figure 1. The histogram is only a reference, not a caption block.
In summary, our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.
"""
        self.assertEqual(_texts(extract_listed_contributions(reference)), _OFFICIAL)

    def test_only_a_caption_list_is_not_promoted(self) -> None:
        text = """Abstract
Our main contribution is a careful benchmark.

1. Introduction
Figure 1. Pipeline: (1) messages are normalised before tokenisation in this caption, (2) tokens are hashed into a fixed bucket map in this caption, (3) a linear model scores them on the stream in this caption, (4) scores are calibrated against a held-out slice in this caption, (5) a threshold is applied to each score in this caption.

2. Related Work
Nothing.
"""
        self.assertEqual(extract_listed_contributions(text), [])
        claims = build_ledger_claims(text, manuscript_sha256="d" * 64)
        self.assertFalse(any(claim.metadata.get("kind") == "listed_contribution" for claim in claims))
        self.assertFalse(any(claim.id.startswith("C") and claim.id[1:].isdigit() for claim in claims))

    def test_numbered_headings_do_not_become_items_or_get_absorbed(self) -> None:
        numbered = """Our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.

2. Related Work
Prior filters exist and must stay out of contribution two.
"""
        items = extract_listed_contributions(numbered)
        self.assertEqual(len(items), 2)
        self.assertNotIn("Prior filters", " ".join(_texts(items)))
        self.assertNotIn("Related", str(items[-1]["text"]))
        experiments = """Our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.

3. Experiments
The protocol is separate and must stay out of contribution two.
"""
        items = extract_listed_contributions(experiments)
        self.assertNotIn("protocol", " ".join(_texts(items)).lower())
        roman = """Our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
II. Experiments
The protocol is separate and must stay out of contribution two.
"""
        self.assertNotIn("protocol", " ".join(_texts(extract_listed_contributions(roman))).lower())
        references = """Our contributions are as follows:
1. We introduce a toy streaming sketch instead of raw tables or logs.
2. We construct a synthetic dataset containing labeled rows and matching notes.

References
1. A. Author. Filler Note About Registration Methods In Proceedings, 2019.
2. B. Author. Another Filler Note With Enough Words To Pass, 2020.
"""
        items = extract_listed_contributions(references)
        self.assertEqual([item["index"] for item in items], [1, 2])
        self.assertNotIn("Filler", " ".join(_texts(items)))
        self.assertNotIn("References", " ".join(_texts(items)))
        dotted = """Abstract
Our main contribution is a benchmark.

1. Introduction
Filtering short messages is hard for the toy setup in this fixture.

Our contributions are as follows:
1. We release a labelled corpus of short messages.
2. We propose a calibration method for streaming filters.
3. We report a study across four languages.

2. Related Work
Nothing here belongs in a contribution.
"""
        items = extract_listed_contributions(dotted)
        self.assertEqual(_texts(items), _OFFICIAL)
        self.assertNotIn("Introduction", " ".join(_texts(items)))

    def test_introduction_lead_in_beats_the_abstract_list(self) -> None:
        text = """Abstract
Our contributions include:
(1) We sketch a toy filter in the abstract only for this fixture.
(2) We name an abstract-only baseline that the introduction replaces.

1. Introduction
In summary, our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.

2. Related Work
Done.
"""
        self.assertEqual(_texts(extract_listed_contributions(text)), _OFFICIAL)

    def test_abstract_list_survives_when_the_introduction_has_only_a_caption(self) -> None:
        text = """Abstract
Our contributions are:
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.

1. Introduction
Figure 1. Pipeline: (1) messages are normalised before tokenisation in this caption, (2) tokens are hashed into a fixed bucket map in this caption, (3) a linear model scores them on the stream in this caption, (4) scores are calibrated against a held-out slice in this caption, (5) a threshold is applied to each score in this caption.
The introduction has no second list.

2. Related Work
Done.
"""
        items = extract_listed_contributions(text)
        self.assertEqual(_texts(items), _OFFICIAL)
        self.assertNotIn("second list", " ".join(_texts(items)))

    def test_later_procedure_does_not_replace_the_lead_in_list(self) -> None:
        text = """Our contributions are:
(1) We propose a fixture planner that models a toy signal over a long horizon.
(2) Additional synthetic supervision is designed to characterize a fixture relevance score.
(3) A placeholder forecaster is introduced to predict how that fixture score changes.

The training procedure then repeats four numbered steps:
(1) We sample a batch from the toy stream and write it into a buffer.
(2) We update the gate using a fixed learning rate on that buffer.
(3) We calibrate the threshold on a held-out slice of the same stream.
(4) We repeat the update until the recorded loss is flat.

Related Work
Prior work stays outside the list.
"""
        items = extract_listed_contributions(text)
        self.assertEqual(
            _texts(items),
            [
                "We propose a fixture planner that models a toy signal over a long horizon",
                "Additional synthetic supervision is designed to characterize a fixture relevance score",
                "A placeholder forecaster is introduced to predict how that fixture score changes",
            ],
        )
        bullets = """Our contributions are:
• We release a labelled corpus of short messages for the toy task.
• We propose a calibration method for streaming filters in this fixture.
• We report a study across four languages on that same corpus.

The training procedure then repeats two extra bullets:
• We sample a batch from the toy stream into a fixed buffer.
• We update the gate from a fixed rate on that buffer alone.
"""
        items = extract_listed_contributions(bullets)
        self.assertEqual(len(items), 3)
        self.assertNotIn("buffer", " ".join(_texts(items)))

    def test_claim_verbs_beat_a_longer_list_without_a_lead_in(self) -> None:
        text = """Abstract
Our main contribution is a careful benchmark of toy filters.

1. Introduction
(1) messages are normalised before tokenisation in this long recipe step
(2) tokens are hashed into a fixed bucket map for this long recipe step
(3) a linear model scores them on the synthetic stream in this recipe
(4) scores are calibrated against a held-out slice in this recipe step
(5) a threshold is applied to each score at the end of this recipe

(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.

2. Related Work
Nothing.
"""
        self.assertEqual(_texts(extract_listed_contributions(text)), _OFFICIAL)

    def test_contributions_section_and_hyphenation_and_paragraphs(self) -> None:
        section = """3. Contributions
1. We introduce a toy streaming sketch instead of raw tables or logs.
2. We construct a synthetic dataset containing labeled rows and matching notes.

4. Experiments
The protocol is separate.
"""
        items = extract_listed_contributions(section)
        self.assertEqual([item["index"] for item in items], [1, 2])
        self.assertNotIn("protocol", " ".join(_texts(items)))
        later = """Related Work
Smith lists two contributions. (1) They propose a filter with enough words to pass the length check here. (2) They release a corpus with enough words to pass the length check here.

3. Contributions
(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.

Experiments
Done.
"""
        self.assertEqual(_texts(extract_listed_contributions(later)), _OFFICIAL)
        hyphen = """Our contributions are:
(1) We release a labelled cor-
pus of short messages for the toy task.
(2) We propose a calibration method for streaming filters.
"""
        items = extract_listed_contributions(hyphen)
        self.assertIn("corpus", str(items[0]["text"]))
        self.assertNotIn("cor-", str(items[0]["text"]))
        paragraphs = """Our contributions are:
(1) We release a labelled corpus of short messages.

The release includes four languages and a fixed split.

(2) We propose a calibration method for streaming filters.
(3) We report a study across four languages.
"""
        self.assertIn("fixed split", str(extract_listed_contributions(paragraphs)[0]["text"]))
        blanks = """Our contributions are:

(1) We release a labelled corpus of short messages.

(2) We propose a calibration method for streaming filters.

(3) We report a study across four languages.
"""
        self.assertEqual(_texts(extract_listed_contributions(blanks)), _OFFICIAL)

    def test_background_sentence_near_the_lead_in_does_not_drop_the_list(self) -> None:
        text = """Contributions.
Background notes stay in the preamble of this short fixture.
(1) We release a labelled corpus of short messages for the toy task.
(2) We propose a calibration method for streaming filters.
Related Work
Later text must stay outside the second contribution.
"""
        items = extract_listed_contributions(text)
        self.assertEqual([item["index"] for item in items], [1, 2])
        self.assertNotIn("Later text", " ".join(_texts(items)))

    def test_public_synthetic_example_list_is_unchanged(self) -> None:
        text = Path("examples/synthetic/related_work/manuscript.txt").read_text(encoding="utf-8")
        items = extract_listed_contributions(text)
        self.assertEqual(
            _texts(items),
            [
                "We define a sequence-level holdout for monocular specimen pose so that frames from one specimen do not leak into training",
                "We add a temporal fusion module on top of a public single-frame pose estimator",
                "We report pose error in millimeters on the holdout split",
            ],
        )


def _gap(left: str, right: str) -> str:
    return f"{left}    {right}"


# Synthetic layouts only. Lengths are what a full introduction list should return.
RECOVERY_CASES: list[tuple[str, str, int]] = [
    (
        "experiments sentence",
        """
Our contributions are:
1. We release a labelled corpus of short messages for the toy task.
2. We propose a calibration method for streaming filters in this fixture.
3. Experiments on four languages show a stable gain for the toy filter
under a fixed split and a public protocol.
4. We publish the code and the labelled split for the toy task.
""",
        4,
    ),
    (
        "running header",
        """
1 Introduction
Our contributions are:
(1) We release a labelled corpus of short messages for the toy task.
(2) We propose a calibration method for streaming filters in this fixture.
1 Introduction
(3) We report a study across four languages on that same corpus.
(4) We publish the code and the labelled split for the toy task.
""",
        4,
    ),
    (
        "page break",
        """
Our contributions are:
(1) We release a labelled corpus of short messages
-- 2 of 10 --
Anonymous CVPR submission
across four languages with a fixed public split.
(2) We propose a calibration method for streaming filters in this fixture.
(3) We report a study across four languages on that same corpus.
(4) We publish the code and the labelled split for the toy task.
""",
        4,
    ),
    (
        "short capitalized item",
        """
Our contributions are:
(1) We propose a fixture planner that models a toy signal over a long horizon.
(2) We design a calibration method for streaming filters in this fixture.
(3) Extensive experiments confirm the gain.
(4) We publish the code and the labelled split for the toy task.
""",
        4,
    ),
    (
        "dotted labels",
        """
Our contributions are:
1. Dataset
We release a labelled corpus of short messages for the toy task.
2. Method
We propose a calibration method for streaming filters in this fixture.
3. Experiments
We report a study across four languages on that same corpus.
4. Code
We publish the labelled split and the implementation for the toy task.

2. Related Work
Prior filters stay outside.
""",
        4,
    ),
    (
        "paren labels",
        """
Our contributions are:
(1) Dataset
We release a labelled corpus of short messages for the toy task.
(2) Method
We propose a calibration method for streaming filters in this fixture.
(3) Experiments
We report a study across four languages on that same corpus.
(4) Code
We publish the labelled split and the implementation for the toy task.
""",
        4,
    ),
    (
        "ordinal paragraph",
        """
In summary, our contributions are as follows.
First, we release a labelled corpus of short messages for the toy task and a fixed split.
Second, we propose a calibration method for streaming filters on that corpus.
Third, we report a study across four languages using the same fixed split.
Finally, we publish the code and the labelled split for the toy task.
""",
        4,
    ),
    (
        "ordinal finally",
        """
Our contributions are:
First, we release a labelled corpus of short messages for the toy task and a fixed split.
Second, we propose a calibration method for streaming filters on that corpus.
Finally, we publish the code and the labelled split for the toy task.
""",
        3,
    ),
    (
        "line numbers",
        """
Our contributions are as follows:
12 1. We release a labelled corpus of short messages for the toy task.
13 2. We propose a calibration method for streaming filters in this fixture.
14 3. We report a study across four languages on that same corpus.
15 4. We publish the code and the labelled split for the toy task.
""",
        4,
    ),
    (
        "wrapped number",
        """
Our contributions are:
1. We release a labelled corpus of
2. short messages drawn from four languages and a fixed public split.
2. We propose a calibration method for streaming filters on that corpus.
3. We report a study across four languages using the same fixed split.
4. We publish the code and the labelled split for the toy task.
""",
        4,
    ),
        (
            "two columns",
            "\n".join(
                [
                    _gap("Our contributions are as follows.", "Prior notes stay in the other column."),
                    _gap("(1) We release a labelled corpus of short", "(3) We report a study across four"),
                    _gap("messages across four languages.", "languages with a fixed public split."),
                    _gap("(2) We propose a calibration method for", "(4) We publish code and the labelled"),
                    _gap("streaming filters on that same corpus.", "split used by the study above."),
                    _gap("2. Related Work", "MarginNote should stay outside."),
                ]
            ),
            4,
        ),
        (
            "two columns mixed claims",
            "\n".join(
                [
                    _gap("Our contributions are as follows.", "Notes in the other column stay out."),
                    _gap("(1) We release a labelled corpus of short", "(3) Extensive experiments cover four"),
                    _gap("messages across four languages.", "languages and a fixed public split."),
                    _gap("(2) We propose a calibration method for", "(4) Code and the labelled split are"),
                    _gap("streaming filters on that same corpus.", "released for this two-column fixture."),
                ]
            ),
            4,
        ),
    (
        "longer claim list",
        """
1. Introduction
Our main contribution is a careful benchmark of toy filters.
(1) We sketch a tiny filter for this shorter competing list today.
(2) We name a tiny baseline for this shorter competing list today.
(3) We note a third tiny point for this shorter competing list.

(1) We release a labelled corpus of short messages.
(2) We propose a calibration method for streaming filters.
(3) Extensive experiments cover four languages and a fixed public split.
(4) Code and the labelled split are released for this longer competing list.
""",
        4,
    ),
    (
        "soft heading between items",
        """
Our contributions are:
(1) We release a labelled corpus of short messages for the toy task.
(2) We propose a calibration method for streaming filters in this fixture.
2. Method
(3) We report a study across four languages on that same corpus.
(4) We publish the code and the labelled split for the toy task.
""",
        4,
    ),
    (
        "bullets with section words",
        """
The contributions of this work are summarized below.
• Dataset. We release a labelled corpus of short messages for four languages.
• Method. We propose a calibration method for streaming filters in this fixture.
• Experiments. We report a study across four languages on that same corpus.
• Code. We publish the labelled split and the implementation for the toy task.
""",
        4,
    ),
    (
        "citations and numbers",
        """
The main contributions of this paper are:
- We release a labelled corpus of 12000 short messages, following the protocol of Smith and Lee [18].
- We propose a calibration method with a step size of 0.01 for streaming filters.
- We report a study on benchmarks A and B (Table 3) across four languages.
- We publish code at a placeholder URL and the labelled split used above.
""",
        4,
    ),
    (
        "inline paren",
        """
In this paper, our contributions are: (1) We release a labelled corpus of short messages for the toy task. (2) We propose a calibration method for streaming filters. (3) We report a study across four languages with a fixed split. (4) We publish the code and the labelled split.
""",
        4,
    ),
    (
        "cvpr-like intro",
        """
Anonymous CVPR submission
1 Introduction

Filtering short messages is a toy problem in this fixture.
Figure 1. Pipeline: (1) messages are normalised, (2) tokens are hashed, (3) a linear model scores them, (4) scores are calibrated, (5) a threshold is applied.

Our contributions are summarised as follows.
• We release a labelled corpus of 12000 short messages, following Smith and Lee [18].
• We propose a calibration method with a step size of 0.01 for streaming filters.
-- 2 of 9 --
• We report a study on benchmarks A and B (Table 3) across four languages.
• We publish the code and the labelled split used by that study.

2. Related Work
1. A. Author. Filler Note About Registration Methods, 2019.
2. B. Author. Another Filler Note With Enough Words To Pass, 2020.
""",
        4,
    ),
]


class ContributionRecoveryTests(unittest.TestCase):
    """Introduction lists stay intact when a line looks like a heading or a column."""

    def test_recovery_cases_return_the_full_list(self) -> None:
        for name, text, expected in RECOVERY_CASES:
            with self.subTest(name=name):
                items = extract_listed_contributions(text)
                self.assertEqual([item["index"] for item in items], list(range(1, expected + 1)))

    def test_page_furniture_and_headers_stay_out_of_the_item_text(self) -> None:
        by_name = {name: text for name, text, _expected in RECOVERY_CASES}
        running = " ".join(_texts(extract_listed_contributions(by_name["running header"])))
        self.assertNotIn("Introduction", running)
        broken = " ".join(_texts(extract_listed_contributions(by_name["page break"])))
        self.assertIn("across four languages", broken)
        self.assertNotIn("CVPR", broken)
        self.assertNotIn("2 of 10", broken)
        wrapped = extract_listed_contributions(by_name["wrapped number"])
        self.assertIn("short messages", str(wrapped[0]["text"]))
        self.assertTrue(str(wrapped[1]["text"]).startswith("We propose"))

    def test_columns_citations_and_ordinals_keep_every_claim(self) -> None:
        by_name = {name: text for name, text, _expected in RECOVERY_CASES}
        columns = extract_listed_contributions(by_name["two columns"])
        joined = " ".join(_texts(columns))
        self.assertIn("messages across four languages", str(columns[0]["text"]))
        self.assertNotIn("fixed public split", str(columns[0]["text"]))
        self.assertIn("fixed public split", str(columns[2]["text"]))
        self.assertNotIn("MarginNote", joined)
        mixed = extract_listed_contributions(by_name["two columns mixed claims"])
        self.assertIn("Extensive experiments", str(mixed[2]["text"]))
        self.assertIn("two-column fixture", str(mixed[3]["text"]))
        cited = " ".join(_texts(extract_listed_contributions(by_name["citations and numbers"])))
        for token in ("12000", "[18]", "0.01", "Table 3"):
            self.assertIn(token, cited)
        ordinal = " ".join(_texts(extract_listed_contributions(by_name["ordinal paragraph"])))
        for token in ("corpus", "calibration", "four languages", "labelled split"):
            self.assertIn(token, ordinal)
        longer = " ".join(_texts(extract_listed_contributions(by_name["longer claim list"])))
        self.assertIn("longer competing list", longer)
        self.assertNotIn("tiny filter", longer)

    def test_cvpr_like_intro_skips_the_caption_and_the_references(self) -> None:
        by_name = {name: text for name, text, _expected in RECOVERY_CASES}
        joined = " ".join(_texts(extract_listed_contributions(by_name["cvpr-like intro"])))
        self.assertIn("12000", joined)
        self.assertIn("0.01", joined)
        self.assertIn("Table 3", joined)
        self.assertNotIn("normalised", joined)
        self.assertNotIn("hashed", joined)
        self.assertNotIn("Filler", joined)
        self.assertNotIn("2 of 9", joined)

    def test_a_following_section_does_not_become_another_contribution(self) -> None:
        prose = """
Our contributions are:
1. We release a labelled corpus of short messages for the toy task.
2. We propose a calibration method for streaming filters.

3. Experiments
The protocol is separate and must stay out of the contribution list.
"""
        self.assertNotIn("protocol", " ".join(_texts(extract_listed_contributions(prose))).lower())
        claimed = """
Our contributions are:
1. We release a labelled corpus of short messages for the toy task.
2. We propose a calibration method for streaming filters.

3. Experiments
We evaluate the toy filter on four languages and this section must stay outside.

4. Conclusion
We summarise the toy findings in this closing section of the fixture.
"""
        joined = " ".join(_texts(extract_listed_contributions(claimed)))
        self.assertNotIn("stay outside", joined)
        self.assertNotIn("summarise", joined)
        narrative = """
Our main contribution is a benchmark.

The method proceeds as follows.
First, we normalise the toy messages before they are hashed into buckets for this fixture.
Second, we hash those tokens into a fixed vocabulary for the method section only.
Finally, we score each message with a linear model on the toy stream in this fixture.
"""
        self.assertEqual(extract_listed_contributions(narrative), [])


def _layout_line(number: int | None, left: str, right: str = "") -> str:
    """One pdftotext -layout line: margin number, left column, wide gutter, right column."""
    prefix = f"{number:>3}    " if number else ""
    if not right:
        return f"{prefix}{left}"
    pad = max(4, 56 - len(left))
    return f"{prefix}{left}{' ' * pad}{right}"


# Noisy pdftotext -layout shapes. Lengths are the contribution list, not the other column.
PATTERN_CASES: list[tuple[str, str, int, tuple[str, ...], tuple[str, ...]]] = [
    (
        "first item lowercase",
        "\n".join(
            [
                _layout_line(10, "1 Introduction", "margin"),
                _layout_line(11, "Our contributions are as follows.", "notes"),
                _layout_line(12, "1. we present the first labelled corpus of", "where alpha"),
                _layout_line(13, "short messages for this toy task across", "= {0, 1} and"),
                _layout_line(14, "four languages in the fixture.", "exp(-beta)."),
                _layout_line(15, "2. We propose a calibration method for", "noise"),
                _layout_line(16, "streaming filters on that same corpus.", "stays out"),
                _layout_line(17, "3. A novel study is reported across four", "languages"),
                _layout_line(18, "languages with a fixed public split.", "only"),
                _layout_line(19, "4. We publish the code and the labelled split.", "here"),
            ]
        ),
        4,
        ("we present the first", "We propose", "A novel", "labelled split"),
        ("alpha", "exp(", "{0, 1}"),
    ),
    (
        "first item on the next line",
        """
1 Introduction
Our contributions are as follows.
12 1.
13 We present the first labelled corpus of short messages for this toy task across four languages.
14 2.
15 We propose a calibration method for streaming filters in this fixture.
16 3.
17 A novel study is reported across four languages on that same public split.
18 4.
19 We publish the code and the labelled split for the toy task.
""",
        4,
        ("We present the first", "We propose", "A novel", "labelled split"),
        ("12 1", "13 We", "14 2"),
    ),
    (
        "colon labels",
        """
1 Introduction
Our contributions are summarised below.
21 1. Corpus:
22 We release a labelled corpus of short messages for the toy task.
23 2. Filter:
24 We propose a calibration method for streaming filters in this fixture.
25 3. Experiments:
26 We report a study across four languages on that same corpus.
27 4. Conclusion:
28 We publish the labelled split and the implementation for the toy task.

2. Related Work
Prior filters stay outside this list.
""",
        4,
        ("Corpus:", "Filter:", "Experiments:", "Conclusion:", "We publish"),
        ("Prior filters", "22 We", "28 We"),
    ),
    (
        "feature prose later",
        """
1 Introduction
(1) We propose a calibration method for streaming filters in this fixture.
(2) We introduce a labelled corpus of short messages across four languages.
(3) We devise a public split and release the implementation for the toy task.

4. Model
The contributions of the widget are:
(1) The widget can score a stream in one pass on short messages today.
(2) Moreover, the widget can adapt the threshold when the language changes.
(3) The widget can skip empty messages without a second pass over the data.
(4) The widget can cache the labelled split for the next call in the fixture.
""",
        3,
        ("We propose", "We introduce", "We devise"),
        ("widget can", "Moreover"),
    ),
    (
        "feature prose after the anchor",
        """
1 Introduction
The paper makes the following points about the toy filter.
(1) We propose a calibration method for streaming filters in this fixture.
(2) We introduce a labelled corpus of short messages across four languages.
(3) We devise a public split and release the implementation for the toy task.

The contributions of the widget are:
(1) The widget can score a stream in one pass on short messages today.
(2) Moreover, the widget can adapt the threshold when the language changes.
(3) The widget can skip empty messages without a second pass over the data.
(4) The widget can cache the labelled split for the next call in the fixture.
""",
        3,
        ("We propose", "We introduce", "We devise"),
        ("widget can", "Moreover"),
    ),
    (
        "features in the other column",
        "\n".join(
            [
                _layout_line(30, "1 Introduction", "other column"),
                _layout_line(31, "Our contributions are as follows.", "notes"),
                _layout_line(32, "(1) The widget can score a stream", "(1) We propose a calibration"),
                _layout_line(33, "in one pass on short messages.", "method for streaming filters."),
                _layout_line(34, "(2) Moreover, the widget can adapt", "(2) We introduce a labelled"),
                _layout_line(35, "the threshold when language changes.", "corpus of short messages here."),
                _layout_line(36, "(3) The widget can skip empty lines", "(3) We devise a public split"),
                _layout_line(37, "without a second pass over data.", "and release the implementation."),
            ]
        ),
        3,
        ("We propose", "We introduce", "We devise"),
        ("widget can", "Moreover"),
    ),
    (
        "section enumeration",
        "\n".join(
            [
                _layout_line(8, "1 Introduction", "margin"),
                _layout_line(9, "Our contributions follow.", "notes stay out"),
                _layout_line(10, "(Sec. 4.1) We propose a", "where alpha = {0, 1}"),
                _layout_line(11, "calibration method for", "and exp(-beta) scales"),
                _layout_line(12, "streaming filters here.", "a residual term only."),
                _layout_line(13, "(Sec. 4.2) We introduce a", "The widget can score."),
                _layout_line(14, "labelled corpus of short", "Moreover, it can adapt."),
                _layout_line(15, "messages across four languages.", "That prose stays out."),
            ]
        ),
        2,
        ("We propose", "We introduce", "four languages"),
        ("alpha", "exp(", "widget can"),
    ),
    (
        "where definitions",
        """
1 Introduction
We study a toy filter. Our contribution is empirical.
The loss is defined as follows, where
(1) alpha is the step size of the toy filter over the stream of short messages.
(2) beta = {0, 1} is the binary mask applied to each short message in the batch.
(3) exp(-gamma) scales the residual term of the calibration objective.
""",
        0,
        (),
        ("alpha", "exp("),
    ),
    (
        "loss lines",
        """
The contribution of the objective is written below.
(1) The loss equals exp(-alpha) plus a mask term beta for every short message.
(2) The set of active items is written S = {x | x > 0} over the toy batch.
(3) The total objective is L + lambda * L_reg with lambda kept small.
""",
        0,
        (),
        ("exp(", "L_reg"),
    ),
    (
        "function examples",
        """
The contribution of each function is illustrated below.
(1) f(x) = exp(-x) maps a positive input onto a small positive score.
(2) g(x) = {0, 1} returns the binary mask for the same input token.
(3) h(x) = alpha * x + beta is the linear case used by the toy filter.
""",
        0,
        (),
        ("exp(", "alpha"),
    ),
    (
        "greek definitions",
        """
1 Introduction
A contribution of the analysis is the following identity, where
(1) α is the step size of the toy filter over the stream of short messages.
(2) β ∈ {0, 1} is the binary mask applied to each short message.
(3) γ = exp(−α) scales the residual of the calibration objective.
""",
        0,
        (),
        ("α", "exp"),
    ),
    (
        "claims beside a where list",
        """
1 Introduction
Our contributions are as follows.
(1) We propose a calibration method for streaming filters in this fixture.
(2) We introduce a labelled corpus of short messages across four languages.

The symbols below are defined where
(1) alpha is the step size of the toy filter over the stream of short messages.
(2) beta = {0, 1} is the binary mask applied to each short message in the batch.
(3) exp(-gamma) scales the residual term of the calibration objective.
""",
        2,
        ("We propose", "We introduce"),
        ("alpha", "exp(", "{0, 1}", "defined where"),
    ),
]


class ContributionPatternTests(unittest.TestCase):
    """Dev-set loss patterns on noisy two-column text, without giving back the wins."""

    def test_pattern_cases(self) -> None:
        for name, text, expected, present, absent in PATTERN_CASES:
            with self.subTest(name=name):
                items = extract_listed_contributions(text)
                self.assertEqual([item["index"] for item in items], list(range(1, expected + 1)))
                joined = " ".join(_texts(items))
                for token in present:
                    self.assertIn(token, joined)
                for token in absent:
                    self.assertNotIn(token, joined)

    def test_instruction_taxonomy_and_table_rows_stay_empty(self) -> None:
        procedure = """
1 Introduction
Training proceeds as follows.
1. Sample a batch of short messages from the labelled corpus in this fixture.
2. Update the gate on that batch for one step of the toy filter.
3. Repeat the update until the calibration loss stops falling on the stream.
4. Save the threshold and the labelled split for the next run of the fixture.
"""
        taxonomy = """
2. Related Work
Prior filters fall into four groups.
(1) Lexical filters score each token of a short message independently today.
(2) Sequence filters read the whole message before assigning a label here.
(3) Hybrid filters mix both signals on the same fixed public split today.
(4) Adaptive filters change the threshold as the language changes here.
"""
        table = """
1 Introduction
Table 2. Toy numeric rows for this fixture only.
1. 0.91 0.88 0.90 0.87
2. 0.87 0.86 0.85 0.84
3. 0.93 0.91 0.92 0.90
"""
        self.assertEqual(extract_listed_contributions(procedure), [])
        self.assertEqual(extract_listed_contributions(taxonomy), [])
        self.assertEqual(extract_listed_contributions(table), [])


if __name__ == "__main__":
    unittest.main()
