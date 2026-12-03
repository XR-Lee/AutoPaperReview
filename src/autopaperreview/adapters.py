"""Review-execution adapters.

Fixture and deterministic adapters do not call a model. The OpenAI-compatible
adapter is `autopaperreview.model_exec:OpenAICompatibleAdapter`, selected with
the same `module:attribute` string.
"""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from .awaiting import AwaitingInput
from .hashing import digest_excerpt, sha256_bytes
from .integrity import reporting_is_present
from .ledger import apply_contribution_audits
from .migration import load_review_input, migrate_legacy_package
from .models import (
    Anchor,
    AnchorKind,
    Artifact,
    CommentIntent,
    EvidenceRecord,
    FirstReadNote,
    LocalizedText,
    ReviewClaim,
    ReviewClaimKind,
    ReviewIssue,
    ReviewPackage,
    ReviewRoute,
    SarDimension,
    Severity,
    SourceRecord,
)


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    manuscript: Artifact
    source_text: str = ""
    packets: dict[str, str] = Field(default_factory=dict)
    literature: ReviewPackage | None = None
    ledger: ReviewPackage | None = None
    fixture_path: str | None = None
    routes: list[ReviewRoute] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReviewResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package: ReviewPackage
    raw_artifact_names: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReviewAdapter(Protocol):
    def execute(self, request: ReviewRequest, scratch: Path) -> ReviewResult:
        """Return a schema-valid package. Write raw responses into scratch."""


def digest_packet_text(text: str) -> str:
    """SHA-256 of a prompt packet body. The agent drop must echo these digests."""
    return sha256_bytes(text.encode("utf-8"))


def load_review_adapter(spec: str) -> ReviewAdapter:
    module_name, separator, attribute = spec.partition(":")
    if not separator or not attribute:
        raise ValueError("review adapter must be a module:attribute reference")
    module = importlib.import_module(module_name)
    adapter = getattr(module, attribute)
    if isinstance(adapter, type):
        adapter = adapter()
    if not hasattr(adapter, "execute"):
        raise TypeError(f"review adapter {spec!r} does not provide execute()")
    return adapter


def _merge_literature(package: ReviewPackage, literature: ReviewPackage | None) -> ReviewPackage:
    if literature is None:
        return package
    sources = {item.id: item for item in package.sources}
    evidence = {item.id: item for item in package.evidence}
    queries = {item.id: item for item in package.related_work_queries}
    snapshots = {item.id: item for item in package.retrieved_snapshots}
    for item in literature.sources:
        sources.setdefault(item.id, item)
    for item in literature.evidence:
        evidence.setdefault(item.id, item)
    for item in literature.related_work_queries:
        queries.setdefault(item.id, item)
    for item in literature.retrieved_snapshots:
        snapshots.setdefault(item.id, item)
    return package.model_copy(
        update={
            "sources": list(sources.values()),
            "evidence": list(evidence.values()),
            "related_work_queries": list(queries.values()),
            "retrieved_snapshots": list(snapshots.values()),
        }
    )


def _merge_ledger(package: ReviewPackage, ledger: ReviewPackage | None) -> ReviewPackage:
    if ledger is None:
        return package
    claims = {item.id: item for item in package.ledger_claims}
    for item in ledger.ledger_claims:
        claims.setdefault(item.id, item)
    agenda = {item.id: item for item in package.agenda}
    for item in ledger.agenda:
        agenda.setdefault(item.id, item)
    sources = {item.id: item for item in package.sources}
    evidence = {item.id: item for item in package.evidence}
    for item in ledger.sources:
        sources.setdefault(item.id, item)
    for item in ledger.evidence:
        evidence.setdefault(item.id, item)
    return package.model_copy(
        update={
            "sources": list(sources.values()),
            "evidence": list(evidence.values()),
            "ledger_claims": list(claims.values()),
            "agenda": list(agenda.values()),
            "residual_risks": package.residual_risks or ledger.residual_risks,
        }
    )


