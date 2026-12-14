"""Rejected and superseded issues stay in the package and do not pass a gate."""

from __future__ import annotations

import unittest

from autopaperreview.export_gate import ExportGateParams, export_gate_errors
from autopaperreview.models import (
    EvidenceRecord,
    ReviewClaim,
    ReviewClaimKind,
    ReviewPackage,
    RouteKind,
    SourceRecord,
)
from autopaperreview.readability import first_read_gate_errors

from tests.support import localized, make_artifact, make_issue


def _package(*issues) -> ReviewPackage:
    return ReviewPackage(project_id="closed-gates", manuscript=make_artifact(), issues=list(issues))


class ClosedDecisionGateTests(unittest.TestCase):
    def test_a_closed_issue_does_not_satisfy_min_issues(self) -> None:
        params = ExportGateParams(
            min_issues=1,
            require_ledger=True,
            require_first_read_on_major=True,
            require_quote_on_major=True,
        )
        note = ReviewClaim(
            id="screen-scope",
            kind=ReviewClaimKind.comment,
            evidence_ids=["E1"],
            source_ids=["S1"],
            text=localized("No configured deterministic check matched."),
            metadata={"assessment": "not_assessed"},
        )
        zero_hit = ReviewPackage(
            project_id="zero-hit",
            manuscript=make_artifact(),
            sources=[SourceRecord(id="S1", kind="manuscript", title="Manuscript", locator="manuscript")],
            evidence=[EvidenceRecord(id="E1", source_id="S1", locator="p. 1", claim="Observed.")],
            claims=[note],
        )
        empty = export_gate_errors(zero_hit, params)
        self.assertFalse(any("at least 1 issues" in item for item in empty))
        closed = export_gate_errors(
            zero_hit.model_copy(update={"issues": [make_issue(decision="rejected")]}), params
        )
        self.assertTrue(any("at least 1 issues" in item for item in closed))
        superseded = export_gate_errors(
            zero_hit.model_copy(update={"issues": [make_issue(decision="superseded")]}), params
        )
        self.assertTrue(any("at least 1 issues" in item for item in superseded))
        open_errors = export_gate_errors(_package(make_issue()), ExportGateParams(min_issues=1))
        self.assertFalse(any("at least 1 issues" in item for item in open_errors))

    def test_a_closed_major_does_not_satisfy_anchor_fatal_or_decision_checks(self) -> None:
        rejected = make_issue(id="I-old", severity="critical", decision="rejected")
        open_issue = make_issue(id="I-open", severity="major", decision_relevant=False)
        params = ExportGateParams(
            require_anchor_on_major=True,
            require_fatal_class_on_critical=True,
            require_decision_relevant_on_major=True,
        )
        closed_only = export_gate_errors(_package(rejected), params)
        self.assertFalse(any("I-old" in item for item in closed_only))
        self.assertFalse(any("decision-relevant" in item for item in closed_only))
        mixed = export_gate_errors(_package(rejected, open_issue), params)
        self.assertTrue(any("I-open" in item for item in mixed))
        self.assertFalse(any("I-old" in item for item in mixed))
        self.assertTrue(any("decision-relevant" in item for item in mixed))

    def test_a_closed_issue_does_not_supply_a_figure_citation_or_a_first_read(self) -> None:
        rejected = make_issue(id="I-fig", location="Figure 1", decision="rejected", severity="major")
        figure_errors = export_gate_errors(_package(rejected), ExportGateParams(min_figure_citations=1))
        self.assertTrue(any("figure/table" in item for item in figure_errors))
        open_issue = make_issue(id="I-table", location="Table 2")
        mixed = export_gate_errors(
            _package(rejected, open_issue), ExportGateParams(min_figure_citations=1)
        )
        self.assertFalse(any("figure/table" in item for item in mixed))
        first_read = first_read_gate_errors(
            _package(rejected), require_first_read_on_major=True, require_quote_on_major=True
        )
        self.assertEqual(first_read, [])
        still_required = first_read_gate_errors(
            _package(make_issue(id="I-open", severity="major")),
            require_first_read_on_major=True,
        )
        self.assertTrue(any("I-open" in item for item in still_required))

    def test_explanation_budget_ignores_a_closed_issue(self) -> None:
        rejected = make_issue(id="I-short", decision="superseded", impact=localized("x"))
        errors = first_read_gate_errors(_package(rejected), min_explanation_chars=40)
        self.assertEqual(errors, [])
        open_issue = make_issue(id="I-open", impact=localized("x"))
        required = first_read_gate_errors(_package(open_issue), min_explanation_chars=40)
        self.assertTrue(any("I-open" in item for item in required))

    def test_evidence_cited_only_by_a_closed_issue_does_not_pass_the_figure_gate(self) -> None:
        figure = "Figure 4 plots the curve for the synthetic tray."
        source = SourceRecord(id="S1", kind="manuscript", title="Manuscript", locator="manuscript")
        record = EvidenceRecord(
            id="E-fig",
            source_id="S1",
            locator="page 4",
            claim="The panel shows the curve.",
            excerpt=figure,
        )
        params = ExportGateParams(min_figure_citations=1)

        def packaged(*issues, claims=()):
            return ReviewPackage(
                project_id="figure-cite",
                manuscript=make_artifact(),
                sources=[source],
                evidence=[record],
                issues=list(issues),
                claims=list(claims),
            )

        closed = make_issue(
            id="I-closed", decision="rejected", evidence_ids=["E-fig"], location="Results"
        )
        superseded = make_issue(
            id="I-old", decision="superseded", evidence_ids=["E-fig"], location="Results"
        )
        for issue in (closed, superseded):
            with self.subTest(decision=issue.decision):
                package = packaged(issue)
                errors = export_gate_errors(package, params)
                self.assertTrue(any("figure/table" in item for item in errors))
                self.assertEqual(package.evidence[0].id, "E-fig")
                visual = export_gate_errors(
                    package,
                    ExportGateParams(require_page_image_on_visual=True),
                    route_kinds=(RouteKind.visual,),
                )
                self.assertFalse(any("Figure 4" in item for item in visual))
                required = export_gate_errors(
                    package,
                    ExportGateParams(require_figures_if_visual_route=True),
                    route_kinds=(RouteKind.visual,),
                )
                self.assertTrue(any("at least 1" in item for item in required))

        open_issue = make_issue(id="I-open", evidence_ids=["E-fig"], location="Results")
        accepted = make_issue(
            id="I-yes", decision="accepted", evidence_ids=["E-fig"], location="Results"
        )
        claim = ReviewClaim(
            id="K1",
            kind=ReviewClaimKind.comment,
            text=localized("The curve is shown."),
            evidence_ids=["E-fig"],
            source_ids=["S1"],
        )
        for package in (
            packaged(closed, open_issue),
            packaged(closed, accepted),
            packaged(closed, claims=(claim,)),
        ):
            errors = export_gate_errors(package, params)
            self.assertFalse(any("figure/table" in item for item in errors))
        shared_visual = export_gate_errors(
            packaged(closed, open_issue),
            ExportGateParams(require_page_image_on_visual=True),
            route_kinds=(RouteKind.visual,),
        )
        self.assertTrue(any("Figure 4" in item for item in shared_visual))
        unreferenced = ReviewPackage(
            project_id="figure-cite",
            manuscript=make_artifact(),
            sources=[source],
            evidence=[record],
        )
        self.assertFalse(
            any("figure/table" in item for item in export_gate_errors(unreferenced, params))
        )
