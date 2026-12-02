"""Author-facing projection of one released review. All decisions are manuscript-version specific."""

from .ledger import covering_contribution_issues
from .models import AnchorKind, ReviewClaimKind, ReviewDecision, ReviewPackage
from .readability import issue_blocking, issue_intent, issue_quote
from .reporting import sort_issues


def supported_contributions(package: ReviewPackage) -> set[str]:
    """Explicit no-change judgments must cite evidence anchored to this manuscript."""
    anchored = {
        record.id
        for record in package.evidence
        if record.anchor
        and record.anchor.kind == AnchorKind.text_offset
        and record.anchor.excerpt
        and record.anchor.artifact_sha256 == package.manuscript.sha256
    }
    ledger = {item.id: item for item in package.ledger_claims}
    supported = set()
    for note in package.claims:
        if note.kind != ReviewClaimKind.comment or note.metadata.get("revision_requested") is not False:
            continue
        target = note.metadata.get("contribution_id")
        item = ledger.get(target) if isinstance(target, str) else None
        if item and anchored.intersection(note.evidence_ids, item.in_paper_evidence_ids):
            supported.add(item.id)
    return supported


def revision_feedback(package: ReviewPackage) -> dict:
    """Expose individual requests and their coverage without inferring document-wide approval."""
    tasks = []
    for issue in sort_issues(package.issues):
        if issue.decision in {ReviewDecision.superseded, ReviewDecision.rejected}:
            continue
        tasks.append(
            {
                "issue_id": issue.id,
                "severity": issue.severity.value,
                "blocking": issue_blocking(issue),
                "intent": issue_intent(issue).value,
                "title": issue.title.primary,
                "location": issue.location,
                "quote": issue_quote(issue, package),
                "evidence_ids": issue.evidence_ids,
                "evidence": issue.evidence.primary,
                "impact": issue.impact.primary,
                "required_action": issue.required_action.primary,
                "completion_check": issue.completion_check.primary if issue.completion_check else None,
            }
        )
    task_ids = {task["issue_id"] for task in tasks}
    supported = supported_contributions(package)
    assessments = []
    for item in package.ledger_claims:
        if item.metadata.get("kind") != "listed_contribution":
            continue
        issue_ids = [i.id for i in covering_contribution_issues(package, item) if i.id in task_ids]
        status = "needs_review"
        if issue_ids:
            status = "revision_requested"
        elif item.id in supported:
            status = "no_revision_requested"
        assessments.append(
            {
                "contribution_id": item.id,
                "claim": item.claim.primary,
                "status": status,
                "issue_ids": issue_ids,
                "evidence_ids": item.in_paper_evidence_ids,
            }
        )
    return {
        "schema_version": 1,
        "project_id": package.project_id,
        "manuscript_sha256": package.manuscript.sha256,
        "tasks": tasks,
        "contributions": assessments,
        "coverage_notes": [
            note.text.primary for note in package.claims if note.metadata.get("assessment") == "not_assessed"
        ],
    }
