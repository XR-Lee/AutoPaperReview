import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from autopaperreview.adapters import (
    DeterministicManuscriptAdapter,
    ReviewRequest,
    unresolved_drop_excerpts,
)
from autopaperreview.cli import main
from autopaperreview.export_gate import ExportGateParams, export_gate_errors
from autopaperreview.models import (
    Anchor,
    AnchorKind,
    EvidenceRecord,
    LedgerClaim,
    ReviewClaim,
    ReviewClaimKind,
    ReviewPackage,
    SourceRecord,
)
from autopaperreview.revision_feedback import no_change_audit, revision_feedback, supported_contributions
from tests.support import TEST_SHA256, localized, make_artifact, make_issue


MANUSCRIPT = (
    "Alpha counts the blue blocks in one tray. "
    "Beta records the red blocks on a second tray."
)
ALPHA = "Alpha counts the blue blocks in one tray."
BETA = "Beta records the red blocks on a second tray."


class RevisionFeedbackTests(unittest.TestCase):
    def test_legacy_tasks_keep_unknown_checks_and_pending_contributions(self):
        claim = LedgerClaim(
            id="C1", claim=localized("A synthetic claim"), metadata={"kind": "listed_contribution"}
        )
        issue = make_issue(location="Contribution C10")
        old = ReviewPackage(
            project_id="legacy", manuscript=make_artifact(), issues=[issue], ledger_claims=[claim]
        )
        packet = revision_feedback(old)
        self.assertIsNone(packet["tasks"][0]["completion_check"])
        self.assertEqual(packet["contributions"][0]["status"], "needs_review")
        self.assertTrue(export_gate_errors(old, ExportGateParams(require_contribution_coverage=True)))

    def test_default_screen_abstains_on_unrelated_uses_and_quotes_actual_defects(self):
        with TemporaryDirectory() as tmp:
            adapter = DeterministicManuscriptAdapter()
            request = ReviewRequest(
                project_id="screen",
                manuscript=make_artifact(),
                source_text="We measured image-level coverage on 95% of the tiles.",
            )
            clean = revision_feedback(adapter.execute(request, Path(tmp)).package)
            self.assertEqual(clean["tasks"], [])
            self.assertTrue(clean["coverage_notes"])
            request.source_text = "Observed accuracy was 83%. No confidence interval was reported."
            (task,) = revision_feedback(adapter.execute(request, Path(tmp)).package)["tasks"]
            self.assertEqual(task["quote"], "No confidence interval was reported.")
            self.assertTrue(task["completion_check"])

    def test_closed_issues_are_not_dispatched(self):
        old = ReviewPackage(
            project_id="closed", manuscript=make_artifact(), issues=[make_issue(decision="superseded")]
        )
        self.assertEqual(revision_feedback(old)["tasks"], [])

    def test_closed_issue_does_not_satisfy_the_coverage_gate(self):
        claim = LedgerClaim(
            id="C1",
            claim=localized(ALPHA),
            metadata={"kind": "listed_contribution", "index": 1},
        )
        package = ReviewPackage(
            project_id="closed-cover",
            manuscript=make_artifact(),
            ledger_claims=[claim],
            issues=[make_issue(id="I-C1", location="Contribution C1", decision="rejected")],
        )
        packet = revision_feedback(package, manuscript=MANUSCRIPT)
        self.assertEqual(packet["contributions"][0]["status"], "needs_review")
        self.assertEqual(packet["contributions"][0]["issue_ids"], [])
        errors = export_gate_errors(
            package, ExportGateParams(require_contribution_coverage=True), manuscript=MANUSCRIPT
        )
        self.assertTrue(any("C1" in item for item in errors))

    def test_rewrite_or_self_reported_anchor_is_not_no_change(self):
        sha = TEST_SHA256
        support = _evidence("E-C1", BETA, MANUSCRIPT, sha)
        echoed = _evidence("E-C1", ALPHA, MANUSCRIPT, sha)
        invented = EvidenceRecord(
            id="E-C1",
            source_id="S1",
            locator="manuscript[0:4]",
            claim="A sentence that was never written in this manuscript.",
            excerpt="A sentence that was never written in this manuscript.",
            artifact_sha256=sha,
            anchor=Anchor(
                kind=AnchorKind.text_offset,
                display="manuscript[0:4]",
                artifact_sha256=sha,
                encoding="utf-8",
                start=0,
                end=4,
                excerpt="A sentence that was never written in this manuscript.",
            ),
        )
        other = _evidence("E-C2", BETA, MANUSCRIPT, sha)
        cases = {
            "rewrite": _no_change_package(
                claim_text="The rewritten claim is fully verified.",
                claim_excerpt=ALPHA,
                evidence=[support],
                evidence_ids=["E-C1"],
            ),
            "claim_repeated_as_evidence": _no_change_package(
                claim_text=ALPHA,
                claim_excerpt=ALPHA,
                evidence=[echoed],
                evidence_ids=["E-C1"],
            ),
            "self_reported_anchor": _no_change_package(
                claim_text=ALPHA,
                claim_excerpt=ALPHA,
                evidence=[invented],
                evidence_ids=["E-C1"],
            ),
            "other_contribution_evidence": _no_change_package(
                claim_text=ALPHA,
                claim_excerpt=ALPHA,
                evidence=[other],
                evidence_ids=["E-C2"],
                extra_claims=[
                    LedgerClaim(
                        id="C2",
                        claim=localized(BETA),
                        in_paper_evidence_ids=["E-C2"],
                        metadata={"kind": "listed_contribution", "claim_excerpt": BETA},
                    )
                ],
            ),
        }
        for name, package in cases.items():
            with self.subTest(name=name):
                self.assertEqual(supported_contributions(package, manuscript=MANUSCRIPT), set())
                self.assertEqual(
                    revision_feedback(package, manuscript=MANUSCRIPT)["contributions"][0]["status"],
                    "needs_review",
                )
                _checked, unresolved = unresolved_drop_excerpts(
                    package, source_text=MANUSCRIPT, manuscript_sha=sha
                )
                self.assertTrue(unresolved)

    def test_grounded_no_change_stays_supported(self):
        package = _no_change_package(
            claim_text=ALPHA,
            claim_excerpt=ALPHA,
            evidence=[_evidence("E-C1", BETA, MANUSCRIPT, TEST_SHA256)],
            evidence_ids=["E-C1"],
        )
        self.assertEqual(supported_contributions(package, manuscript=MANUSCRIPT), {"C1"})
        self.assertEqual(
            revision_feedback(package, manuscript=MANUSCRIPT)["contributions"][0]["status"],
            "no_revision_requested",
        )
        _checked, unresolved = unresolved_drop_excerpts(
            package, source_text=MANUSCRIPT, manuscript_sha=TEST_SHA256
        )
        self.assertFalse(unresolved)

    def test_overlapping_support_is_not_independent_and_history_without_a_span_stays_unverified(self):
        contained = _evidence("E-C1", "blue blocks", MANUSCRIPT, TEST_SHA256)
        overlapping = _no_change_package(
            claim_text=ALPHA,
            claim_excerpt=ALPHA,
            evidence=[contained],
            evidence_ids=["E-C1"],
        )
        self.assertEqual(supported_contributions(overlapping, manuscript=MANUSCRIPT), set())
        self.assertIn("overlaps", no_change_audit(overlapping, manuscript=MANUSCRIPT)[1][0])
        anchored = _no_change_package(
            claim_text=ALPHA,
            claim_excerpt=ALPHA,
            evidence=[_evidence("E-C1", BETA, MANUSCRIPT, TEST_SHA256)],
            evidence_ids=["E-C1"],
        )
        self.assertEqual(supported_contributions(anchored), {"C1"})
        historical = EvidenceRecord(
            id="E-C1",
            source_id="S1",
            locator="page 1",
            claim="A stored observation.",
            excerpt=BETA,
        )
        package = _no_change_package(
            claim_text=ALPHA,
            claim_excerpt=ALPHA,
            evidence=[historical],
            evidence_ids=["E-C1"],
        )
        supported, problems = no_change_audit(package)
        self.assertEqual(supported, set())
        self.assertEqual(package.ledger_claims[0].metadata.get("verification"), "unverified")
        self.assertTrue(any("unverified" in item for item in problems))
        packet = revision_feedback(package)
        self.assertEqual(len(packet["contributions"]), 1)
        self.assertEqual(packet["contributions"][0]["contribution_id"], "C1")
        self.assertEqual(packet["contributions"][0]["status"], "unverified")

    def test_a_later_copy_contained_by_the_support_is_not_independent(self):
        claim = "Alpha counts the blue blocks in one tray"
        manuscript = (
            "Alpha counts the blue blocks in one tray. "
            "Beta records the red blocks on a second tray. "
            "Later Alpha counts the blue blocks in one tray and those blocks were weighed."
        )
        support = "Later Alpha counts the blue blocks in one tray and those blocks were weighed."
        package = _no_change_package(
            claim_text=claim,
            claim_excerpt=claim,
            evidence=[_evidence("E-C1", support, manuscript, TEST_SHA256)],
            evidence_ids=["E-C1"],
        )
        self.assertEqual(supported_contributions(package, manuscript=manuscript), set())
        self.assertIn("overlaps", no_change_audit(package, manuscript=manuscript)[1][0])
        contained_text = "Alpha counts the blue blocks in one tray and those blocks were weighed."
        contained = _no_change_package(
            claim_text=claim,
            claim_excerpt=claim,
            evidence=[_evidence("E-C1", contained_text, contained_text, TEST_SHA256)],
            evidence_ids=["E-C1"],
        )
        self.assertEqual(supported_contributions(contained, manuscript=contained_text), set())
        adjacent = _no_change_package(
            claim_text=ALPHA,
            claim_excerpt=ALPHA,
            evidence=[_evidence("E-C1", BETA, MANUSCRIPT, TEST_SHA256)],
            evidence_ids=["E-C1"],
        )
        self.assertEqual(supported_contributions(adjacent, manuscript=MANUSCRIPT), {"C1"})

    def test_same_sentence_group_partition_is_not_an_image_split_finding(self):
        text = (
            "Frames from one sample were randomly divided at image level, "
            "and whole specimens were assigned to disjoint partitions."
        )
        with TemporaryDirectory() as tmp:
            package = DeterministicManuscriptAdapter().execute(
                ReviewRequest(project_id="screen", manuscript=make_artifact(), source_text=text),
                Path(tmp),
            ).package
        self.assertEqual([issue.id for issue in package.issues], [])

    def test_old_default_template_exports_a_zero_hit_screen(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "manuscript.txt").write_text(
                "The method achieves 3% on the toy ruler.\n", encoding="utf-8"
            )
            config = root / "review.toml"
            config.write_text(_OLD_DEFAULT_TOML, encoding="utf-8")
            self.assertEqual(main(["run", str(config)]), 0)
            feedback = next((root / ".runs").glob("*/stages/report/revision_feedback.json"))
            self.assertTrue(feedback.is_file())

    def test_extra_budget_still_rejects_a_zero_hit_screen(self):
        package = ReviewPackage(
            project_id="strict-zero",
            manuscript=make_artifact(),
            sources=[SourceRecord(id="S1", kind="manuscript", title="Manuscript", locator="manuscript")],
            evidence=[_evidence("E1", ALPHA, MANUSCRIPT, TEST_SHA256)],
            claims=[
                ReviewClaim(
                    id="screen-scope",
                    kind=ReviewClaimKind.comment,
                    evidence_ids=["E1"],
                    source_ids=["S1"],
                    text=localized("No configured deterministic check matched."),
                    metadata={"assessment": "not_assessed"},
                )
            ],
            ledger_claims=[
                LedgerClaim(id="C1", claim=localized(ALPHA), metadata={"kind": "listed_contribution"})
            ],
        )
        params = ExportGateParams(
            min_issues=1,
            min_claims=1,
            require_ledger=True,
            require_first_read_on_major=True,
            require_quote_on_major=True,
        )
        errors = export_gate_errors(package, params, manuscript=MANUSCRIPT)
        self.assertTrue(any("at least 1 issues" in item for item in errors))