class FixtureReviewAdapter:
    """Load a local review JSON fixture. Used by the synthetic example."""

    def execute(self, request: ReviewRequest, scratch: Path) -> ReviewResult:
        if not request.fixture_path:
            raise ValueError("FixtureReviewAdapter requires fixture_path")
        path = Path(request.fixture_path)
        raw_copy = scratch / "raw_review.json"
        raw_copy.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        package = load_review_input(path, manuscript=request.manuscript, project_id=request.project_id)
        if request.routes:
            known = {route.id: route for route in package.routes}
            for route in request.routes:
                known.setdefault(route.id, route)
            package = package.model_copy(update={"routes": list(known.values())})
        package = _merge_literature(package, request.literature)
        package = _merge_ledger(package, request.ledger)
        package = apply_contribution_audits(package)
        return ReviewResult(
            package=package,
            raw_artifact_names=["raw_review.json"],
            metadata={"adapter": "fixture", "packet_count": len(request.packets)},
        )


def _bilingual(english: str, chinese: str) -> LocalizedText:
    return LocalizedText(primary=english, language="en", translations={"zh-Hans": chinese})


def _first_read(
    *,
    paper_said_en: str,
    paper_said_zh: str,
    explanation_en: str,
    explanation_zh: str,
    quote: str | None = None,
    intent: CommentIntent = CommentIntent.issue,
    blocking: bool | None = None,
) -> FirstReadNote:
    return FirstReadNote(
        paper_said=_bilingual(paper_said_en, paper_said_zh),
        explanation=_bilingual(explanation_en, explanation_zh),
        quote=quote,
        intent=intent,
        blocking=blocking,
    )


def _passage_evidence(text: str, excerpt: str, manuscript: Artifact, record_id: str) -> EvidenceRecord:
    start = text.index(excerpt)
    end = start + len(excerpt)
    anchor = Anchor(
        kind=AnchorKind.text_offset,
        display=f"manuscript[{start}:{end}]",
        artifact_sha256=manuscript.sha256,
        encoding="utf-8",
        start=start,
        end=end,
        excerpt=excerpt,
    )
    return EvidenceRecord(
        id=record_id,
        source_id="S1",
        locator=anchor.display,
        claim=excerpt,
        excerpt=excerpt,
        excerpt_hash=digest_excerpt(excerpt),
        artifact_sha256=manuscript.sha256,
        anchor=anchor,
    )


# Conservative English screening rules. Each finding quotes the statement that triggered it.
_SPLIT = re.compile(
    r"\b(?:random(?:ly)? (?:divided|split|partitioned) at (?:the )?image[ -]level|random image[ -]level split)\b",
    re.I,
)
_SHARED_UNIT = re.compile(r"\b(?:one|single|same) (?:specimen|sample|sequence|subject|patient)\b", re.I)
_NON_OBSERVED = re.compile(
    r"\b(?:not|never|no|if|could|would|might|future|propos(?:e|ed)|previous|prior|instead of|rather than|avoid(?:ed)?)\b",
    re.I,
)
_NO_INTERVAL = re.compile(
    r"\b(?:no (?:[^.!?\n]{0,70}, )?confidence intervals?\b[^.!?\n]{0,85}\b(?:reported|provided|given)"
    r"|(?:did not|didn't) (?:report|provide|give) (?:an? |any )?confidence intervals?"
    r"|confidence intervals? (?:was|were) not (?:reported|provided|given))\b",
    re.I,
)
_REAL_PARTITION = re.compile(
    r"disjoint (?:partitions?|groups?|splits?)|group-disjoint"
    r"|(?:specimen|sample|subject|patient|sequence)-level (?:split|holdout|partition)"
    r"|whole (?:specimens?|samples?|subjects?|patients?|sequences?) (?:assigned|held out|separated|isolated)",
    re.I,
)


