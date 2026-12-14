"""Deterministic ICLR submission anonymizer. No model calls.

Camera-ready PDFs name authors, affiliations, emails, acknowledgements, and
a "Published as a conference paper" banner. Rejected PDFs stay anonymous, so
those strings leak the decision. This module strips the factual markers.
It does not judge the science and it does not mask the title.
"""

from __future__ import annotations

import re
from typing import Any

_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_GITHUB = re.compile(
    r"(?i)\b(?:https?://)?(?:www\.)?github\.com/(?!anonymous(?:/|\b))[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?"
)
_STATUS_LINE = re.compile(
    r"(?i)^\s*(?:published as a conference paper|under review as a conference paper|"
    r"accepted (?:to|at) (?:iclr|neurips|icml|cvpr|acl)|"
    r"camera[\s-]*ready(?:\s+(?:version|paper|copy))?|"
    r"final published version)\b"
)
_STATUS_INLINE = re.compile(
    r"(?i)\b(?:published as a conference paper|under review as a conference paper|"
    r"accepted (?:to|at) (?:iclr|neurips|icml|cvpr|acl)\b[^\n.]{0,80}|"
    r"\bcamera[\s-]*ready(?:\s+(?:version|paper|copy))?|"
    r"\bfinal published version of (?:this|the) (?:paper|proceedings)\b)"
)
_ABSTRACT = re.compile(
    r"(?i)^[ \t]*(?:\d+(?:\.\d+)*\.?[ \t]+)?abstract\b[ \t]*[:.]?[ \t]*(.*)$"
)
_ACK_LABEL = (
    r"(?:acknowledgements?|acknowledgments?|funding(?:[ \t]+information)?|"
    r"acknowledgements?[ \t]+and[ \t]+funding|acknowledgments?[ \t]+and[ \t]+funding|"
    r"funding[ \t]+and[ \t]+acknowledgements?|funding[ \t]+and[ \t]+acknowledgments?)"
)
# A heading, not a sentence that merely begins with the same word.
_ACK_HEAD = re.compile(
    rf"(?i)^[ \t]*(?:\d+(?:\.\d+)*\.?[ \t]+)?{_ACK_LABEL}(?:[ \t]*[:.][ \t]*|[ \t]*$)(.*)$"
)
_ACK_INLINE = re.compile(
    rf"(?i)(?:^|(?<=[.!?])[ \t]+)(?:\d+(?:\.\d+)*\.?[ \t]+)?{_ACK_LABEL}(?:[ \t]*[:.][ \t]*|[ \t]+$)"
)
# Longer titles are listed before the shorter word they contain.
_SCIENCE_TITLE = (
    r"abstract|introduction|related[ \t]+works?|prior[ \t]+work|background|preliminaries|"
    r"methodology|experimental[ \t]+(?:setup|results|evaluation)|experiments?|methods?|"
    r"approach|models?|results?|evaluation|analysis|discussion|conclusions?|"
    r"limitations|broader[ \t]+impact|impact[ \t]+statement|"
    r"ethical[ \t]+considerations|ethics(?:[ \t]+statement)?|"
    r"reproducibility(?:[ \t]+statement)?|"
    r"references|bibliography|appendices|appendix|supplementary(?:[ \t]+material)?|"
    r"proofs?|ablations?|implementation(?:[ \t]+details)?|"
    r"datasets?|theory|notation|problem[ \t]+(?:formulation|statement|setup)"
)
_HASH_HEADING = r"(?:#{1,6}[ \t]+)?"
_HEADING_NUMBER = r"(?:(?:\d+(?:\.\d+)*)|(?:[IVXLC]{1,6})|(?:[A-Z]))\.?[ \t]+"
# An unnumbered title followed by another word is a sentence ("Experiments were funded").
_UNNUMBERED_HEADING = re.compile(
    rf"(?i)^[ \t]*{_HASH_HEADING}({_SCIENCE_TITLE})\b(?![ \t]+(?![:.])\S)"
)
_NUMBERED_KNOWN = re.compile(
    rf"(?i)^[ \t]*{_HASH_HEADING}{_HEADING_NUMBER}({_SCIENCE_TITLE})\b"
)
# "4. Results were supported by …" is a funding sentence, not a section heading.
_FUNDING_CONTINUATION = re.compile(
    r"(?i)^[ \t]+(?:were|was|is|are|been|be)[ \t]+"
    r"(?:financially[ \t]+)?"
    r"(?:supported|funded|sponsored|financed|provided|awarded)\b"
)
_NUMBERED_SHORT = re.compile(rf"^[ \t]*{_HEADING_NUMBER}(\S.*)$")
_BARE_NUMBER = re.compile(r"^[ \t]*(?:(?:\d+(?:\.\d+)*)|[A-Z])\.?[ \t]*$")
_INLINE_NUMBERED = re.compile(
    rf"(?i)(?:^|(?<=[.!?])[ \t]+){_HEADING_NUMBER}({_SCIENCE_TITLE})\b"
)
_INLINE_UNNUMBERED = re.compile(
    rf"(?i)(?:^|(?<=[.!?])[ \t]+)({_SCIENCE_TITLE})\b(?=[ \t]*[:.](?:[ \t]|$)|[ \t]*$)"
)
_INLINE_HARD_END = re.compile(
    r"(?i)(?:^|(?<=[.!?])[ \t]+)(references|bibliography|appendices|appendix|"
    r"supplementary(?:[ \t]+material)?)\b"
)
_SENTENCE_START = re.compile(
    r"(?i)^(we|this|our|these|those|it|in|thanks?|supported|funding|the authors|i)\b"
)
_AFFILIATION = re.compile(
    r"(?i)\b(?:university|universit[aä]t|institute|institutes|laboratory|laboratories|"
    r"department|school of|college of|faculty|google|microsoft|nvidia|meta ai|"
    r"deepmind|openai|fair|research\b.*\buniversity)\b"
)
_AUTHOR_META = re.compile(
    r"(?i)\b(?:corresponding author|equal contribution|work done (?:at|while)|"
    r"interned at|currently at|affiliation\s*\d)\b"
)
_ARXIV_STAMP = re.compile(
    r"(?i)^\s*arXiv:\s*(\d{4}\.\d{4,5})(v\d+)?(?:\s*\[[^\]]+\])?(?:\s+\d{1,2}\s+\w+\s+\d{4})?\s*$"
)
_ARXIV_ID = re.compile(r"(?i)\barxiv:\s*(\d{4}\.\d{4,5})(v\d+)?")


