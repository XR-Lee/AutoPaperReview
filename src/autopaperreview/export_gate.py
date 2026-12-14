"""Refuse to export a review package that fails minimum audit budgets."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from .figures import caption_inventory
from .ledger import open_covering_contribution_issues
from .models import CLOSED_REVIEW_DECISIONS, OverallScoreMethod, ReviewIssue, ReviewPackage, RouteKind, Severity
from .readability import first_read_gate_errors, is_major
from .revision_feedback import supported_contributions
from .rubrics import COEFFICIENT_SET, DIMENSION_BANDS
from .visual import finding_matches_caption


class ExportGateParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_issues: int = Field(default=0, ge=0)
    min_claims: int = Field(default=0, ge=0)
    min_anchored_issues: int = Field(default=0, ge=0)
    min_literature_snapshots: int = Field(default=0, ge=0)
    min_novelty_assessments: int = Field(default=0, ge=0)
    require_excerpt_on_snapshots: bool = False
    require_ledger: bool = False
    require_integrity: bool = False
    require_literature_if_literature_route: bool = False
    require_anchor_on_major: bool = False
    min_figure_citations: int = Field(default=0, ge=0)
    require_figures_if_visual_route: bool = False
    require_contribution_coverage: bool = False
    require_first_read_on_major: bool = False
    require_quote_on_major: bool = False
    min_explanation_chars: int = Field(default=0, ge=0)
    require_rubric_bands: bool = False
    require_rating: bool = False
    require_fatal_class_on_critical: bool = False
    require_decision_relevant_on_major: bool = False
    require_page_image_on_visual: bool = False
    require_related_work_confirmation: bool = False


def _is_major(issue: ReviewIssue) -> bool:
    return is_major(issue)


def _uncovered_contributions(package: ReviewPackage, *, manuscript: str | None = None) -> list[str]:
    listed = [
        item for item in package.ledger_claims if item.metadata.get("kind") == "listed_contribution"
    ]
    if not listed:
        return []
    reviewed = supported_contributions(package, manuscript=manuscript)
    return [
        item.id for item in listed
        if item.id not in reviewed and not open_covering_contribution_issues(package, item)
    ]


def _historical_default_allows_zero_hits(package: ReviewPackage, params: ExportGateParams) -> bool:
    """The pre-upgrade default template set min_issues=1 because screening always emitted I-open.

    A zero-hit screen now records an abstention claim and no issues. Only that historical
    default, with no tighter budget, treats the abstention as satisfying min_issues.
    """
    if params.min_issues != 1 or package.issues:
        return False
    if not (
        params.require_ledger
        and params.require_first_read_on_major
        and params.require_quote_on_major
    ):
        return False
    if any(
        (
            params.min_claims,
            params.min_anchored_issues,
            params.min_literature_snapshots,
            params.min_novelty_assessments,
            params.require_excerpt_on_snapshots,
            params.require_literature_if_literature_route,
            params.require_anchor_on_major,
            params.min_figure_citations,
            params.require_figures_if_visual_route,
            params.require_contribution_coverage,
            params.require_rubric_bands,
            params.require_rating,
            params.require_fatal_class_on_critical,
            params.require_decision_relevant_on_major,
            params.require_page_image_on_visual,
            params.require_related_work_confirmation,
            params.min_explanation_chars,
        )
    ):
        return False
    return any(note.metadata.get("assessment") == "not_assessed" for note in package.claims)


def _gating_issues(package: ReviewPackage) -> list[ReviewIssue]:
    """Issues that still count. Rejected and superseded records do not."""
    return [issue for issue in package.issues if issue.decision not in CLOSED_REVIEW_DECISIONS]


def _live_evidence_ids(package: ReviewPackage) -> set[str]:
    """Evidence cited by an open or accepted issue, or by any record that is not a closed issue."""
    live: set[str] = set()
    for issue in _gating_issues(package):
        live.update(issue.evidence_ids)
    for claim in package.claims:
        live.update(claim.evidence_ids)
    for item in package.ledger_claims:
        live.update(item.in_paper_evidence_ids)
    for score in package.dimension_scores:
        live.update(score.evidence_ids)
    if package.overall_score is not None:
        live.update(package.overall_score.evidence_ids)
    for item in package.venue_conclusions:
        live.update(item.evidence_ids)
    for item in package.integrity_records:
        live.update(item.evidence_ids)
    for item in package.novelty_assessments:
        live.update(item.evidence_ids)
    for item in package.visual_findings:
        live.update(item.evidence_ids)
    for item in package.cap_exemptions:
        live.update(item.decision_basis_evidence_ids)
    return live


def _closed_only_evidence_ids(package: ReviewPackage) -> set[str]:
    """Evidence cited by a rejected or superseded issue and by nothing still in force.

    The record stays in the package. It does not count as a figure citation and
    does not by itself trigger a visual-finding requirement. Evidence shared with
    an open issue, an accepted issue, or another live record still counts.
    """
    closed: set[str] = set()
    for issue in package.issues:
        if issue.decision in CLOSED_REVIEW_DECISIONS:
            closed.update(issue.evidence_ids)
    return closed - _live_evidence_ids(package)


def _cited_figures(package: ReviewPackage) -> set[str]:
    parts: list[str] = []
    for issue in _gating_issues(package):
        parts.append(issue.location)
        parts.append(issue.evidence.primary)
        if issue.anchor is not None:
            parts.append(issue.anchor.display)
    ignored = _closed_only_evidence_ids(package)
    for record in package.evidence:
        if record.id in ignored:
            continue
        parts.append(record.locator)
        parts.append(record.claim)
        if record.excerpt:
            parts.append(record.excerpt)
    return set(caption_inventory("\n".join(parts)))


def export_gate_errors(
    package: ReviewPackage,
    params: ExportGateParams,
    *,
    route_kinds: Sequence[RouteKind] = (),
    manuscript: str | None = None,
) -> list[str]:
    errors: list[str] = []
    gating = _gating_issues(package)
    min_issues = 0 if _historical_default_allows_zero_hits(package, params) else params.min_issues
    if len(gating) < min_issues:
        errors.append(f"export gate requires at least {params.min_issues} issues")
    if len(package.claims) < params.min_claims:
        errors.append(f"export gate requires at least {params.min_claims} claims")
    anchored = sum(1 for issue in gating if issue.anchor is not None)
    if anchored < params.min_anchored_issues:
        errors.append(f"export gate requires at least {params.min_anchored_issues} anchored issues")
    if len(package.retrieved_snapshots) < params.min_literature_snapshots:
        errors.append(
            f"export gate requires at least {params.min_literature_snapshots} retrieved snapshots"
        )
    if len(package.novelty_assessments) < params.min_novelty_assessments:
        errors.append(
            f"export gate requires at least {params.min_novelty_assessments} novelty assessments"
        )
    if params.require_excerpt_on_snapshots:
        missing = [item.id for item in package.retrieved_snapshots if not (item.excerpt and item.excerpt.strip())]
        if missing:
            errors.append(f"export gate requires snapshot excerpts; missing: {missing}")
    if params.require_ledger and not package.ledger_claims:
        errors.append("export gate requires a claim-evidence-risk ledger")
    if params.require_integrity and not package.integrity_records:
        errors.append("export gate requires integrity records")
    if params.require_literature_if_literature_route:
        has_literature_route = RouteKind.literature in route_kinds or any(
            route.kind == RouteKind.literature for route in package.routes
        )
        if has_literature_route and not package.retrieved_snapshots:
            errors.append("export gate requires snapshots when a literature route is declared")
    if params.require_anchor_on_major:
        missing = [issue.id for issue in gating if _is_major(issue) and issue.anchor is None]
        if missing:
            errors.append(f"export gate requires anchors on major/critical issues; missing: {missing}")
    cited_figures = _cited_figures(package)
    required_figures = params.min_figure_citations
    if params.require_figures_if_visual_route and RouteKind.visual in route_kinds:
        required_figures = max(required_figures, 1)
    if len(cited_figures) < required_figures:
        errors.append(
            f"export gate requires at least {required_figures} distinct figure/table citations; "
            f"found {sorted(cited_figures) or 'none'}"
        )
    if params.require_contribution_coverage:
        missing_contrib = _uncovered_contributions(package, manuscript=manuscript)
        if missing_contrib:
            errors.append(
                "export gate requires an issue or evidence-backed assessment for each listed contribution; "
                f"missing: {missing_contrib}"
            )
    if params.require_rubric_bands:
        for score in package.dimension_scores:
            if not score.clause_id:
                errors.append(f"export gate requires a rubric clause on {score.dimension.value}")
            elif float(score.score) not in DIMENSION_BANDS:
                errors.append(f"export gate requires an anchored band on {score.dimension.value}")
    if params.require_rating:
        score = package.overall_score
        if (
            score is None
            or score.method != OverallScoreMethod.declared_formula
            or score.coefficient_set != COEFFICIENT_SET
        ):
            errors.append(f"export gate requires declared formula {COEFFICIENT_SET}")
    if params.require_fatal_class_on_critical:
        missing = [
            issue.id
            for issue in gating
            if issue.severity == Severity.critical and issue.fatal_class is None
        ]
        if missing:
            errors.append(f"export gate requires fatal_class on critical issues; missing: {missing}")
    if params.require_decision_relevant_on_major:
        majors = [issue for issue in gating if issue.severity in {Severity.critical, Severity.major}]
        if majors and not any(issue.decision_relevant for issue in gating):
            errors.append("export gate requires a decision-relevant issue when a major or critical issue exists")
    if params.require_page_image_on_visual and RouteKind.visual in route_kinds:
        cited = _cited_figures(package)
        covered = {item.figure_id for item in package.visual_findings if item.figure_id}
        missing = sorted(cited - covered)
        if missing:
            errors.append(
                "export gate requires a page-image visual finding for each cited figure; "
                f"missing: {missing}"
            )
        paraphrases = [item.id for item in package.visual_findings if finding_matches_caption(item)]
        if paraphrases:
            errors.append(f"export gate rejects caption paraphrases: {paraphrases}")
        unhashed = [item.id for item in package.visual_findings if not item.page_image_sha256]
        if unhashed:
            errors.append(f"export gate requires page image hashes; missing: {unhashed}")
    if params.require_related_work_confirmation:
        related = package.metadata.get("related_work")
        if isinstance(related, dict) and related.get("confirmation") == "awaiting_confirmation":
            errors.append(
                "export gate requires related-work confirmation; status is awaiting_confirmation"
            )
    errors.extend(
        first_read_gate_errors(
            package,
            require_first_read_on_major=params.require_first_read_on_major,
            require_quote_on_major=params.require_quote_on_major,
            min_explanation_chars=params.min_explanation_chars,
        )
    )
    if not package.issues and not package.claims and (
        params.min_issues or params.min_claims or params.require_ledger
    ):
        errors.append("export gate refuses an empty review package")
    return errors