class DeterministicManuscriptAdapter:
    """Screen explicit manuscript statements locally. Unmatched claims need substantive review."""

    def execute(self, request: ReviewRequest, scratch: Path) -> ReviewResult:
        text = request.source_text
        excerpt = text.strip()[:240]
        if not excerpt:
            raise ValueError("manuscript contains no text to review")
        (scratch / "raw_review.json").write_text(
            '{"adapter":"deterministic-manuscript","model":null}\n',
            encoding="utf-8",
        )
        source = SourceRecord(
            id="S1",
            kind="manuscript",
            title="Manuscript",
            locator="manuscript",
            sha256=request.manuscript.sha256,
        )
        evidence = _passage_evidence(text, excerpt, request.manuscript, "E1")
        records = [evidence]
        issues: list[ReviewIssue] = []
        lowered = text.lower()
        if "replace this file" in lowered or "synthetic manuscript placeholder" in lowered:
            issues.append(
                ReviewIssue(
                    id="I-placeholder",
                    severity=Severity.editorial,
                    category="completeness",
                    title=_bilingual("Placeholder manuscript has not been replaced", "尚未替换占位稿件"),
                    location="manuscript",
                    evidence=_bilingual(
                        "The init template still contains the placeholder manuscript text.",
                        "初始化模板仍包含占位稿件文本。",
                    ),
                    impact=_bilingual("No scientific claim can be evaluated.", "无法评估科学主张。"),
                    required_action=_bilingual(
                        "Replace manuscript.txt with the document to review.",
                        "用待审稿件替换 manuscript.txt。",
                    ),
                    confidence=1.0,
                    route_ids=[route.id for route in request.routes[:1]],
                    source_ids=["S1"],
                    evidence_ids=["E1"],
                    anchor=evidence.anchor,
                    first_read=_first_read(
                        paper_said_en="The current file is still the init placeholder, not a scientific manuscript.",
                        paper_said_zh="当前文件仍是初始化占位稿，还不是一篇科学稿件。",
                        explanation_en="A first-time reader cannot evaluate a claim, method, or result because none have been supplied yet. Replace the placeholder before treating any later finding as a review of the work.",
                        explanation_zh="第一次读稿的人还看不到主张、方法或结果，因为这些内容尚未提供。在把后续意见当成对工作的审稿之前，先替换占位稿。",
                        quote=excerpt,
                        intent=CommentIntent.note,
                        blocking=True,
                    ),
                )
            )
        passages = [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]
        split = next(
            (
                p
                for p in passages
                if (
                    _SPLIT.search(p)
                    and _SHARED_UNIT.search(p)
                    and not _NON_OBSERVED.search(p)
                    and not _REAL_PARTITION.search(p)
                )
            ),
            None,
        )
        interval = next((p for p in passages if _NO_INTERVAL.search(p)), None)
        findings = [
            (
                split,
                "I001",
                "evaluation validity",
                _bilingual("Check independence across the image-level split", "核对图像级划分两侧是否独立"),
                _bilingual(
                    "A first-time reader cannot infer performance on unseen groups from a within-group image split.",
                    "同组图像间的划分不足以推断对未见组的表现。",
                ),
                _bilingual(
                    "Identify the independent unit. Cite a group-disjoint evaluation or restrict the claim to the units tested.",
                    "指出独立单元。引用按组隔离的评估，或将主张限定在已测试的单元内。",
                ),
                _bilingual(
                    "Each generalization claim names the tested unit and cites a split at that unit.",
                    "每项泛化主张都注明测试单元，并引用按该单元划分的评估。",
                ),
            ),
            (
                interval if not reporting_is_present(text, "confidence interval") else None,
                "I002",
                "statistics",
                _bilingual("Clarify uncertainty for the reported estimate", "说明所报估计值的不确定性"),
                _bilingual(
                    "A first-time reader needs the uncertainty of an estimate to interpret its precision.",
                    "读者需要了解估计的不确定性才能判断其精度。",
                ),
                _bilingual(
                    "Report an appropriate uncertainty estimate if available, or state the limit on precision.",
                    "如有适当的不确定性估计，请报告；否则说明精度方面的局限。",
                ),
                _bilingual(
                    "The estimate has an uncertainty measure with its sampling unit, or an explicit qualification of precision.",
                    "估计值附有不确定性度量和采样单元，或明确说明其精度局限。",
                ),
            ),
        ]
        for passage, issue_id, category, title, impact, action, check in findings:
            if passage is None:
                continue
            record = _passage_evidence(text, passage, request.manuscript, f"E-{issue_id}")
            records.append(record)
            observation = _bilingual(
                "The manuscript states the quoted protocol.", "稿件明确写出了所引的实验做法。"
            )
            issues.append(
                ReviewIssue(
                    id=issue_id,
                    severity=Severity.moderate,
                    category=category,
                    title=title,
                    location=record.locator,
                    evidence=observation,
                    impact=impact,
                    required_action=action,
                    completion_check=check,
                    confidence=0.7,
                    route_ids=[r.id for r in request.routes[:1]],
                    source_ids=["S1"],
                    evidence_ids=[record.id],
                    anchor=record.anchor,
                    first_read=FirstReadNote(
                        paper_said=observation,
                        explanation=impact,
                        quote=passage,
                        intent=CommentIntent.question,
                        blocking=False,
                    ),
                )
            )
        comments = (
            []
            if issues
            else [
                ReviewClaim(
                    id="screen-scope",
                    kind=ReviewClaimKind.comment,
                    evidence_ids=[evidence.id],
                    source_ids=["S1"],
                    text=_bilingual(
                        "No configured deterministic check matched. The scientific claims still need review.",
                        "未触发已配置的确定性检查，科学主张仍需评审。",
                    ),
                    metadata={"assessment": "not_assessed"},
                )
            ]
        )
        package = ReviewPackage(
            project_id=request.project_id,
            manuscript=request.manuscript,
            routes=list(request.routes),
            sources=[source],
            evidence=records,
            issues=issues,
            claims=comments,
            metadata={"adapter": "deterministic-manuscript"},
        )
        package = _merge_literature(package, request.literature)
        package = _merge_ledger(package, request.ledger)
        return ReviewResult(
            package=package,
            raw_artifact_names=["raw_review.json"],
            metadata={"adapter": "deterministic-manuscript", "issue_count": len(issues)},
        )