def own_arxiv_ids(text: str, *, head_lines: int = 30) -> list[str]:
    """arXiv ids printed as a stamp on the first page, not ids inside the bibliography."""
    found: list[str] = []
    for line in text.splitlines()[:head_lines]:
        if _ABSTRACT.match(line.strip()):
            break
        for match in _ARXIV_ID.finditer(line):
            token = match.group(1) + (match.group(2) or "")
            if token not in found:
                found.append(token)
    return found


def _strip_status(text: str) -> str:
    kept: list[str] = []
    for line in text.splitlines():
        if _STATUS_LINE.match(line):
            continue
        cleaned = _STATUS_INLINE.sub("", line)
        if cleaned.strip():
            kept.append(cleaned.rstrip())
        elif line.strip() == "":
            kept.append("")
    return "\n".join(kept)


def _split_abstract(lines: list[str]) -> tuple[list[str], list[str]] | None:
    for index, line in enumerate(lines):
        match = _ABSTRACT.match(line.strip())
        if not match:
            continue
        rest = match.group(1).strip()
        head = "Abstract" if not rest else "Abstract\n" + rest
        return lines[:index], [head, *lines[index + 1 :]]
    return None


def _authorish(line: str) -> bool:
    if _EMAIL.search(line) or _AUTHOR_META.search(line) or _AFFILIATION.search(line):
        return True
    if _GITHUB.search(line):
        return True
    return False


