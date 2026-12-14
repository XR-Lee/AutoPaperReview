"""Author-facing projection of one released review. All decisions are manuscript-version specific."""

from .ledger import open_covering_contribution_issues
from .models import AnchorKind, ReviewClaimKind, ReviewDecision, ReviewPackage
from .readability import issue_blocking, issue_intent, issue_quote
from .reporting import sort_issues


def passage_key(text: str) -> str:
    from .model_exec import passage_key as normalized

    return normalized(text)


def names_other_contribution(evidence_id: str, claim_id: str, known_ids: set[str]) -> bool:
    """True when an evidence id names a different known contribution."""
    body = evidence_id
    while body.startswith("model-"):
        body = body[len("model-") :]
    if not body.startswith("E-"):
        return False
    named = body[2:]
    return named != claim_id and named in known_ids


def evidence_ids_for_contribution(
    claim_id: str, evidence_ids: list[str], known_ids: set[str]
) -> list[str]:
    kept: list[str] = []
    for evidence_id in evidence_ids:
        if names_other_contribution(evidence_id, claim_id, known_ids):
            continue
        if evidence_id not in kept:
            kept.append(evidence_id)
    return kept


def no_change_claim_is_grounded(claim) -> bool | None:
    """Whether a no-change ledger claim quotes this manuscript.

    None means the claim is not a no-change judgment. False means it claims no
    revision without a claim_excerpt that is the claim text itself.
    """
    if (claim.metadata or {}).get("revision_requested") is not False:
        return None
    excerpt = (claim.metadata or {}).get("claim_excerpt")
    if not isinstance(excerpt, str) or not excerpt.strip():
        return False
    return passage_key(excerpt) == passage_key(claim.claim.primary)


def _located(excerpt: str, manuscript: str) -> bool:
    return _text_span(excerpt, manuscript) is not None


def _text_span(excerpt: str, manuscript: str) -> tuple[int, int] | None:
    spans = _text_spans(excerpt, manuscript)
    return spans[0] if spans else None


def _text_spans(excerpt: str, manuscript: str) -> list[tuple[int, int]]:
    """Every non-fuzzy occurrence. The first hit is not the only one that can overlap."""
    from .model_exec import faithful_quote_spans

    return faithful_quote_spans(excerpt, manuscript)


def _offset_span(excerpt: str, anchor) -> tuple[int, int] | None:
    from .models import AnchorKind

    if (
        anchor is None
        or anchor.kind != AnchorKind.text_offset
        or anchor.start is None
        or anchor.end is None
        or not anchor.excerpt
        or passage_key(anchor.excerpt) != passage_key(excerpt)
    ):
        return None
    return anchor.start, anchor.end


def _spans_are_independent(left: tuple[int, int], right: tuple[int, int]) -> bool:
    """True when the spans do not contain or overlap each other. Touching edges are independent."""
    return right[1] <= left[0] or left[1] <= right[0]


def _anchor_matches(package: ReviewPackage, record) -> bool:
    anchor = record.anchor
    excerpt = (record.excerpt or "").strip()
    return bool(
        excerpt
        and anchor
        and anchor.kind == AnchorKind.text_offset
        and anchor.excerpt
        and passage_key(anchor.excerpt) == passage_key(excerpt)
        and anchor.artifact_sha256 == package.manuscript.sha256
    )