def _packet_sha_map(raw: dict[str, Any]) -> dict[str, str] | None:
    metadata = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
    found = metadata.get("packet_sha256") or raw.get("packet_sha256")
    if not isinstance(found, dict) or not found:
        return None
    return {str(key): str(value) for key, value in found.items()}


def unresolved_drop_excerpts(
    package: ReviewPackage,
    *,
    source_text: str,
    manuscript_sha: str,
    literature: ReviewPackage | None = None,
) -> tuple[int, list[str]]:
    """Count the quoted spans in a drop and list the ones that are not in the sources.

    Evidence excerpts, first-read quotes, and issue anchor excerpts must resolve
    in the manuscript or a retrieved snapshot, with the same matcher the chat
    adapter uses.
    """
    from .model_exec import locate_excerpt

    snapshots = list(literature.retrieved_snapshots) if literature is not None else []
    quoted: list[tuple[str, str]] = []
    for item in package.evidence:
        if item.excerpt and item.excerpt.strip():
            quoted.append((f"evidence {item.id} excerpt", item.excerpt))
    for issue in package.issues:
        if issue.first_read is not None and issue.first_read.quote and issue.first_read.quote.strip():
            quoted.append((f"issue {issue.id} first_read.quote", issue.first_read.quote))
        if issue.anchor is not None and issue.anchor.excerpt and issue.anchor.excerpt.strip():
            quoted.append((f"issue {issue.id} anchor.excerpt", issue.anchor.excerpt))
    unresolved = [
        label
        for label, excerpt in quoted
        if locate_excerpt(excerpt, manuscript=source_text, manuscript_sha=manuscript_sha, snapshots=snapshots)
        is None
    ]
    from .revision_feedback import no_change_audit

    _supported, problems = no_change_audit(package, manuscript=source_text)
    unresolved.extend(problems)
    return len(quoted), unresolved


