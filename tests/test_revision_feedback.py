import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from autopaperreview.adapters import DeterministicManuscriptAdapter, ReviewRequest
from autopaperreview.export_gate import ExportGateParams, export_gate_errors
from autopaperreview.models import LedgerClaim, ReviewPackage
from autopaperreview.revision_feedback import revision_feedback
from tests.support import localized, make_artifact, make_issue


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