def _evidence(record_id: str, excerpt: str, manuscript: str, sha: str) -> EvidenceRecord:
    start = manuscript.index(excerpt)
    end = start + len(excerpt)
    return EvidenceRecord(
        id=record_id,
        source_id="S1",
        locator=f"manuscript[{start}:{end}]",
        claim=excerpt,
        excerpt=excerpt,
        artifact_sha256=sha,
        anchor=Anchor(
            kind=AnchorKind.text_offset,
            display=f"manuscript[{start}:{end}]",
            artifact_sha256=sha,
            encoding="utf-8",
            start=start,
            end=end,
            excerpt=excerpt,
        ),
    )


def _no_change_package(*, claim_text, claim_excerpt, evidence, evidence_ids, extra_claims=()):
    claim = LedgerClaim(
        id="C1",
        claim=localized(claim_text),
        in_paper_evidence_ids=list(evidence_ids),
        metadata={
            "kind": "listed_contribution",
            "claim_excerpt": claim_excerpt,
            "revision_requested": False,
        },
    )
    note = ReviewClaim(
        id="review-C1",
        kind=ReviewClaimKind.comment,
        text=localized(f"No revision requested for this claim. {claim_text}"),
        evidence_ids=list(evidence_ids),
        source_ids=["S1"],
        metadata={"contribution_id": "C1", "revision_requested": False},
    )
    return ReviewPackage(
        project_id="grounding",
        manuscript=make_artifact(),
        sources=[SourceRecord(id="S1", kind="manuscript", title="Manuscript", locator="manuscript")],
        evidence=list(evidence),
        claims=[note],
        ledger_claims=[claim, *extra_claims],
    )


_OLD_DEFAULT_TOML = """
schema_version = 1

[project]
id = "old-default"
title = "Old default template"
source = "manuscript.txt"
run_root = ".runs"
default_language = "en"
network_policy = "deny"

[[routes]]
id = "M0"
name = "Structured closed-book review"
kind = "deterministic"

[[stages]]
id = "ingest"
type = "ingest"

[[stages]]
id = "ledger"
type = "ledger"
depends_on = ["ingest"]

[[stages]]
id = "review"
type = "execute_review"
depends_on = ["ingest", "ledger"]
[stages.params]
adapter = "autopaperreview.adapters:DeterministicManuscriptAdapter"

[[stages]]
id = "consensus"
type = "consensus"
depends_on = ["review"]

[[stages]]
id = "report"
type = "report"
depends_on = ["consensus"]
[stages.params]
min_issues = 1
require_ledger = true
require_first_read_on_major = true
require_quote_on_major = true
"""