def _drop_preamble_authors(text: str) -> str:
    lines = text.splitlines()
    split = _split_abstract(lines)
    if split is None:
        kept: list[str] = []
        for index, line in enumerate(lines):
            if index < 50 and _authorish(line):
                continue
            if index < 25 and _ARXIV_STAMP.match(line):
                continue
            kept.append(line)
        return "\n".join(kept)
    preamble, body = split
    title: list[str] = []
    for line in preamble:
        if _ARXIV_STAMP.match(line) or not line.strip():
            continue
        title.append(line.strip())
        break
    return "\n".join([*title, "", *body])


def _funding_title_sentence(line: str) -> bool:
    """True when a section word is only the first word of a funding sentence.

    ``4. Results were supported by …`` and ``A. Experiments were funded by …``
    stay inside the acknowledgement. ``4. Results`` and ``4. Results show …``
    stay headings, so the scientific text after them is kept.
    """
    stripped = re.sub(r"(?i)^[ \t]*#{1,6}[ \t]+", "", line.strip())
    match = re.match(rf"(?i)^(?:{_HEADING_NUMBER})?({_SCIENCE_TITLE})\b", stripped)
    if match is None:
        return False
    return _FUNDING_CONTINUATION.match(stripped[match.end() :]) is not None


def _is_science_heading(line: str) -> bool:
    """A later scientific section. Funding and acknowledgement headings are not."""
    stripped = line.strip()
    if not stripped or _ACK_HEAD.match(stripped) or _funding_title_sentence(stripped):
        return False
    if _UNNUMBERED_HEADING.match(stripped) or _NUMBERED_KNOWN.match(stripped):
        return True
    match = _NUMBERED_SHORT.match(stripped)
    if not match:
        return False
    rest = match.group(1).strip()
    words = rest.split()
    if _SENTENCE_START.match(rest) or len(words) > 8 or len(rest) > 80:
        return False
    if rest.endswith(".") and len(words) > 6:
        return False
    first = words[0].strip(".:")
    return bool(first[:1].isupper())


def _hyphen_join(left: str, right: str) -> str | None:
    stripped = left.rstrip()
    if not stripped.endswith("-") or stripped.endswith("--") or not right.strip():
        return None
    return stripped[:-1] + right.lstrip()


def _science_offset(line: str) -> int | None:
    """Index where a scientific heading starts, including one after a sentence."""
    if _is_science_heading(line):
        return len(line) - len(line.lstrip())
    for pattern in (_INLINE_NUMBERED, _INLINE_HARD_END, _INLINE_UNNUMBERED):
        match = pattern.search(line)
        if match is None:
            continue
        tail = line[match.start() :]
        if (
            _funding_title_sentence(tail)
            or _ACK_HEAD.match(tail.strip())
            or _ACK_INLINE.match(tail)
        ):
            continue
        return match.start()
    return None


def _ack_offset(line: str) -> int | None:
    head = _ACK_HEAD.match(line)
    if head:
        return head.start()
    inline = _ACK_INLINE.search(line)
    if inline:
        return inline.start()
    return None


def _drop_acknowledgements(text: str) -> str:
    """Drop acknowledgement and funding sections, and keep the next scientific section.

    The skip ends at a numbered heading, an unnumbered scientific heading, the
    same heading split by a line break or a hyphen, or a heading later on the
    acknowledgement line. A sentence that only starts with a section word stays
    inside the dropped region. A section that runs to the end of the file is kept.
    """
    lines = text.splitlines()
    kept: list[str] = []
    skipping = False
    index = 0
    while index < len(lines):
        line = lines[index]
        nxt = lines[index + 1] if index + 1 < len(lines) else None
        joined = _hyphen_join(line, nxt) if nxt is not None else None
        if not skipping:
            if joined is not None and _ACK_HEAD.match(joined.strip()):
                resume = _science_offset(joined)
                ack = _ack_offset(joined)
                if resume is not None and ack is not None and resume > ack:
                    kept.append(joined[resume:])
                else:
                    skipping = True
                index += 2
                continue
            ack = _ack_offset(line)
            if ack is None:
                kept.append(line)
                index += 1
                continue
            prefix = line[:ack].rstrip()
            if prefix:
                kept.append(prefix)
            tail = line[ack:]
            resume = _science_offset(tail)
            if resume is None:
                skipping = True
            else:
                kept.append(tail[resume:])
            index += 1
            continue
        if joined is not None and _is_science_heading(joined):
            kept.append(line)
            kept.append(nxt)
            skipping = False
            index += 2
            continue
        if nxt is not None and _BARE_NUMBER.match(line) and _is_science_heading(nxt):
            kept.append(line)
            skipping = False
            index += 1
            continue
        if _is_science_heading(line):
            kept.append(line)
            skipping = False
            index += 1
            continue
        resume = _science_offset(line)
        if resume is not None:
            kept.append(line[resume:])
            skipping = False
            index += 1
            continue
        index += 1
    return "\n".join(kept)