class AgentJudgmentAdapter:
    """Load a judgment drop written after the prompt packets were read.

    The drop is a legacy review JSON or a canonical ``ReviewPackage``. It must
    echo ``packet_sha256`` for every packet on the request. Any overall score
    in the drop is removed so ``rate`` remains the only place a venue bin is
    assigned. This adapter does not call a model and does not read held-out
    human scores. A missing drop raises ``AwaitingInput`` with the digests to
    echo. With ``verify_excerpts`` on the request metadata, every quoted span
    must resolve in the manuscript or a retrieved snapshot.
    """

    # The drop is written after the prompt packets exist, so validation does not require it.
    waits_for_drop = True

    def execute(self, request: ReviewRequest, scratch: Path) -> ReviewResult:
        scratch.mkdir(parents=True, exist_ok=True)
        if not request.fixture_path:
            raise ValueError("AgentJudgmentAdapter requires fixture_path to point at the judgment drop")
        if not request.packets:
            raise ValueError("AgentJudgmentAdapter requires prompt packets; run the prompt_packet stage first")
        expected = {route_id: digest_packet_text(text) for route_id, text in request.packets.items()}
        path = Path(request.fixture_path)
        if not path.is_file():
            raise AwaitingInput(
                f"judgment drop does not exist yet: {path}",
                request={"kind": "review_judgment", "echo": {"packet_sha256": dict(sorted(expected.items()))}},
            )
        raw_text = path.read_text(encoding="utf-8")
        (scratch / "raw_judgment.json").write_text(raw_text, encoding="utf-8")
        raw = json.loads(raw_text)
        if not isinstance(raw, dict):
            raise ValueError("judgment drop must be a JSON object")
        seen = _packet_sha_map(raw)
        if seen is None:
            missing = ", ".join(sorted(expected))
            raise ValueError(
                "judgment drop is missing packet_sha256 for the prompt packets "
                f"({missing}). Read the packets, then echo their digests."
            )
        mismatched = [route_id for route_id, digest in expected.items() if seen.get(route_id) != digest]
        if mismatched:
            raise ValueError(
                "judgment drop packet_sha256 does not match the current prompt packets: "
                + ", ".join(sorted(mismatched))
            )
        extra = sorted(set(seen) - set(expected))
        if extra:
            raise ValueError("judgment drop names prompt packets that are not in this run: " + ", ".join(extra))
        stripped_overall = bool(raw.get("overall_score"))
        if stripped_overall:
            raw = dict(raw)
            raw.pop("overall_score", None)
        if raw.get("schema_version") == "1.0" and isinstance(raw.get("evidence"), list):
            raw["project_id"] = request.project_id
            raw["manuscript"] = request.manuscript.model_dump(mode="json")
            package = ReviewPackage.model_validate(raw)
        else:
            package = migrate_legacy_package(raw, manuscript=request.manuscript, project_id=request.project_id)
        if package.overall_score is not None:
            package = package.model_copy(update={"overall_score": None})
        present = {score.dimension for score in package.dimension_scores}
        missing_dims = [item.value for item in SarDimension if item not in present]
        if missing_dims:
            raise ValueError(f"judgment drop is missing dimension scores: {missing_dims}")
        excerpt_check: dict[str, Any] | None = None
        if request.metadata.get("verify_excerpts"):
            if not request.source_text:
                excerpt_check = {"status": "skipped", "reason": "the manuscript source is not text"}
            else:
                checked, unresolved = unresolved_drop_excerpts(
                    package,
                    source_text=request.source_text,
                    manuscript_sha=request.manuscript.sha256,
                    literature=request.literature,
                )
                if unresolved:
                    raise ValueError(
                        "judgment drop quotes text that is not in the manuscript or a retrieved snapshot "
                        "(copy each excerpt verbatim): " + "; ".join(unresolved)
                    )
                excerpt_check = {"status": "verified", "checked": checked}
        metadata = dict(package.metadata)
        metadata["judgment"] = {
            "adapter": "agent",
            "packet_sha256": expected,
            "stripped_overall_score": stripped_overall,
        }
        if excerpt_check is not None:
            metadata["judgment"]["excerpt_check"] = excerpt_check
        package = package.model_copy(update={"metadata": metadata, "project_id": request.project_id, "manuscript": request.manuscript})
        if request.routes:
            known = {route.id: route for route in package.routes}
            for route in request.routes:
                known.setdefault(route.id, route)
            package = package.model_copy(update={"routes": list(known.values())})
        package = _merge_literature(package, request.literature)
        package = _merge_ledger(package, request.ledger)
        return ReviewResult(
            package=package,
            raw_artifact_names=["raw_judgment.json"],
            metadata={
                "adapter": "agent",
                "packet_count": len(request.packets),
                "stripped_overall_score": stripped_overall,
                **({"excerpt_check": excerpt_check} if excerpt_check is not None else {}),
            },
        )