def no_change_audit(
    package: ReviewPackage, *, manuscript: str | None = None
) -> tuple[set[str], list[str]]:
    """Supported contribution ids and the reasons the other no-change notes fail."""
    supported: set[str] = set()
    problems: list[str] = []
    evidence = {record.id: record for record in package.evidence}
    known = {item.id for item in package.ledger_claims}
    ledger = {item.id: item for item in package.ledger_claims}
    for note in package.claims:
        if note.kind != ReviewClaimKind.comment or note.metadata.get("revision_requested") is not False:
            continue
        target = note.metadata.get("contribution_id")
        label = target if isinstance(target, str) else note.id
        item = ledger.get(target) if isinstance(target, str) else None
        if item is None or item.metadata.get("kind") != "listed_contribution":
            problems.append(f"{label}: no-change judgment does not name a listed contribution")
            continue
        if no_change_claim_is_grounded(item) is not True:
            problems.append(
                f"{item.id}: the claim text must be a claim_excerpt located in this manuscript"
            )
            continue
        claim_text = item.metadata.get("claim_excerpt") or item.claim.primary
        if manuscript is not None and not _located(claim_text, manuscript):
            problems.append(
                f"{item.id}: the claim text must be a claim_excerpt located in this manuscript"
            )
            continue
        foreign = [
            evidence_id
            for evidence_id in note.evidence_ids
            if evidence_id in evidence and names_other_contribution(evidence_id, item.id, known)
        ]
        if foreign:
            problems.append(f"{item.id}: contribution id does not match the source evidence")
            continue
        cited = [
            evidence_id
            for evidence_id in note.evidence_ids
            if evidence_id in item.in_paper_evidence_ids and evidence_id in evidence
        ]
        support = False
        echo = False
        unlocated = False
        overlapped = False
        unverifiable = False
        claim_spans = _text_spans(claim_text, manuscript) if manuscript is not None else []
        claim_span = claim_spans[0] if claim_spans else (
            _offset_span(claim_text, item.anchor) if manuscript is None else None
        )
        for evidence_id in cited:
            record = evidence[evidence_id]
            excerpt = (record.excerpt or "").strip()
            if not excerpt:
                continue
            if passage_key(excerpt) == passage_key(claim_text):
                echo = True
                continue
            if manuscript is not None:
                support_spans = _text_spans(excerpt, manuscript)
                if not support_spans or not claim_spans:
                    unlocated = True
                    continue
                if any(
                    not _spans_are_independent(left, right)
                    for left in claim_spans
                    for right in support_spans
                ):
                    overlapped = True
                    continue
            elif _anchor_matches(package, record):
                support_span = _offset_span(excerpt, record.anchor)
                if (
                    claim_span is not None
                    and support_span is not None
                    and not _spans_are_independent(claim_span, support_span)
                ):
                    overlapped = True
                    continue
                if support_span is None:
                    unverifiable = True
                    continue
            else:
                unverifiable = True
                continue
            support = True
        if overlapped:
            problems.append(
                f"{item.id}: the claim overlaps its own supporting excerpt. Quote the underlying "
                "observation separately."
            )
        elif support:
            supported.add(item.id)
        elif echo:
            problems.append(f"{item.id}: the evidence excerpt is the claim itself")
        elif unverifiable and not unlocated:
            item.metadata["verification"] = "unverified"
            item.metadata["audit"] = "unverified"
            problems.append(f"{item.id}: no verifiable span; kept unverified")
        elif unlocated:
            problems.append(f"{item.id}: the supporting excerpt is not in this manuscript")
        else:
            problems.append(f"{item.id}: a no-change judgment needs a separate supporting excerpt")
    return supported, problems


def supported_contributions(
    package: ReviewPackage, *, manuscript: str | None = None
) -> set[str]:
    """Contributions whose no-change note quotes this manuscript and a different passage."""
    supported, _problems = no_change_audit(package, manuscript=manuscript)
    return supported


def revision_feedback(package: ReviewPackage, *, manuscript: str | None = None) -> dict:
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
    supported = supported_contributions(package, manuscript=manuscript)
    assessments = []
    for item in package.ledger_claims:
        if item.metadata.get("kind") != "listed_contribution":
            continue
        issue_ids = [i.id for i in open_covering_contribution_issues(package, item) if i.id in task_ids]
        status = "needs_review"
        if issue_ids:
            status = "revision_requested"
        elif item.metadata.get("verification") == "unverified":
            status = "unverified"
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
