"""Deterministic JSON and Markdown report rendering."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from .i18n import ensure_package_languages, normalize_languages, require_language
from .models import (
    DimensionScore,
    IntegrityRecord,
    LedgerClaim,
    LocalizedText,
    NoveltyAssessment,
    OverallScoreMethod,
    ReviewClaimKind,
    ReviewIssue,
    ReviewPackage,
    Severity,
    VenueKind,
)
from .readability import (
    dimension_label,
    how_to_read,
    intent_heading,
    issue_quote,
)
from .related_work import render_related_work_section
from .status_notes import ClassifiedNote, StatusNote, classify_status_note


SEVERITY_ORDER = {
    Severity.critical: 0,
    Severity.major: 1,
    Severity.moderate: 2,
    Severity.minor: 3,
    Severity.editorial: 4,
}

CLAIM_SECTION = {
    ReviewClaimKind.summary: "Summary",
    ReviewClaimKind.strength: "Strengths",
    ReviewClaimKind.weakness: "Weaknesses",
    ReviewClaimKind.question: "Questions",
    ReviewClaimKind.comment: "Detailed Comments",
}

SECTION_ZH = {
    "How to Read This Review": "如何阅读本审稿",
    "Summary": "摘要",
    "Recommendation": "审稿建议",
    "Dimension Scores": "维度评分",
    "Venue Conclusions": "会议与期刊结论",
    "Conferences": "会议",
    "Journals": "期刊",
    "Overall Assessment": "总体评价",
    "Strengths": "优点",
    "Weaknesses": "不足",
    "Questions": "问题",
    "Detailed Comments": "详细评论",
    "Related-Work Queries": "相关工作查询",
    "Retrieved Sources": "检索到的来源",
    "Evidence Index": "证据索引",
    "Acceptance Gate": "接受条件",
    "Claim Ledger": "主张台账",
    "Listed Contributions": "作者贡献逐条",
    "Investigation Agenda": "核查议程",
    "Integrity": "完整性核验",
    "Novelty": "新颖性",
    "Related Work": "相关工作",
    "Evidence Catalog": "证据目录",
    "Appendix": "附录",
    "Format and Visual Checks": "版式与视觉检查",
}

SEVERITY_ZH = {
    Severity.critical: "严重问题",
    Severity.major: "主要问题",
    Severity.moderate: "中等问题",
    Severity.minor: "次要问题",
    Severity.editorial: "编辑问题",
}

NO_OVERALL_EN = (
    "No overall score is assigned. Each of the seven dimensions is scored 1–10; "
    "conclusions are venue-specific and are not a fitted conference mapping."
)
NO_OVERALL_ZH = (
    "未给出总体分数。七个维度各自按 1–10 打分；结论按会议或期刊分别给出，不是拟合的总分映射。"
)

_VISUAL_STATUS = {
    "unchecked": ("unchecked", "未检查"),
    "format_only": ("format only", "仅版式"),
    "checked": ("checked", "已检查"),
}


def _fusion_rank_note(meta: dict[str, object], language: str, rank_value: float, scale_max: float) -> str:
    """One sentence on the shipped rank. The bin sentence stays with the decision."""
    variant = str(meta.get("fusion_variant") or "")
    if language == "zh-Hans":
        if variant == "forecast-k1":
            return (
                f" 排序分 {rank_value:.2f}"
                "（模拟三人审稿组各自对官方评分给出概率，取期望评分后的 1–10 均值）。档位来自 1–6 决定分。"
            )
        if variant in {"rebuttal-k2", "rebuttal"}:
            return (
                f" 排序分 {rank_value:.2f}"
                "（模拟三人审稿组经作者回应与讨论后所持官方评分的 1–10 均值）。档位来自 1–6 决定分。"
            )
        if variant in {"matched-k2", "matched"}:
            return (
                f" 排序分 {rank_value:.2f}"
                "（按主题匹配的模拟四人审稿组读正文后所给官方评分的 1–10 均值）。档位来自 1–6 决定分。"
            )
        if variant in {"panel-k2", "panel"}:
            return (
                f" 排序分 {rank_value:.2f}"
                "（模拟四人审稿组所给官方评分的 1–10 均值）。档位来自 1–6 决定分。"
            )
        if variant in {"expert-k2", "expert"}:
            return (
                f" 排序分 {rank_value:.2f}"
                "（领域专家阅读的 1–10 会场均分估计的均值）。档位来自 1–6 决定分。"
            )
        if variant == "audited-k1":
            return (
                f" 排序分 {rank_value:.2f}"
                "（经核验审查后的 1–10 会场均分估计）。档位来自 1–6 决定分。"
            )
        if variant == "mean-k3":
            return (
                f" 排序分 {rank_value:.2f}"
                "（三次会场均分估计的 1–10 均值）。档位来自 1–6 决定分。"
            )
        if variant == "isolate-k1":
            return (
                f" 排序分 {rank_value:.2f}"
                "（两极对照的 1–10 均值）。档位来自 1–6 决定分。"
            )
        if variant == "place":
            return (
                f" 排序分 {rank_value:.2f}"
                "（合成参照的 1–10 落点）。档位来自 1–6 决定分。"
            )
        if scale_max > 6:
            return f" 排序分 {rank_value:.2f}（1–10 会场均分估计）。档位来自 1–6 决定分。"
        return f" 排序分 {rank_value:.2f}（1–6 决定分，不是 1–10）。"
    if variant == "forecast-k1":
        return (
            f" Rank score {rank_value:.2f} on a 1–10 scale, the mean expected official rating of a "
            "simulated panel of three typical reviewers, each giving a probability over the official "
            "ratings. The bin comes from the 1–6 decision."
        )
    if variant in {"rebuttal-k2", "rebuttal"}:
        return (
            f" Rank score {rank_value:.2f} on a 1–10 scale, the mean official rating a simulated "
            "panel of three typical reviewers holds at the end of the discussion period, after the "
            "authors' response. The bin comes from the 1–6 decision."
        )
    if variant in {"matched-k2", "matched"}:
        return (
            f" Rank score {rank_value:.2f} on a 1–10 scale, the mean official rating submitted by a "
            "simulated topic-matched panel of four typical reviewers reading the main text. The bin "
            "comes from the 1–6 decision."
        )
    if variant in {"panel-k2", "panel"}:
        return (
            f" Rank score {rank_value:.2f} on a 1–10 scale, the mean official rating submitted by a "
            "simulated panel of four typical reviewers. The bin comes from the 1–6 decision."
        )
    if variant in {"expert-k2", "expert"}:
        return (
            f" Rank score {rank_value:.2f} on a 1–10 scale, the mean of expert-read venue-mean "
            "estimates made with the paper's field context. The bin comes from the 1–6 decision."
        )
    if variant == "audited-k1":
        return (
            f" Rank score {rank_value:.2f} on a 1–10 scale, a venue-mean estimate made after a "
            "verified audit. The bin comes from the 1–6 decision."
        )
    if variant == "mean-k3":
        return (
            f" Rank score {rank_value:.2f} on a 1–10 scale, the mean of three venue-mean samples. "
            "The bin comes from the 1–6 decision."
        )
    if variant == "isolate-k1":
        return (
            f" Rank score {rank_value:.2f} on a 1–10 scale from two isolated reference comparisons. "
            "The bin comes from the 1–6 decision."
        )
    if variant == "place":
        return (
            f" Rank score {rank_value:.2f} on a 1–10 ladder placement. "
            "The bin comes from the 1–6 decision."
        )
    if scale_max > 6:
        return (
            f" Rank score {rank_value:.2f} on a 1–10 venue-mean scale. "
            "The bin comes from the 1–6 decision."
        )
    return f" Rank score {rank_value:.2f} on a 1–6 decision scale."


def _modality_line(package: ReviewPackage, language: str) -> str | None:
    """A text-only run says the score was not a figure inspection. Other runs add no line."""
    if package.metadata.get("modality") != "text":
        return None
    if language == "zh-Hans":
        return "- 审稿模态：`text`。未提供图，不要把分数读成看图结论。"
    return "- Review modality: `text`. Figures were not shown; do not read a score as a figure inspection."


def _rating_lines(package: ReviewPackage, language: str) -> list[str]:
    score = package.overall_score
    modality = _modality_line(package, language)
    if (
        score is None
        or score.method != OverallScoreMethod.declared_formula
        or not score.coefficient_set
    ):
        lines = [NO_OVERALL_ZH if language == "zh-Hans" else NO_OVERALL_EN]
        if modality:
            lines.append(modality)
        return lines
    from .rating import binding_term

    meta = score.metadata or {}
    cap_ids = meta.get("cap_ids") or []
    exemption_ids = meta.get("exemption_ids") or []
    status_key = str(meta.get("visual_status") or "unchecked")
    status = _VISUAL_STATUS.get(status_key, (status_key, status_key))
    status_label = status[1] if language == "zh-Hans" else status[0]
    none = "无" if language == "zh-Hans" else "none"
    bin_value = meta.get("venue_bin", score.value)
    # Fusion packages with no dimension bands store 0.0 placeholders. Hide them.
    show_dimensions = bool(meta.get("bands_after_ceiling"))
    binding = binding_term(meta) if show_dimensions else None
    rank_note = ""
    if score.coefficient_set == "apr-fusion-v1":
        rank_value = float(meta.get("rank_score", score.value))
        rank_note = _fusion_rank_note(meta, language, rank_value, float(score.scale_max))
    if language == "zh-Hans":
        lines = [
            f"已声明评分 `{score.coefficient_set}`：ICLR 档 **{float(bin_value):.0f}**。"
            f"这不是拟合回归。{rank_note}",
        ]
        if show_dimensions:
            lines.extend([
                f"- 加权平均：{meta.get('weighted')}",
                f"- 门控 min(主张, 可靠性)：{meta.get('gate')}",
                f"- 原始分：{meta.get('raw')}",
                f"- 决定项：{binding}",
            ])
        lines.extend([
            f"- 上限：{', '.join(cap_ids) if cap_ids else none}",
            f"- 豁免：{', '.join(exemption_ids) if exemption_ids else none}",
            f"- 视觉状态：{status_label}",
            f"- 信心：{meta.get('confidence')}",
        ])
    else:
        lines = [
            f"Declared rating `{score.coefficient_set}`: ICLR bin **{float(bin_value):.0f}**. "
            f"This is not a fitted regression.{rank_note}",
        ]
        if show_dimensions:
            lines.extend([
                f"- Weighted mean: {meta.get('weighted')}",
                f"- Gate min(claims, soundness): {meta.get('gate')}",
                f"- Raw score: {meta.get('raw')}",
                f"- Binding: {binding}",
            ])
        lines.extend([
            f"- Caps: {', '.join(cap_ids) if cap_ids else none}",
            f"- Exemptions: {', '.join(exemption_ids) if exemption_ids else none}",
            f"- Visual status: {status_label}",
            f"- Confidence: {meta.get('confidence')}",
        ])
    if modality:
        lines.append(modality)
    return lines


def sort_issues(issues: list[ReviewIssue]) -> list[ReviewIssue]:
    return sorted(issues, key=lambda issue: (SEVERITY_ORDER[issue.severity], issue.id))


def record_anchor(record_id: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", record_id).strip("-").lower()
    return f"record-{slug}"


def _linked_ids(record_ids: list[str], *, empty: str = "none") -> str:
    if not record_ids:
        return empty
    return ", ".join(f"[{item}](#{record_anchor(item)})" for item in record_ids)


def _evidence_suffix(evidence_ids: list[str]) -> str:
    if not evidence_ids:
        return ""
    return " [" + _linked_ids(evidence_ids) + "]"


def _evidence_index_lines(package: ReviewPackage) -> list[str]:
    if not package.evidence:
        return []
    lines = []
    for item in sorted(package.evidence, key=lambda record: record.id):
        excerpt = (item.excerpt or "").strip()
        detail = excerpt or item.claim
        if excerpt and excerpt != item.claim:
            detail = f"{item.claim} — {excerpt}"
        lines.append(
            f'- <a id="{record_anchor(item.id)}"></a>`{item.id}` '
            f"({item.source_id}; {item.locator}) {detail}"
        )
    return lines


def _issue_location(issue: ReviewIssue) -> str:
    if issue.anchor is not None:
        return f"{issue.anchor.display} ({issue.anchor.kind.value})"
    return issue.location


_ID_NUM = re.compile(r"^([A-Za-z]+[-]?)(\d+)$")


def _quoted_passage(issue: ReviewIssue, package: ReviewPackage) -> str | None:
    return issue_quote(issue, package)


def _render_how_to_read(languages: Sequence[str]) -> list[str]:
    lines = [_heading("How to Read This Review", languages), ""]
    if len(languages) == 1:
        lines.extend([how_to_read(languages[0]), ""])
        return lines
    lines.extend(
        _language_blocks(
            languages,
            {language: [how_to_read(language)] for language in languages},
        )
    )
    return lines


def _after_ceiling(package: ReviewPackage, score: DimensionScore) -> float | None:
    overall = package.overall_score
    if overall is None:
        return None
    bands = overall.metadata.get("bands_after_ceiling")
    if not isinstance(bands, dict):
        return None
    value = bands.get(score.dimension.value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _dimension_numbers(package: ReviewPackage, score: DimensionScore) -> str:
    """Assigned score and clause beside the post-ceiling band, when rating has run."""
    clause = f" `{score.clause_id}`" if score.clause_id else ""
    assigned = f"{score.score:.1f}/10{clause}"
    after = _after_ceiling(package, score)
    if after is None:
        return assigned
    return f"assigned {assigned}; after ceiling {after:.1f}/10"


def _quote_block(quote: str, *, bilingual: bool) -> list[str]:
    collapsed = re.sub(r"\s+", " ", quote).strip()
    label = "**Quoted passage / 原文摘录.**" if bilingual else "**Quoted passage.**"
    return [label, "", f"> {collapsed}", ""]


def _render_first_read_mono(
    issue: ReviewIssue, package: ReviewPackage, language: str
) -> list[str]:
    lines: list[str] = []
    quote = _quoted_passage(issue, package)
    heading = intent_heading(issue, language)
    lines.append(f"- **Kind:** {heading}")
    if issue.first_read is not None:
        lines.append("")
        lines.append(f"**What the paper said.** {issue.first_read.paper_said.resolve(language)}")
        lines.append("")
        if quote:
            lines.extend(_quote_block(quote, bilingual=False))
        lines.append(f"**Why this matters.** {issue.first_read.explanation.resolve(language)}")
        lines.append("")
    elif quote:
        lines.append("")
        lines.extend(_quote_block(quote, bilingual=False))
    return lines


def _render_first_read_bilingual(
    issue: ReviewIssue, package: ReviewPackage, languages: Sequence[str]
) -> list[str]:
    lines: list[str] = []
    quote = _quoted_passage(issue, package)
    kinds = " / ".join(intent_heading(issue, language) for language in languages)
    lines.append(f"- **Kind:** {kinds}")
    lines.append("")
    if issue.first_read is not None:
        lines.append("**What the paper said / 论文写了什么.**")
        lines.extend(
            _prose_items(
                issue.first_read.paper_said,
                languages,
                field=f"{issue.id}.first_read.paper_said",
            )
        )
        lines.append("")
        if quote:
            lines.extend(_quote_block(quote, bilingual=True))
        lines.append("**Why this matters / 为何重要.**")
        lines.extend(
            _prose_items(
                issue.first_read.explanation,
                languages,
                field=f"{issue.id}.first_read.explanation",
            )
        )
        lines.append("")
    elif quote:
        lines.extend(_quote_block(quote, bilingual=True))
    return lines


def _render_evidence_catalog(package: ReviewPackage) -> list[str]:
    if not package.evidence:
        return []
    lines = ["## Evidence Catalog", ""]
    for item in package.evidence:
        excerpt = (item.excerpt or "").strip()
        lines.append(f"- `{item.id}` {item.locator}: {item.claim}")
        if excerpt:
            lines.append(f"  Quote: {excerpt}")
    lines.append("")
    return lines


def _compact_ids(ids: Sequence[str]) -> str:
    cleaned = list(dict.fromkeys(item for item in ids if item))
    if len(cleaned) <= 2:
        return ", ".join(cleaned)
    matches = [_ID_NUM.match(item) for item in cleaned]
    if all(matches) and len({item.group(1) for item in matches if item}) == 1:
        nums = [int(item.group(2)) for item in matches if item]
        if nums == list(range(nums[0], nums[0] + len(nums))):
            prefix = matches[0].group(1) if matches[0] else ""
            return f"{prefix}{nums[0]}–{prefix}{nums[-1]}"
    return ", ".join(cleaned)


def _unverified_contribution_warning(package: ReviewPackage, languages: Sequence[str]) -> list[str]:
    """Visible notice for contribution excerpts that never matched the manuscript."""
    ids = [
        claim.id
        for claim in package.ledger_claims
        if claim.metadata.get("kind") == "listed_contribution"
        and claim.metadata.get("verification") == "unverified"
    ]
    if not ids:
        return []
    listed = ", ".join(f"`{item}`" for item in ids)
    if list(languages) == ["zh-Hans"]:
        text = (
            f"警告：贡献 {listed} 的摘录在稿件中未找到。"
            "这些条目保留为未核验记录，不作为已核验发现。"
        )
    elif len(languages) == 1:
        text = (
            f"Warning: contribution excerpts for {listed} were not found in the manuscript. "
            "They remain in this package as unverified and are not verified findings."
        )
    else:
        text = (
            f"Warning: contribution excerpts for {listed} were not found in the manuscript "
            "and remain unverified. "
            f"警告：贡献 {listed} 的摘录在稿件中未找到，保留为未核验记录。"
        )
    return [text, ""]


def _legend_line(status: StatusNote, languages: Sequence[str], params: str | None = None) -> str:
    extra = f" ({params})" if params else ""
    if len(languages) == 1:
        language = languages[0]
        badge = status.badge_zh if language == "zh-Hans" else status.code
        legend = status.legend_zh if language == "zh-Hans" else status.legend_en
        return f"**{badge}**{extra} — {legend}"
    return (
        f"**{status.code}** {status.badge_zh}{extra} — "
        f"{status.legend_en} / {status.legend_zh}"
    )


def _classify_note(text: LocalizedText | None, metadata: dict) -> ClassifiedNote:
    primary = text.primary if text else ""
    return classify_status_note(primary, metadata)


def _language_item(indent: str, language: str, value: str, suffix: str = "") -> str:
    """One ``- **lang:** value`` list item. Later lines and paragraphs of a multi-paragraph
    value are indented under the item, so they stay part of it."""
    first, *rest = (value + suffix).split("\n")
    pad = indent + "  "
    return "\n".join([f"{indent}- **{language}:** {first}", *((pad + line) if line.strip() else "" for line in rest)])


def _prose_note_lines(text: LocalizedText, languages: Sequence[str], *, indent: str = "  ") -> list[str]:
    if len(languages) == 1:
        return [f"{indent}- {text.resolve(languages[0])}"]
    return [_language_item(indent, language, text.resolve(language)) for language in languages]


def _ordered_groups(items: Sequence, key_fn):
    groups: list[tuple[object, list]] = []
    index: dict[object, int] = {}
    for item in items:
        key = key_fn(item)
        if key not in index:
            index[key] = len(groups)
            groups.append((key, []))
        groups[index[key]][1].append(item)
    return groups


def _render_ledger_records(
    records: Sequence[LedgerClaim],
    languages: Sequence[str],
    *,
    quote_once: bool,
) -> list[str]:
    lines: list[str] = []
    classified = [_classify_note(item.risk, item.metadata) for item in records]
    status_keys = {
        (item.status.code, item.params)
        for item in classified
        if item.status is not None
    }
    shared = all(item.status is not None for item in classified) and len(status_keys) == 1
    if shared and records:
        first = classified[0]
        assert first.status is not None
        lines.append(f"- {_legend_line(first.status, languages, first.params)}")
        for item in records:
            if quote_once:
                claim = item.claim.primary
                lines.append(f"- `{item.id}` {claim}{_evidence_suffix(item.in_paper_evidence_ids)}")
            elif len(languages) == 1:
                lines.append(
                    f"- `{item.id}` {item.claim.resolve(languages[0])}"
                    f"{_evidence_suffix(item.in_paper_evidence_ids)}"
                )
            else:
                lines.append(f"- `{item.id}`{_evidence_suffix(item.in_paper_evidence_ids)}")
                for language in languages:
                    lines.append(_language_item("  ", language, item.claim.resolve(language)))
        return lines
    for item, note in zip(records, classified):
        if quote_once:
            lines.append(
                f"- `{item.id}` {item.claim.primary}{_evidence_suffix(item.in_paper_evidence_ids)}"
            )
        elif len(languages) == 1:
            lines.append(
                f"- `{item.id}` {item.claim.resolve(languages[0])}"
                f"{_evidence_suffix(item.in_paper_evidence_ids)}"
            )
        else:
            lines.append(f"- `{item.id}`{_evidence_suffix(item.in_paper_evidence_ids)}")
            for language in languages:
                lines.append(_language_item("  ", language, item.claim.resolve(language)))
        if note.status is not None:
            lines.append(f"  - {_legend_line(note.status, languages, note.params)}")
        elif item.risk:
            if quote_once or len(languages) > 1:
                lines.extend(_prose_note_lines(item.risk, languages, indent="  "))
            else:
                lines.append(f"  - Risk: {item.risk.resolve(languages[0])}")
    return lines


def _integrity_group_key(item: IntegrityRecord) -> tuple:
    note = _classify_note(item.notes, item.metadata)
    if note.status is not None:
        return ("status", item.kind.value, item.verdict.value, note.status.code, note.params or "")
    primary = item.notes.primary if item.notes else ""
    return ("prose", item.kind.value, item.verdict.value, primary)


def _render_integrity_records(records: Sequence[IntegrityRecord], languages: Sequence[str]) -> list[str]:
    lines: list[str] = []
    for key, items in _ordered_groups(records, _integrity_group_key):
        kind, = (key[1],)
        verdict = key[2]
        if key[0] == "status":
            status = classify_status_note(None, {"note_code": key[3]}).status
            assert status is not None
            params = key[4] or None
            lines.append(
                f"- {_legend_line(status, languages, params)} · `{kind}` {verdict}"
            )
            for item in items:
                lines.append(f"  - `{item.id}` {item.subject}")
            continue
        if len(items) == 1:
            item = items[0]
            lines.append(
                f"- `{item.id}` {item.kind.value}: {item.verdict.value} — {item.subject}"
            )
            if item.notes:
                if len(languages) == 1:
                    lines.append(f"  - {item.notes.resolve(languages[0])}")
                else:
                    lines.extend(_prose_note_lines(item.notes, languages, indent="  "))
            continue
        lines.append(f"- `{kind}` {verdict}")
        if items[0].notes:
            if len(languages) == 1:
                lines.append(f"  - {items[0].notes.resolve(languages[0])}")
            else:
                lines.extend(_prose_note_lines(items[0].notes, languages, indent="  "))
        for item in items:
            lines.append(f"  - `{item.id}` {item.subject}")
    return lines


def _novelty_group_key(item: NoveltyAssessment) -> tuple:
    note = _classify_note(item.notes, item.metadata)
    setting = "matched" if item.matched_setting else "not-matched"
    if note.status is not None:
        return ("status", item.tag.value, setting, note.status.code, note.params or "")
    primary = item.notes.primary if item.notes else ""
    return ("prose", item.tag.value, setting, primary)


def _novelty_cells(items: Sequence[NoveltyAssessment]) -> str:
    by_claim: dict[str, list[str]] = {}
    for item in items:
        by_claim.setdefault(item.claim_id, []).append(item.snapshot_id)
    return "; ".join(
        f"{claim_id} x {_compact_ids(snapshot_ids)}"
        for claim_id, snapshot_ids in by_claim.items()
    )


def _render_novelty_assessments(
    records: Sequence[NoveltyAssessment],
    languages: Sequence[str],
) -> list[str]:
    lines: list[str] = []
    for key, items in _ordered_groups(records, _novelty_group_key):
        tag, setting = key[1], key[2]
        if key[0] == "status":
            status = classify_status_note(None, {"note_code": key[3]}).status
            assert status is not None
            params = key[4] or None
            lines.append(
                f"- {_legend_line(status, languages, params)} · `{tag}` {setting}"
            )
            if len(items) == 1:
                item = items[0]
                lines.append(
                    f"  - `{item.id}` claim {item.claim_id} · snapshot {item.snapshot_id}"
                )
            else:
                lines.append(f"  - {_novelty_cells(items)}")
            continue
        for item in items:
            lines.append(
                f"- `{item.id}` {item.tag.value} ({setting}; claim {item.claim_id}; snapshot {item.snapshot_id})"
            )
            if item.notes:
                if len(languages) == 1:
                    lines.append(f"  - {item.notes.resolve(languages[0])}")
                else:
                    lines.extend(_prose_note_lines(item.notes, languages, indent="  "))
    return lines


def _render_audit_sections(package: ReviewPackage, language: str) -> list[str]:
    return _render_audit(package, [language])


def _render_audit_sections_multilingual(package: ReviewPackage, languages: Sequence[str]) -> list[str]:
    return _render_audit(package, languages)


def _render_audit(package: ReviewPackage, languages: Sequence[str]) -> list[str]:
    lines: list[str] = []
    if package.ledger_claims:
        listed = [item for item in package.ledger_claims if item.metadata.get("kind") == "listed_contribution"]
        other = [item for item in package.ledger_claims if item.metadata.get("kind") != "listed_contribution"]
        if listed:
            lines.extend([_heading("Listed Contributions", languages), ""])
            lines.extend(_render_ledger_records(listed, languages, quote_once=len(languages) > 1))
            lines.append("")
        if other:
            lines.extend([_heading("Claim Ledger", languages), ""])
            lines.extend(_render_ledger_records(other, languages, quote_once=False))
            lines.append("")
    if package.agenda:
        lines.extend([_heading("Investigation Agenda", languages), ""])
        for item in package.agenda:
            perspective = item.perspective.value if item.perspective else "unspecified"
            lines.append(f"- `{item.id}` ({perspective}): {item.question}")
        lines.append("")
    if package.integrity_records:
        lines.extend([_heading("Integrity", languages), ""])
        lines.extend(_render_integrity_records(package.integrity_records, languages))
        lines.append("")
    if package.novelty_assessments:
        lines.extend([_heading("Novelty", languages), ""])
        lines.extend(_render_novelty_assessments(package.novelty_assessments, languages))
        lines.append("")
    return lines


def _render_related_work(package: ReviewPackage, languages: Sequence[str]) -> list[str]:
    raw = package.metadata.get("related_work")
    if not raw:
        return []
    return render_related_work_section(raw, languages)


def _heading(title: str, languages: Sequence[str]) -> str:
    chinese = SECTION_ZH.get(title)
    if len(languages) == 1 or not chinese:
        return f"## {title}"
    return f"## {title} / {chinese}"


def _render_venue_block_monolingual(package: ReviewPackage, language: str) -> list[str]:
    lines = ["## Venue Conclusions", "", *_rating_lines(package, language), ""]
    if not package.venue_conclusions:
        return lines
    conferences = [item for item in package.venue_conclusions if item.kind == VenueKind.conference]
    journals = [item for item in package.venue_conclusions if item.kind == VenueKind.journal]
    for title, items in (("Conferences", conferences), ("Journals", journals)):
        if not items:
            continue
        lines.extend([f"### {title}", ""])
        for item in items:
            label = item.label.resolve(language)
            rationale = item.rationale.resolve(language)
            lines.extend(
                [
                    f"#### {item.id}",
                    "",
                    f"- **Outcome:** {item.outcome.value} — {label}{_evidence_suffix(item.evidence_ids)}",
                    "",
                    rationale,
                    "",
                ]
            )
    return lines


def _render_venue_block_bilingual(package: ReviewPackage, languages: Sequence[str]) -> list[str]:
    lines = [_heading("Venue Conclusions", languages), ""]
    lines.extend(
        _language_blocks(
            languages,
            {language: _rating_lines(package, language) for language in languages},
        )
    )
    if not package.venue_conclusions:
        return lines
    conferences = [item for item in package.venue_conclusions if item.kind == VenueKind.conference]
    journals = [item for item in package.venue_conclusions if item.kind == VenueKind.journal]
    for title, items in (("Conferences", conferences), ("Journals", journals)):
        if not items:
            continue
        lines.extend([_heading(title, languages).replace("## ", "### "), ""])
        for item in items:
            lines.append(f"#### {item.id}")
            lines.append("")
            lines.append(f"- **Outcome:** `{item.outcome.value}`{_evidence_suffix(item.evidence_ids)}")
            lines.append("")
            lines.extend(
                _language_blocks(
                    languages,
                    {
                        language: [
                            f"**{require_language(item.label, language, field=f'{item.id}.label')}.** "
                            f"{require_language(item.rationale, language, field=f'{item.id}.rationale')}"
                        ]
                        for language in languages
                    },
                )
            )
    return lines


def _render_format_and_visual(package: ReviewPackage, languages: Sequence[str]) -> list[str]:
    if not package.format_checks and not package.visual_findings:
        return []
    lines = [_heading("Format and Visual Checks", languages), ""]
    for item in package.format_checks:
        status = "pass" if item.passed else "fail"
        clause = f" `{item.clause_id}`" if item.clause_id else ""
        fatal = f" `{item.fatal_class.value}`" if item.fatal_class else ""
        lines.append(f"- **{item.id}** `{item.check}` — {status}{clause}{fatal}")
        if item.detail and len(languages) > 1:
            lines.extend(
                _prose_items(item.detail, languages, field=f"{item.id}.detail")
            )
        elif item.detail:
            lines.append(f"  - {item.detail.resolve(languages[0])}")
    for finding in package.visual_findings:
        fatal = f" `{finding.fatal_class.value}`" if finding.fatal_class else ""
        clause = f" `{finding.clause_id}`" if finding.clause_id else ""
        figure = f" {finding.figure_id}" if finding.figure_id else ""
        severity = f" {finding.severity.value}" if finding.severity else ""
        lines.append(
            f"- **{finding.id}** page {finding.page}{figure} `{finding.kind.value}`"
            f"{severity}{clause}{fatal} — `{finding.page_image_sha256[:12]}`"
        )
    lines.append("")
    return lines


def _language_blocks(languages: Sequence[str], bodies: dict[str, list[str]]) -> list[str]:
    lines: list[str] = []
    for language in languages:
        lines.append(f"### {language}")
        lines.append("")
        body = bodies.get(language) or []
        lines.extend(body)
        if body and body[-1] != "":
            lines.append("")
    return lines


def _prose_items(
    text: LocalizedText,
    languages: Sequence[str],
    *,
    field: str,
    suffix: str = "",
) -> list[str]:
    return [_language_item("", language, require_language(text, language, field=field), suffix) for language in languages]


def render_markdown(
    package: ReviewPackage,
    *,
    language: str | None = None,
    languages: Sequence[str] | None = None,
    bilingual: bool = False,
    fill_missing: bool = True,
) -> str:
    langs = normalize_languages(
        language=language,
        languages=languages,
        bilingual=bilingual,
        default_language="en",
    )
    if len(langs) == 1:
        return _render_monolingual(package, langs[0])
    prepared = ensure_package_languages(package, langs) if fill_missing else package
    return _render_multilingual(prepared, langs)


def _render_monolingual(package: ReviewPackage, language: str) -> str:
    counts = Counter(issue.severity.value for issue in package.issues)
    lines = [
        f"# Review Report: {package.project_id}",
        "",
        f"- Source SHA-256: `{package.manuscript.sha256}`",
        f"- Issues: {len(package.issues)}",
        f"- Critical: {counts['critical']}",
        f"- Major: {counts['major']}",
        f"- Moderate: {counts['moderate']}",
        f"- Minor: {counts['minor']}",
        f"- Editorial: {counts['editorial']}",
        "",
    ]
    lines.extend(_unverified_contribution_warning(package, [language]))
    lines.extend(_render_how_to_read([language]))

    summary_text = None
    summaries = [claim for claim in package.claims if claim.kind == ReviewClaimKind.summary]
    if summaries:
        summary_text = " ".join(
            f"{claim.text.resolve(language)}{_evidence_suffix(claim.evidence_ids)}"
            for claim in summaries
        )
    elif package.summary:
        summary_text = package.summary.resolve(language)
    if summary_text:
        lines.extend(["## Summary", "", summary_text, ""])

    if package.recommendation:
        lines.extend(["## Recommendation", "", package.recommendation.resolve(language), ""])

    if package.dimension_scores:
        lines.extend(["## Dimension Scores", ""])
        for score in sorted(package.dimension_scores, key=lambda item: item.dimension.value):
            rationale = score.rationale.resolve(language) if score.rationale else ""
            detail = f" — {rationale}" if rationale else ""
            label = dimension_label(score.dimension, language)
            lines.append(
                f"- **{score.dimension.value}:** {label} — {_dimension_numbers(package, score)}"
                f"{_evidence_suffix(score.evidence_ids)}{detail}"
            )
        lines.append("")

    lines.extend(_render_venue_block_monolingual(package, language))
    lines.extend(_render_format_and_visual(package, [language]))

    claims_by_kind = {kind: [] for kind in CLAIM_SECTION}
    for claim in package.claims:
        claims_by_kind[claim.kind].append(claim)

    if claims_by_kind[ReviewClaimKind.strength]:
        lines.extend(["## Strengths", ""])
        for claim in claims_by_kind[ReviewClaimKind.strength]:
            lines.append(f"- {claim.text.resolve(language)}{_evidence_suffix(claim.evidence_ids)}")
        lines.append("")
    else:
        strengths = package.strengths.get(language) or package.strengths.get("en") or []
        if strengths:
            lines.extend(["## Strengths", ""])
            lines.extend(f"- {value}" for value in strengths)
            lines.append("")

    if claims_by_kind[ReviewClaimKind.weakness]:
        lines.extend(["## Weaknesses", ""])
        for claim in claims_by_kind[ReviewClaimKind.weakness]:
            lines.append(f"- {claim.text.resolve(language)}{_evidence_suffix(claim.evidence_ids)}")
        lines.append("")

    if claims_by_kind[ReviewClaimKind.question]:
        lines.extend(["## Questions", ""])
        for claim in claims_by_kind[ReviewClaimKind.question]:
            lines.append(f"- {claim.text.resolve(language)}{_evidence_suffix(claim.evidence_ids)}")
        lines.append("")

    if claims_by_kind[ReviewClaimKind.comment]:
        lines.extend(["## Detailed Comments", ""])
        for claim in claims_by_kind[ReviewClaimKind.comment]:
            lines.append(f"- {claim.text.resolve(language)}{_evidence_suffix(claim.evidence_ids)}")
        lines.append("")

    current_severity: Severity | None = None
    for issue in sort_issues(package.issues):
        if issue.severity != current_severity:
            current_severity = issue.severity
            lines.extend([f"## {issue.severity.value.title()} Issues", ""])
        routes = ", ".join(issue.route_ids) or "unassigned"
        sources = ", ".join(issue.source_ids) or "manuscript only"
        evidence_ids = _linked_ids(issue.evidence_ids)
        lines.extend(
            [
                f"### {issue.id} {issue.title.resolve(language)}",
                "",
            ]
        )
        lines.extend(_render_first_read_mono(issue, package, language))
        lines.extend(
            [
                f"- **Location:** {_issue_location(issue)}",
                f"- **Confidence:** {issue.confidence:.2f}",
                *(
                    [f"- **Fatal class:** `{issue.fatal_class.value}`"]
                    if issue.fatal_class is not None
                    else []
                ),
                *(
                    ["- **Decision relevant:** true"]
                    if issue.decision_relevant
                    else []
                ),
                f"- **Routes:** {routes}",
                f"- **Sources:** {sources}",
                f"- **Evidence IDs:** {evidence_ids}",
                "",
                f"**Evidence.** {issue.evidence.resolve(language)}",
                "",
                f"**Impact.** {issue.impact.resolve(language)}",
                "",
                f"**Required action.** {issue.required_action.resolve(language)}",
                "",
            ]
        )

        if issue.completion_check:
            lines.extend([f"**Completion check.** {issue.completion_check.resolve(language)}", ""])

    index_lines = _evidence_index_lines(package)
    if index_lines:
        lines.extend(["## Evidence Index", ""])
        lines.extend(index_lines)
        lines.append("")

    if package.related_work_queries:
        lines.extend(["## Related-Work Queries", ""])
        for query in package.related_work_queries:
            lines.append(f"- `{query.id}` ({query.perspective.value}): {query.query}")
        lines.append("")

    if package.retrieved_snapshots:
        lines.extend(["## Retrieved Sources", ""])
        for snapshot in package.retrieved_snapshots:
            arxiv = f"; arXiv {snapshot.arxiv_id}" if snapshot.arxiv_id else ""
            excerpt = (snapshot.excerpt or "").strip()
            lines.append(
                f"- `{snapshot.id}` {snapshot.title} "
                f"({snapshot.content_kind.value}{arxiv}; {snapshot.retrieved_at.date().isoformat()}; "
                f"queries {', '.join(snapshot.query_ids)})"
            )
            if excerpt:
                lines.append(f"  Excerpt: {excerpt}")
        lines.append("")

    lines.extend(_render_related_work(package, [language]))

    if package.evidence:
        lines.extend(["## Appendix", ""])
        lines.extend(_render_evidence_catalog(package))
    lines.extend(_render_audit_sections(package, language))

    gate = package.acceptance_gate.get(language) or package.acceptance_gate.get("en") or []
    if gate:
        lines.extend(["## Acceptance Gate", ""])
        lines.extend(f"- [ ] {value}" for value in gate)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _render_multilingual(package: ReviewPackage, languages: Sequence[str]) -> str:
    counts = Counter(issue.severity.value for issue in package.issues)
    lines = [
        f"# Review Report: {package.project_id}",
        "",
        f"- Source SHA-256: `{package.manuscript.sha256}`",
        f"- Issues: {len(package.issues)}",
        f"- Languages: {', '.join(languages)}",
        f"- Critical: {counts['critical']}",
        f"- Major: {counts['major']}",
        f"- Moderate: {counts['moderate']}",
        f"- Minor: {counts['minor']}",
        f"- Editorial: {counts['editorial']}",
        "",
    ]
    lines.extend(_unverified_contribution_warning(package, languages))
    lines.extend(_render_how_to_read(languages))

    claims_by_kind = {kind: [] for kind in CLAIM_SECTION}
    for claim in package.claims:
        claims_by_kind[claim.kind].append(claim)

    summaries = claims_by_kind[ReviewClaimKind.summary]
    if summaries or package.summary:
        lines.extend([_heading("Summary", languages), ""])
        bodies: dict[str, list[str]] = {}
        for language in languages:
            if summaries:
                bodies[language] = [
                    " ".join(
                        f"{require_language(claim.text, language, field=claim.id)}"
                        f"{_evidence_suffix(claim.evidence_ids)}"
                        for claim in summaries
                    )
                ]
            elif package.summary:
                bodies[language] = [require_language(package.summary, language, field="summary")]
        lines.extend(_language_blocks(languages, bodies))

    if package.recommendation:
        lines.extend([_heading("Recommendation", languages), ""])
        lines.extend(
            _language_blocks(
                languages,
                {
                    language: [require_language(package.recommendation, language, field="recommendation")]
                    for language in languages
                },
            )
        )

    if package.dimension_scores:
        lines.extend([_heading("Dimension Scores", languages), ""])
        for score in sorted(package.dimension_scores, key=lambda item: item.dimension.value):
            labels = " / ".join(dimension_label(score.dimension, language) for language in languages)
            lines.append(
                f"- **{score.dimension.value}:** {labels} — {_dimension_numbers(package, score)}"
                f"{_evidence_suffix(score.evidence_ids)}"
            )
            if score.rationale:
                for language in languages:
                    rationale = require_language(
                        score.rationale, language, field=f"{score.dimension.value}.rationale"
                    )
                    lines.append(_language_item("  ", language, rationale))
        lines.append("")

    lines.extend(_render_venue_block_bilingual(package, languages))
    lines.extend(_render_format_and_visual(package, languages))

    def _claim_section(kind: ReviewClaimKind, title: str) -> None:
        claims = claims_by_kind[kind]
        if not claims:
            return
        lines.append(_heading(title, languages))
        lines.append("")
        lines.extend(
            _language_blocks(
                languages,
                {
                    language: [
                        f"- {require_language(claim.text, language, field=claim.id)}"
                        f"{_evidence_suffix(claim.evidence_ids)}"
                        for claim in claims
                    ]
                    for language in languages
                },
            )
        )

    if claims_by_kind[ReviewClaimKind.strength]:
        _claim_section(ReviewClaimKind.strength, "Strengths")
    else:
        if any(package.strengths.get(language) for language in languages):
            lines.extend([_heading("Strengths", languages), ""])
            lines.extend(
                _language_blocks(
                    languages,
                    {
                        language: [f"- {value}" for value in package.strengths.get(language, [])]
                        for language in languages
                    },
                )
            )

    _claim_section(ReviewClaimKind.weakness, "Weaknesses")
    _claim_section(ReviewClaimKind.question, "Questions")
    _claim_section(ReviewClaimKind.comment, "Detailed Comments")

    current_severity: Severity | None = None
    for issue in sort_issues(package.issues):
        if issue.severity != current_severity:
            current_severity = issue.severity
            english_heading = f"{issue.severity.value.title()} Issues"
            lines.extend([f"## {english_heading} / {SEVERITY_ZH[issue.severity]}", ""])
        routes = ", ".join(issue.route_ids) or "unassigned"
        sources = ", ".join(issue.source_ids) or "manuscript only"
        evidence_ids = _linked_ids(issue.evidence_ids)
        lines.extend(
            [
                f"### {issue.id}",
                "",
            ]
        )
        lines.extend(_render_first_read_bilingual(issue, package, languages))
        lines.extend(
            [
                f"- **Location:** {_issue_location(issue)}",
                f"- **Confidence:** {issue.confidence:.2f}",
                *(
                    [f"- **Fatal class:** `{issue.fatal_class.value}`"]
                    if issue.fatal_class is not None
                    else []
                ),
                *(
                    ["- **Decision relevant:** true"]
                    if issue.decision_relevant
                    else []
                ),
                f"- **Routes:** {routes}",
                f"- **Sources:** {sources}",
                f"- **Evidence IDs:** {evidence_ids}",
                "",
            ]
        )
        lines.extend(_prose_items(issue.title, languages, field=f"{issue.id}.title"))
        lines.append("")
        lines.append("**Evidence / 证据.**")
        lines.extend(_prose_items(issue.evidence, languages, field=f"{issue.id}.evidence"))
        lines.append("")
        lines.append("**Impact / 影响.**")
        lines.extend(_prose_items(issue.impact, languages, field=f"{issue.id}.impact"))
        lines.append("")
        lines.append("**Required action / 需采取的行动.**")
        lines.extend(_prose_items(issue.required_action, languages, field=f"{issue.id}.required_action"))
        lines.append("")
        if issue.completion_check:
            lines.append("**Completion check / 修改验收条件.**")
            lines.extend(_prose_items(issue.completion_check, languages, field=f"{issue.id}.completion_check"))
            lines.append("")

    index_lines = _evidence_index_lines(package)
    if index_lines:
        lines.extend([_heading("Evidence Index", languages), ""])
        lines.extend(index_lines)
        lines.append("")

    if package.related_work_queries:
        lines.extend([_heading("Related-Work Queries", languages), ""])
        for query in package.related_work_queries:
            lines.append(f"- `{query.id}` ({query.perspective.value}): {query.query}")
        lines.append("")

    if package.retrieved_snapshots:
        lines.extend([_heading("Retrieved Sources", languages), ""])
        for snapshot in package.retrieved_snapshots:
            arxiv = f"; arXiv {snapshot.arxiv_id}" if snapshot.arxiv_id else ""
            excerpt = (snapshot.excerpt or "").strip()
            lines.append(
                f"- `{snapshot.id}` {snapshot.title} "
                f"({snapshot.content_kind.value}{arxiv}; {snapshot.retrieved_at.date().isoformat()}; "
                f"queries {', '.join(snapshot.query_ids)})"
            )
            if excerpt:
                lines.append(f"  Excerpt: {excerpt}")
        lines.append("")

    lines.extend(_render_related_work(package, languages))

    if package.evidence:
        lines.extend([_heading("Appendix", languages), ""])
        lines.extend([_heading("Evidence Catalog", languages).replace("## ", "### "), ""])
        for item in package.evidence:
            excerpt = (item.excerpt or "").strip()
            lines.append(f"- `{item.id}` {item.locator}: {item.claim}")
            if excerpt:
                lines.append(f"  Quote: {excerpt}")
        lines.append("")
    lines.extend(_render_audit_sections_multilingual(package, languages))

    if any(package.acceptance_gate.get(language) for language in languages):
        lines.extend([_heading("Acceptance Gate", languages), ""])
        lines.extend(
            _language_blocks(
                languages,
                {
                    language: [f"- [ ] {value}" for value in package.acceptance_gate.get(language, [])]
                    for language in languages
                },
            )
        )
    return "\n".join(lines).rstrip() + "\n"


def write_package_json(package: ReviewPackage, path: Path) -> None:
    path.write_text(
        json.dumps(package.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