def _collapse(text: str) -> str:
    collapsed = re.sub(r"\n{3,}", "\n\n", text).strip()
    return collapsed + ("\n" if collapsed else "")


def anonymize_iclr_submission(text: str) -> tuple[str, dict[str, int]]:
    """Return anonymized manuscript text and counts of removed marker hits.

    The title is kept. Author blocks before the abstract, acknowledgement and
    funding sections, emails, non-anonymous GitHub links, camera-ready banners,
    and a leading arXiv stamp are removed.
    """
    before = residual_markers(text)
    cleaned = _strip_status(text)
    cleaned = _drop_preamble_authors(cleaned)
    cleaned = _drop_acknowledgements(cleaned)
    cleaned = _GITHUB.sub("[URL]", cleaned)
    cleaned = _EMAIL.sub("[EMAIL]", cleaned)
    cleaned = _collapse(cleaned)
    after = residual_markers(cleaned)
    removed = {key: max(0, before.get(key, 0) - after.get(key, 0)) for key in before}
    return cleaned, removed


def residual_markers(text: str) -> dict[str, int]:
    """Counts of decision-leaking markers. No matched text is returned."""
    lines = text.splitlines()
    preamble: list[str] = []
    for line in lines:
        if _ABSTRACT.match(line.strip()):
            break
        preamble.append(line)
    preamble_text = "\n".join(preamble)
    ack_headings = sum(1 for line in lines if _ACK_HEAD.match(line.strip()))
    status_hits = len(_STATUS_LINE.findall(text)) + len(_STATUS_INLINE.findall(text))
    return {
        "email": len(_EMAIL.findall(text)),
        "github_named": len(_GITHUB.findall(text)),
        "acknowledgement_heading": ack_headings,
        "camera_ready_or_status": status_hits,
        "affiliation_before_abstract": len(_AFFILIATION.findall(preamble_text)),
        "arxiv_stamp_before_abstract": len(_ARXIV_STAMP.findall(preamble_text)),
    }


def residual_total(counts: dict[str, int]) -> int:
    return sum(int(value) for value in counts.values())


def audit_by_tier(
    rows: list[dict[str, Any]],
    *,
    apply_anonymizer: bool = True,
) -> dict[str, Any]:
    """Per-tier residual counts.

    Each row needs ``tier`` and ``text``. Identifiers on the row are ignored
    and are not copied into the result.
    """
    tiers: dict[str, dict[str, int]] = {}
    files = {"rows": 0, "empty": 0}
    for row in rows:
        tier = str(row.get("tier") or "unknown")
        text = str(row.get("text") or "")
        bucket = tiers.setdefault(
            tier,
            {
                "papers": 0,
                "email": 0,
                "github_named": 0,
                "acknowledgement_heading": 0,
                "camera_ready_or_status": 0,
                "affiliation_before_abstract": 0,
                "arxiv_stamp_before_abstract": 0,
                "papers_with_any_marker": 0,
            },
        )
        files["rows"] += 1
        if not text.strip():
            files["empty"] += 1
            continue
        scanned = anonymize_iclr_submission(text)[0] if apply_anonymizer else text
        counts = residual_markers(scanned)
        bucket["papers"] += 1
        for key, value in counts.items():
            bucket[key] += int(value)
        if residual_total(counts) > 0:
            bucket["papers_with_any_marker"] += 1
    return {
        "anonymizer_applied": apply_anonymizer,
        "rows": files["rows"],
        "empty": files["empty"],
        "tiers": tiers,
    }
