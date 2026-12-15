"""Extract author-listed contributions so review and retrieval can be per-item.

The list that becomes C1–Cn is chosen with structural checks only: a caption
label, a contribution lead-in, a section heading, item order, an ordinal
marker (First / Second / Finally), page furniture, column order, a margin
line number, and surface cues on the item text. Those cues are a claim-word
list (propose, introduce, present, show, release, first, novel, and the same
kind of verb), a count of math symbols, and an instruction-verb list. They
are not a judgment of whether the claim is true. A list has to sit in the
introduction or after a contribution lead-in.
"""

from __future__ import annotations

import re
from typing import NamedTuple

_HEADER = re.compile(
    r"\b(?:our\s+|main\s+)?contribut(?:e|ions?)\b",
    re.IGNORECASE,
)
# A list introducer, not a singular "our main contribution is ...".
_STRONG_LEAD = re.compile(
    r"(?i)(?:"
    r"\bcontributions\s+"
    r"(?:of\s+(?:this|the|our)\s+(?:paper|work|study|article|manuscript)\s+)?"
    r"(?:are|include|includes|consist|consists)\b"
    r"|"
    r"\bfollowing\s+contributions\b"
    r"|"
    r"\bcontributions\s*:"
    r"|"
    r"\b(?:we|this\s+(?:paper|work)|our\s+work)\s+"
    r"(?:make|makes|present|presents|offer|offers|provide|provides|"
    r"list|lists|summarize|summarizes|summarise|summarises)\s+"
    r"(?:(?:the|our|following|several|two|three|four|five|six|\d+)\s+)*"
    r"contributions\b"
    r")"
)
# The item body may start on the next line ("1.\\nWe present ...").
_PAREN = re.compile(r"\((\d{1,2})\)(?:[^\S\n]+|(?=\n))")
# A leading line number ("12 1. We ...") is not the item index.
# Horizontal whitespace only, so a blank line is not swallowed into the next marker.
_HSPACE = r"[^\S\n]"
_DOTTED = re.compile(
    rf"(?m)^{_HSPACE}*(?:\d{{1,3}}{_HSPACE}+)?(\d{{1,2}})[.)](?:{_HSPACE}+|(?=\n))"
)
# "(Sec. 4.1) ... (Sec. 4.2) ..." is an inline contribution list. The section
# number is not the item index; the items are numbered in reading order.
_SEC = re.compile(
    r"\((?:sec(?:tion)?\.?|§)\s*\d{1,2}(?:\.\d{1,2})?\)(?:[^\S\n]+|(?=\n))",
    re.IGNORECASE,
)
_ROMAN = re.compile(r"\(([ivx]+)\)\s+", re.IGNORECASE)
_BULLET = re.compile(rf"(?m)^{_HSPACE}*[•●▪·*\-–]{_HSPACE}+")
_ORDINAL = re.compile(
    r"\b(firstly|first|secondly|second|thirdly|third|fourthly|fourth|fifthly|fifth|sixthly|sixth|finally|lastly)\b",
    re.IGNORECASE,
)
_ORDINAL_INDEX = {
    "first": 1,
    "firstly": 1,
    "second": 2,
    "secondly": 2,
    "third": 3,
    "thirdly": 3,
    "fourth": 4,
    "fourthly": 4,
    "fifth": 5,
    "fifthly": 5,
    "sixth": 6,
    "sixthly": 6,
}
_ORDINAL_SKIP_NEXT = frozenset(
    {"of", "order", "place", "step", "time", "author", "authors", "name", "names"}
)
_ROMAN_VALUES = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6}
# Unnumbered stops kept from the previous extractor, including a sentence that
# merely begins with the section name ("Methods are described below.").
_LOOSE_OLD_STOP = re.compile(
    r"(?i)^(?:related[\s-]works?|methodology|methods|experiments|preliminaries|background)\b"
)
_NUMBERED_HEAD = re.compile(
    r"(?i)^(?:\d{1,2}(?:\.\d+)*[.)]?|[IVX]{1,4}[.)])\s+(\S.*?)\s*$"
)
_INTRO_HEADING = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}[ \t]+)?"
    r"(?:(?:\d{1,2}(?:\.\d+)*|[IVX]{1,4})[.)]?[ \t]+)?"
    r"introduction\b"
)
_CONTRIB_HEADING = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}[ \t]+)?"
    r"(?:(?:\d{1,2}(?:\.\d+)*|[IVX]{1,4})[.)][ \t]+)?"
    r"(?:our\s+|main\s+|key\s+|primary\s+)?contributions?\s*:?\s*$"
)
_CAPTION_START = re.compile(
    r"(?im)^[ \t]*(?:figure|fig\.|table|tab\.)\s+\d+\s*[:.]"
)
_LIST_ITEM_LINE = re.compile(
    r"(?:\(\d{1,2}\)|\d{1,2}[.)]|[•●▪\-–])\s+(.*)$"
)
_CLAIM_LINE = re.compile(r"(?i)^(?:we|our|this)\b")
# Surface cues only. "first" and "novel" are included because a lead item
# often starts "We present the first ..." or "A novel ...".
_CLAIM_CUE = re.compile(
    r"(?i)\b(?:propos(?:e|es|ed)|introduc(?:e|es|ed)|present(?:s|ed)?|"
    r"show(?:s|n|ed)?|releas(?:e|es|ed)|devis(?:e|es|ed)|"
    r"report(?:s|ed)?|publish(?:es|ed)?|design(?:s|ed)?|"
    r"construct(?:s|ed)?|establish(?:es|ed)?|demonstrat(?:e|es|ed)|"
    r"develop(?:s|ed)?|buil[dt]|builds|first|novel)\b"
)
_IMPERATIVE = re.compile(
    r"(?i)^(?:we\s+|our\s+)?(?:sample|update|repeat|compute|calculate|"
    r"initialize|initialise|train|optimise|optimize|minimise|minimize)\b"
)
_GREEK = re.compile(r"[\u0370-\u03FF]")
_MATH_NAME = re.compile(
    r"(?i)(?<![A-Za-z])(?:alpha|beta|gamma|lambda|sigma|theta|epsilon|omega|delta|mu|phi)\b"
)
_MATH_MARK = re.compile(r"(?i)\bexp\b|=\s*\{|\\[a-z]+")
# Headings that end one contribution item without ending the scan. The
# introduction often follows an abstract list and holds another list.
_ITEM_HEADINGS = frozenset({"introduction", "abstract", "overview"})
# Hard headings always end a list. Soft headings are real sections too, unless
# the enumeration shows the line is only the label of the next contribution.
_HARD_TITLES = frozenset(
    {
        "related work",
        "related works",
        "related-work",
        "conclusion",
        "conclusions",
        "appendix",
        "appendices",
        "references",
        "bibliography",
        "acknowledgements",
        "acknowledgments",
        "limitations",
        "limitation",
        "prior work",
    }
)
_SOFT_TITLES = frozenset(
    {
        "methodology",
        "methods",
        "method",
        "experiments",
        "experiment",
        "preliminaries",
        "background",
        "discussion",
        "approach",
        "results",
        "result",
        "evaluation",
        "implementation",
        "proposed method",
        "analysis",
        "setup",
        "problem setup",
        "notation",
        "ablation",
        "ablations",
        "model",
    }
)
_BOUNDARY_TITLES = _HARD_TITLES | _SOFT_TITLES
_FURNITURE = re.compile(
    r"(?i)^(?:"
    r"[-\u2013\u2014\s]*\d+\s+of\s+\d+[-\u2013\u2014\s]*|"
    r"[-\u2013\u2014\s]*\d{1,3}[-\u2013\u2014\s]*|"
    r"(?:anonymous\s+)?(?:cvpr|iccv|eccv|iclr|neurips|nips|icml|aaai|ijcai)"
    r"(?:\s+20\d{2}|\s+submission|\s+paper)?|"
    r"submitted to\s+[A-Za-z0-9 .]+|"
    r"page\s+\d+"
    r")$"
)
_COLUMN_GAP = re.compile(r" {3,}")
_LINE_NUMBER = re.compile(r"^\d{1,3}\s+(?=\d{1,2}[.)](?:\s+|$))")
_MARGIN_NUMBER = re.compile(r"^\d{2,4}\s+(?=[A-Za-z(])")
# A list this far from the lead-in is a later section, not the contribution list.
_NEAR = 2400
_CONTRIBUTION_HEADINGS = frozenset(
    {
        "contribution",
        "contributions",
        "our contribution",
        "our contributions",
        "main contributions",
        "key contributions",
        "primary contributions",
    }
)
_TRAILING_HEADING = re.compile(
    r"\s+(?:Related Work|Methodology|Methods|Experiments)\s*$",
    re.IGNORECASE,
)
_WINDOW = 8000
_GRACE = 120
_MAX_INDEX = 6


class _Anchor(NamedTuple):
    start: int
    strong: bool


def _column_streams(text: str) -> list[str]:
    """Yield left column, right column, and raw text for two-column PDF extracts.

    Blank lines are kept so a paragraph that introduces the next list stays
    separated from the contribution item above it.
    """
    left: list[str] = []
    right: list[str] = []
    for line in text.splitlines():
        parts = [part for part in re.split(r" {2,}", line.strip()) if part]
        if not parts:
            left.append("")
            right.append("")
            continue
        left.append(parts[0])
        right.append(parts[-1] if len(parts) > 1 else parts[0])
    return ["\n".join(left), "\n".join(right), text]


def _dehyphenate(text: str) -> str:
    return re.sub(r"-\n\s*(?=[a-z])", "", text)


def _collapse(text: str) -> str:
    return " ".join(text.replace("\n", " ").split())


def _looks_like_claim(text: str) -> bool:
    lowered = text.lower()
    return lowered.startswith(("we ", "this ", "our ", "a ", "an ", "the ", "it "))


def _accept_numbered_body(body: str) -> bool:
    """Keep a numbered contribution even when it does not start with 'We'.

    Author lists often continue with a capitalized noun phrase
    ('Additional synthetic supervision is designed ...'). Those sentences are claims.
    A one-line title and a mostly-uppercase fragment stay excluded so equation
    numbers and headings inside the same window are not promoted to contributions.
    A short sentence is kept: dropping it used to discard every later item.
    """
    if _looks_like_claim(body) or (body[:1].islower() if body else False):
        return True
    if re.match(r"^(a|an|the|our|we|this|support)\b", body, re.I):
        return True
    words = re.findall(r"[A-Za-z][A-Za-z'-]+", body)
    if len(words) < 4:
        return False
    letters = [ch for ch in body if ch.isalpha()]
    if not letters:
        return False
    upper_ratio = sum(ch.isupper() for ch in letters) / len(letters)
    if upper_ratio > 0.6:
        return False
    if (
        len(words) < 8
        and body[-1:] not in ".?!"
        and not any(word[:1].islower() for word in words)
        and re.search(r"\b(?:we|our|this)\b", body, re.I) is None
    ):
        return False
    return True


def _without_line_number(line: str) -> str:
    """Drop a margin line number that sits in front of a real marker."""
    return _LINE_NUMBER.sub("", line.strip())


def _heading_title(line: str) -> str:
    stripped = re.sub(r"^#{1,6}\s+", "", _without_line_number(line))
    stripped = re.sub(
        r"^(?:\d{1,2}(?:\.\d+)*[.)]?|[IVX]{1,4}[.)])\s+",
        "",
        stripped,
        count=1,
        flags=re.IGNORECASE,
    )
    return stripped.strip()


def _boundary_title(line: str) -> str:
    stripped = _without_line_number(line)
    numbered = _NUMBERED_HEAD.match(stripped)
    title = numbered.group(1) if numbered else _heading_title(stripped)
    return title.strip().rstrip(":.")


def _is_hard_heading(line: str) -> bool:
    title = _boundary_title(line)
    return _is_heading_shaped(title) and title.casefold() in _HARD_TITLES


def _is_soft_heading(line: str) -> bool:
    title = _boundary_title(line)
    return _is_heading_shaped(title) and title.casefold() in _SOFT_TITLES


def _is_running_header(line: str) -> bool:
    title = _boundary_title(line)
    if not title or len(title.split()) > 3 or not _is_heading_shaped(title):
        return False
    return title.casefold() in _ITEM_HEADINGS


def _is_heading_shaped(title: str) -> bool:
    if not title or title[-1] in ".?!;,:":
        return False
    words = title.split()
    if not words or len(words) > 8 or len(title) > 80:
        return False
    if words[0].casefold() in {"we", "our", "this", "a", "an", "the"}:
        return False
    return True


def _title_is_section(title: str) -> bool:
    cleaned = title.strip().rstrip(":.")
    return _is_heading_shaped(cleaned) and cleaned.casefold() in _BOUNDARY_TITLES


def _line_ends_item(line: str) -> bool:
    """A section heading ends the current item.

    A long sentence that merely starts with "Experiments" or "Methods" is the
    contribution itself, not a heading. A running header such as
    ``1 Introduction`` is page furniture and is stripped later; it does not
    end the item, or the next numbered contribution would be dropped.
    """
    if _is_hard_heading(line) or _is_soft_heading(line) or _is_running_header(line):
        return True
    stripped = _without_line_number(line)
    if not stripped:
        return False
    numbered = _NUMBERED_HEAD.match(stripped)
    if numbered and _title_is_section(numbered.group(1)):
        return True
    return _title_is_section(stripped)


def _line_ends_window(line: str, *, line_offset: int, anchor: int) -> bool:
    """A section heading ends the contribution window.

    Numbered headings such as ``2. Related Work`` always end it. An unnumbered
    ``Methods are described below.`` still ends it, except in the first 120
    characters, which the previous extractor ignored. A contribution whose
    first line is a long sentence is not a heading, even when it starts with
    a section word.
    """
    stripped = _without_line_number(line)
    if not stripped:
        return False
    numbered = _NUMBERED_HEAD.match(stripped)
    if numbered:
        return _title_is_section(numbered.group(1))
    if _title_is_section(stripped):
        return True
    if line_offset < anchor + _GRACE:
        return False
    return _LOOSE_OLD_STOP.match(stripped) is not None


def _dotted_continuation(window: str, match: re.Match[str]) -> bool:
    """A wrapped line such as ``2. short messages`` continues the previous item.

    Item 1 after a contribution lead-in is the first claim even when the PDF
    left it starting with a lowercase word or a digit ("we present the first",
    "a novel", "12000 messages"). A later wrap is still a continuation.
    """
    if int(match.group(1)) == 1 and _lead_before(window, match.start()):
        return False
    rest = window[match.end() :].lstrip()
    # The next line's margin number ("15 We propose") is not a wrapped digit.
    rest = _MARGIN_NUMBER.sub("", rest, count=1)
    return bool(rest) and (rest[0].islower() or rest[0].isdigit())


def _margin_stripped(line: str) -> str:
    """Drop a margin line number that pdftotext left in front of the words."""
    stripped = _without_line_number(line).strip()
    return _MARGIN_NUMBER.sub("", stripped).strip()


def _next_content_line(text: str) -> str:
    for line in text.splitlines():
        stripped = _margin_stripped(line)
        if stripped:
            return stripped
    return ""


def _previous_dotted(text: str, pos: int) -> tuple[int, str] | None:
    chunk_start = max(0, pos - 4000)
    chunk = text[chunk_start:pos]
    found: re.Match[str] | None = None
    for match in _DOTTED.finditer(chunk):
        if _dotted_continuation(chunk, match):
            continue
        found = match
    if found is None:
        return None
    absolute = chunk_start + found.start()
    return int(found.group(1)), _line_containing(text, absolute)


def _soft_label_continues_list(text: str, line_start: int, line: str) -> bool:
    """True when ``3. Method`` is the next contribution label, not section 3.

    The following line has to be the claim (``We ...``). A later hard heading
    such as Conclusion still ends the window on its own line. A real
    ``3. Experiments`` section after prose items is left closed unless the
    previous item was a label of the same kind and this one continues it.
    """
    if not _is_soft_heading(line) or _is_hard_heading(line):
        return False
    current = _DOTTED.match(_without_line_number(line))
    if current is None:
        return False
    index = int(current.group(1))
    if index < 2 or index > _MAX_INDEX:
        return False
    previous = _previous_dotted(text, line_start)
    if previous is None or previous[0] != index - 1:
        return False
    rest = text[line_start + len(line.rstrip("\n")) : line_start + len(line.rstrip("\n")) + 800]
    if re.match(r"(?i)(?:we|our|this)\b", _next_content_line(rest)) is None:
        return False
    if _is_soft_heading(previous[1]):
        return True
    for match in _DOTTED.finditer(rest):
        if _dotted_continuation(rest, match):
            continue
        marker_line = _line_containing(rest, max(match.start(), match.end() - 1))
        return int(match.group(1)) == index + 1 and not _is_hard_heading(marker_line)
    return False


def _is_colon_label(line: str) -> bool:
    """``3. Experiments:`` or ``3. Experiments: We ...`` is a contribution label."""
    stripped = _margin_stripped(line)
    if re.search(r"(?i):\s*(?:we|our|this)\b", stripped):
        return True
    return stripped.endswith(":")


def _label_line_continues(text: str, line_start: int, line: str) -> bool:
    """A bold ``Label:`` / ``Label: We ...`` item continues the same list.

    ``3. Experiments`` followed by ``We evaluate`` is still a section. The
    colon is what marks the line as the next contribution's label, including
    when that label is Conclusion. A bare ``4. Conclusion`` still ends the list.
    """
    if not _is_colon_label(line):
        return False
    stripped = _margin_stripped(line)
    current = _DOTTED.match(stripped)
    if current is None:
        return False
    index = int(current.group(1))
    if index < 2 or index > _MAX_INDEX:
        return False
    previous = _previous_dotted(text, line_start)
    if previous is None or previous[0] != index - 1:
        return False
    if re.search(r"(?i):\s*(?:we|our|this)\b", stripped):
        return True
    rest = text[line_start + len(line.rstrip("\n")) : line_start + len(line.rstrip("\n")) + 500]
    return re.match(r"(?i)(?:we|our|this)\b", _next_content_line(rest)) is not None


def _paren_list_continues(text: str, line_start: int, line: str) -> bool:
    """A soft heading between ``(2)`` and ``(3)`` is not the end of the list."""
    if not _is_soft_heading(line) or _is_hard_heading(line):
        return False
    end = line_start + len(line.rstrip("\n"))
    before = text[max(0, line_start - 2000) : line_start]
    after = text[end : end + 700]
    previous = [int(match.group(1)) for match in _PAREN.finditer(before)]
    nxt = _PAREN.search(after)
    return bool(previous and nxt and int(nxt.group(1)) == previous[-1] + 1)


def _window_end(text: str, anchor: int) -> int:
    hard = min(len(text), anchor + _WINDOW)
    newline = text.find("\n", anchor)
    pos = newline + 1 if newline != -1 and newline + 1 < hard else hard
    while pos < hard:
        newline = text.find("\n", pos)
        line_end = hard if newline == -1 or newline > hard else newline
        line = text[pos:line_end]
        continues = (
            _soft_label_continues_list(text, pos, line)
            or _paren_list_continues(text, pos, line)
            or _label_line_continues(text, pos, line)
        )
        if _line_ends_window(line, line_offset=pos, anchor=anchor) and not continues:
            return pos
        if line_end == hard:
            break
        pos = line_end + 1
    return hard


def _introduction_span(text: str) -> tuple[int, int] | None:
    match = _INTRO_HEADING.search(text)
    if not match:
        return None
    return (match.start(), _window_end(text, match.start()))


def _contribution_regions(text: str, front_end: int) -> list[tuple[int, int]]:
    regions: list[tuple[int, int]] = []
    for match in _CONTRIB_HEADING.finditer(text):
        if match.start() < front_end:
            continue
        regions.append((match.start(), _window_end(text, match.start())))
    return regions


def _line_containing(text: str, pos: int) -> str:
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    if end < 0:
        end = len(text)
    return text[start:end]


def _is_contribution_heading(line: str) -> bool:
    title = _heading_title(line).strip().rstrip(":")
    if title.endswith(".") and title.count(".") == 1:
        title = title[:-1].strip()
    words = title.split()
    return bool(words) and len(words) <= 4 and title.casefold() in _CONTRIBUTION_HEADINGS


def _anchors(text: str) -> list[_Anchor]:
    found: list[_Anchor] = []
    strong_spans = [(match.start(), match.end()) for match in _STRONG_LEAD.finditer(text)]
    for start, _end in strong_spans:
        found.append(_Anchor(start, True))
    for match in _HEADER.finditer(text):
        strong = _is_contribution_heading(_line_containing(text, match.start()))
        near_strong = any(start - 40 <= match.start() <= end + 40 for start, end in strong_spans)
        if near_strong and not strong:
            continue
        found.append(_Anchor(match.start(), strong or near_strong))
    found.sort(key=lambda anchor: (anchor.start, 0 if anchor.strong else 1))
    deduped: list[_Anchor] = []
    for anchor in found:
        if deduped and anchor.start - deduped[-1].start < 80:
            if anchor.strong and not deduped[-1].strong:
                deduped[-1] = anchor
            continue
        deduped.append(anchor)
    return deduped


def _lead_before(text: str, pos: int) -> bool:
    if _STRONG_LEAD.search(text, 0, pos):
        return True
    cursor = 0
    while cursor < pos:
        newline = text.find("\n", cursor)
        line_end = len(text) if newline < 0 else newline
        if _is_contribution_heading(text[cursor:line_end]):
            return True
        if newline < 0:
            break
        cursor = newline + 1
    return False


def _caption_continues(line: str, *, mask_we_items: bool) -> bool:
    stripped = line.strip()
    if not stripped or _STRONG_LEAD.search(stripped) or _is_contribution_heading(line):
        return False
    if _line_ends_window(line, line_offset=_GRACE + 1, anchor=0):
        return False
    if stripped[:1].islower():
        return True
    item = _LIST_ITEM_LINE.match(stripped)
    if not item:
        return False
    if _CLAIM_LINE.match(item.group(1).strip()):
        return mask_we_items
    return True


def _caption_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for match in _CAPTION_START.finditer(text):
        start = match.start()
        line_end = text.find("\n", match.end())
        if line_end < 0:
            line_end = len(text)
        lead = _STRONG_LEAD.search(text, match.end(), line_end)
        if lead:
            spans.append((start, lead.start()))
            continue
        end = line_end
        pos = line_end + 1
        mask_we_items = not _lead_before(text, start)
        while pos < len(text) and end - start < 2000:
            newline = text.find("\n", pos)
            next_end = len(text) if newline < 0 else newline
            if not _caption_continues(text[pos:next_end], mask_we_items=mask_we_items):
                break
            end = next_end
            if newline < 0:
                break
            pos = newline + 1
        spans.append((start, end))
    return _merge_spans(spans)


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not spans:
        return []
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            continue
        merged.append((start, end))
    return merged


def _mask_spans(text: str, spans: list[tuple[int, int]]) -> str:
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        for index in range(max(0, start), min(len(chars), end)):
            if chars[index] != "\n":
                chars[index] = " "
    return "".join(chars)


def _gap_breaks(gap: str, *, consecutive: bool = False) -> bool:
    """A heading between markers starts a new list.

    Consecutive indexes stay one list when the line in between is only a
    contribution label (``Method``) or a running header. A hard section
    (``Related Work``, ``References``) still splits, as does a blank line
    whose next paragraph introduces another list with a colon.
    """
    if _STRONG_LEAD.search(gap):
        return True
    paragraphs = re.split(r"\n\s*\n", gap)
    if len(paragraphs) >= 2 and paragraphs[-1].strip().endswith(":"):
        return True
    if any(_is_hard_heading(line) for line in gap.splitlines()):
        return True
    if consecutive:
        return False
    cursor = 0
    while cursor < len(gap):
        newline = gap.find("\n", cursor)
        line_end = len(gap) if newline < 0 else newline
        if _line_ends_item(gap[cursor:line_end]):
            return True
        if newline < 0:
            break
        cursor = newline + 1
    return False


def _marker_index(kind: str, match: re.Match[str]) -> int | None:
    if kind == "bullet":
        return None
    raw = match.group(1)
    if kind == "roman" or re.fullmatch(r"[ivx]+", raw, re.I):
        return _ROMAN_VALUES.get(raw.lower())
    return int(raw)


def _runs(kind: str, matches: list[re.Match[str]], window: str) -> list[list[re.Match[str]]]:
    runs: list[list[re.Match[str]]] = []
    current: list[re.Match[str]] = []
    seen: set[int] = set()
    previous: re.Match[str] | None = None
    ordered = kind in {"bullet", "sec"}
    for match in matches:
        if previous is not None:
            prev_index = None if ordered else _marker_index(kind, previous)
            next_index = None if ordered else _marker_index(kind, match)
            consecutive = ordered or (
                prev_index is not None and next_index is not None and next_index == prev_index + 1
            )
            if _gap_breaks(window[previous.end() : match.start()], consecutive=consecutive):
                if current:
                    runs.append(current)
                current = []
                seen = set()
        if ordered:
            current.append(match)
            previous = match
            continue
        index = _marker_index(kind, match)
        if index is None or index < 1 or index > _MAX_INDEX:
            previous = match
            continue
        if current and index == 1 and 1 in seen:
            runs.append(current)
            current = []
            seen = set()
        if index in seen:
            previous = match
            continue
        seen.add(index)
        current.append(match)
        previous = match
    if current:
        runs.append(current)
    return runs


def _region_end(window: str, start: int, fallback: int) -> int:
    end = fallback
    cursor = start
    while cursor < end:
        newline = window.find("\n", cursor)
        if newline < 0 or newline >= end:
            break
        line_start = newline + 1
        if line_start >= end:
            break
        line_break = window.find("\n", line_start)
        line_end = end if line_break < 0 else min(line_break, end)
        if _line_ends_item(window[line_start:line_end]):
            return line_start
        cursor = line_start
    lead = _STRONG_LEAD.search(window, start, end)
    if lead:
        end = lead.start()
    return end


def _trim_list_introducer(region: str) -> str:
    """Drop a trailing paragraph that only introduces the next numbered list."""
    parts = re.split(r"\n\s*\n", region)
    if len(parts) < 2:
        return region
    tail = parts[-1].strip()
    if tail.endswith(":") or re.search(r"(?i)\bwhere$", tail):
        return "\n\n".join(parts[:-1])
    return region


def _clean_body(region: str) -> str:
    kept: list[str] = []
    for line in region.splitlines():
        stripped = line.strip()
        if not stripped:
            kept.append("")
            continue
        if _FURNITURE.match(stripped) or _is_running_header(stripped):
            continue
        kept.append(_margin_stripped(stripped))
    body = _TRAILING_HEADING.sub("", _collapse(_trim_list_introducer("\n".join(kept)))).strip(" ;.")
    return _TRAILING_HEADING.sub("", body).strip()


def _claim_items(items: list[dict[str, object]]) -> int:
    return sum(1 for item in items if _CLAIM_CUE.search(str(item.get("text", ""))))


def _is_math_list(items: list[dict[str, object]]) -> bool:
    """Definitions, loss lines, and f(x) = exp(...) examples are not claims."""
    if _claim_items(items):
        return False
    blob = " ".join(str(item.get("text", "")) for item in items)
    if _MATH_MARK.search(blob):
        return True
    greek = len(_GREEK.findall(blob))
    names = len(_MATH_NAME.findall(blob))
    equals = blob.count("=") + blob.count("∈") + blob.count("{")
    if greek and equals:
        return True
    return names >= 1 and equals >= 2


def _instruction_list(items: list[dict[str, object]]) -> bool:
    """Sample / update / repeat steps are a procedure, not the claim list."""
    if _claim_items(items):
        return False
    hits = sum(1 for item in items if _IMPERATIVE.match(str(item.get("text", "")).strip()))
    return hits > 0 and hits * 2 >= len(items)


def _after_where(text: str, pos: int) -> bool:
    pre = text[max(0, pos - 180) : pos]
    return re.search(r"(?i)\bwhere\b", pre[-90:]) is not None


def _items_from_run(
    kind: str,
    run: list[re.Match[str]],
    matches: list[re.Match[str]],
    window: str,
    *,
    require_start: bool = True,
) -> list[dict[str, object]]:
    found: dict[int, dict[str, object]] = {}
    for ordinal, match in enumerate(run, start=1):
        index = ordinal if kind in {"bullet", "sec"} else _marker_index(kind, match)
        if index is None:
            continue
        later = [item.start() for item in matches if item.start() > match.start()]
        fallback = later[0] if later else len(window)
        region = window[match.end() : _region_end(window, match.end(), fallback)]
        body = _clean_body(region)
        # The lead-in already says this is item 1. A short or lowercase first
        # sentence must not throw away the rest of the numbering.
        lead_item = (
            index == 1
            and _lead_before(window, match.start())
            and len(body) >= 8
            and (_CLAIM_CUE.search(body) is not None or _looks_like_claim(body))
        )
        if (len(body) < 24 or not _accept_numbered_body(body)) and not lead_item:
            continue
        found[index] = {"index": index, "text": body[:600], "_pos": match.start()}
    if not found:
        return []
    expected = 1 if require_start else min(found)
    if expected not in found:
        return []
    items: list[dict[str, object]] = []
    while expected in found:
        items.append(found[expected])
        expected += 1
    return items


def _ordinal_clause(window: str, match: re.Match[str]) -> bool:
    before = window[: match.start()]
    if before and re.search(r"(?:^|[\n.!?;:])\s*$", before) is None:
        return False
    after = window[match.end() :]
    word = re.match(r"\s*[,:]?\s+([A-Za-z]+)", after)
    if word is None or word.group(1).lower() in _ORDINAL_SKIP_NEXT:
        return False
    return True


def _ordinal_lists(window: str) -> list[list[dict[str, object]]]:
    """First / Second / Finally lists, only as a clause-initial sequence."""
    marks = [match for match in _ORDINAL.finditer(window) if _ordinal_clause(window, match)]
    if len(marks) < 2:
        return []
    lists: list[list[dict[str, object]]] = []
    run: list[tuple[int, re.Match[str]]] = []

    def close() -> None:
        nonlocal run
        if len(run) >= 2 and run[0][0] == 1:
            items: list[dict[str, object]] = []
            for index, match in run:
                later = [item[1].start() for item in run if item[1].start() > match.start()]
                fallback = later[0] if later else len(window)
                body_at = match.end()
                skipped = re.match(r"\s*[,:]?\s*", window[body_at:fallback])
                if skipped:
                    body_at += skipped.end()
                region = window[body_at : _region_end(window, body_at, fallback)]
                body = _clean_body(region)
                if len(body) < 24 or not _accept_numbered_body(body):
                    break
                items.append(
                    {
                        "index": index,
                        "text": body[:600],
                        "_pos": match.start(),
                        "_ordinal": True,
                        "_kind": "ordinal",
                    }
                )
            if len(items) >= 2 and items[0]["index"] == 1:
                lists.append(items)
        run = []

    for match in marks:
        token = match.group(1).lower()
        previous = run[-1][0] if run else None
        index = previous + 1 if token in {"finally", "lastly"} and previous is not None else _ORDINAL_INDEX.get(token)
        if index is None or index < 1 or index > _MAX_INDEX:
            continue
        if run and _gap_breaks(window[run[-1][1].end() : match.start()], consecutive=index == previous + 1 if previous else False):
            close()
            previous = None
        if not run and index != 1:
            continue
        if run and previous is not None and index != previous + 1:
            close()
            if index != 1:
                continue
        run.append((index, match))
    close()
    return lists


def _lists_from_text(window: str, *, require_start: bool = True) -> list[list[dict[str, object]]]:
    lists: list[list[dict[str, object]]] = []
    for kind, pattern in (
        ("paren", _PAREN),
        ("sec", _SEC),
        ("dotted", _DOTTED),
        ("roman", _ROMAN),
        ("bullet", _BULLET),
    ):
        matches = list(pattern.finditer(window))
        if kind == "dotted":
            matches = [match for match in matches if not _dotted_continuation(window, match)]
        if len(matches) < (2 if require_start else 1):
            continue
        for run in _runs(kind, matches, window):
            items = _items_from_run(kind, run, matches, window, require_start=require_start)
            minimum = 2 if require_start else 1
            if len(items) >= minimum:
                items[0]["_kind"] = kind
                lists.append(items)
    if require_start:
        lists.extend(_ordinal_lists(window))
    return lists


def _in_regions(pos: int, regions: list[tuple[int, int]]) -> bool:
    return any(start <= pos < end for start, end in regions)


def _public_items(items: list[dict[str, object]]) -> list[dict[str, object]]:
    return [{"index": item["index"], "text": item["text"]} for item in items]


def _pack(
    items: list[dict[str, object]],
    *,
    position: int,
    distance: int,
    strong: bool,
    intro: tuple[int, int] | None,
) -> dict[str, object]:
    return {
        "items": _public_items(items),
        "strong": strong,
        "in_introduction": bool(intro and intro[0] <= position < intro[1]),
        "kind": str(items[0].get("_kind") or ""),
        "distance": distance,
        "pos": position,
    }


def _plain_lists(lists: list[list[dict[str, object]]]) -> list[list[dict[str, object]]]:
    plain = [items for items in lists if not items[0].get("_ordinal")]
    return plain or lists


def _collect(text: str, masked: str, anchors: list[_Anchor], intro: tuple[int, int] | None) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    for anchor in anchors:
        end = _window_end(text, anchor.start)
        window = masked[anchor.start : end]
        lists = _plain_lists(_lists_from_text(window))
        if not lists:
            continue
        if not anchor.strong and all(items[0].get("_ordinal") for items in lists):
            continue
        for items in lists:
            if items[0].get("_ordinal") and not anchor.strong:
                continue
            position = anchor.start + int(items[0]["_pos"])
            found.append(
                _pack(
                    items,
                    position=position,
                    distance=int(items[0]["_pos"]),
                    strong=anchor.strong,
                    intro=intro,
                )
            )
    return found


def _introduction_lists(text: str, masked: str, intro: tuple[int, int]) -> list[dict[str, object]]:
    """Lists inside the introduction, including one that precedes the word contribution."""
    window = masked[intro[0] : intro[1]]
    found: list[dict[str, object]] = []
    for items in _plain_lists(_lists_from_text(window)):
        if items[0].get("_ordinal"):
            pos = intro[0] + int(items[0]["_pos"])
            if _STRONG_LEAD.search(text[max(0, pos - 500) : pos]) is None:
                continue
        position = intro[0] + int(items[0]["_pos"])
        found.append(
            _pack(
                items,
                position=position,
                distance=int(items[0]["_pos"]),
                strong=_lead_before(text, position),
                intro=intro,
            )
        )
    return found


def _candidate_ok(candidate: dict[str, object], text: str) -> bool:
    items = candidate["items"]
    if not isinstance(items, list) or len(items) < 2:
        return False
    distance = int(candidate.get("distance", 0))
    if not candidate.get("in_introduction") and distance > _NEAR:
        return False
    pos = int(candidate.get("pos", 0))
    if _after_where(text, pos) and _claim_items(items) == 0:
        return False
    if _is_math_list(items) or _instruction_list(items):
        return False
    return True


def _rank(candidate: dict[str, object]) -> tuple[int, int, int, int, int, int]:
    """Prefer claim-like items, then the introduction, then a longer list.

    A later paragraph of "X can ..., Moreover, X ..." loses to a list whose
    items say propose, introduce, present, show, or release. Length is only
    the tie break, so a longer feature list does not replace a shorter claim
    list, and a longer claim list still beats a shorter one with the same cues.
    """
    items = candidate["items"]
    if not isinstance(items, list):
        return (0, 0, 0, 0, 0, 0)
    return (
        _claim_items(items),
        1 if candidate.get("in_introduction") else 0,
        1 if candidate.get("strong") else 0,
        len(items),
        -sum(1 for item in items if _IMPERATIVE.match(str(item.get("text", "")).strip())),
        -int(candidate.get("distance", 0)),
    )


def _candidates_from_stream(stream: str) -> list[dict[str, object]]:
    text = _dehyphenate(stream)
    if not text.strip():
        return []
    masked = _mask_spans(text, _caption_spans(text))
    intro = _introduction_span(text)
    front_end = intro[1] if intro else _window_end(text, 0)
    regions = [(0, front_end), *_contribution_regions(text, front_end)]
    anchors = _anchors(masked)
    primary = [anchor for anchor in anchors if _in_regions(anchor.start, regions)]
    found = _collect(text, masked, primary, intro)
    if not found:
        found = _collect(text, masked, anchors, intro)
    if intro is not None:
        found.extend(_introduction_lists(text, masked, intro))
    return [candidate for candidate in found if _candidate_ok(candidate, text)]


def _column_cells(line: str) -> tuple[str, str, bool]:
    """Split one pdftotext line into left and right cells.

    A margin line number is its own gap and is not a column. The column gutter
    is the widest remaining gap. Indentation is not a gutter.
    """
    gaps = list(_COLUMN_GAP.finditer(line))
    if not gaps:
        return line.strip(), "", False

    def ignored(gap: re.Match[str]) -> bool:
        left = line[: gap.start()].strip()
        return not left or re.fullmatch(r"\d{1,4}", left) is not None

    content = [gap for gap in gaps if not ignored(gap)]
    if not content:
        return line[gaps[-1].end() :].strip(), "", False
    width = max(gap.end() - gap.start() for gap in content)
    gutter = [gap for gap in content if gap.end() - gap.start() == width][-1]
    left = re.sub(r"^\s*\d{1,4}\s+", "", line[: gutter.start()]).strip()
    right = line[gutter.end() :].strip()
    # The other column beside a section heading is not the next contribution.
    if _is_hard_heading(left) or _is_running_header(left):
        right = ""
    return left, right, True


def _split_columns(text: str) -> tuple[str, str, bool]:
    """Left and right cells when several lines have a wide column gap."""
    left: list[str] = []
    right: list[str] = []
    gaps = 0
    for line in text.splitlines():
        left_cell, right_cell, split = _column_cells(line)
        if split:
            gaps += 1
        left.append(left_cell)
        right.append(right_cell)
    if gaps < 2:
        return text, "", False
    return "\n".join(left), "\n".join(right), True


def _merge_item_ok(text: str) -> bool:
    """A right-column continuation has to be a claim, not a lowercase caption step."""
    if not text or text[0].islower():
        return False
    return _accept_numbered_body(text)


def _chains_for_merge(text: str) -> list[tuple[str, list[dict[str, object]]]]:
    cleaned = _dehyphenate(text)
    if not cleaned.strip():
        return []
    masked = _mask_spans(cleaned, _caption_spans(cleaned))
    chains: list[tuple[str, list[dict[str, object]]]] = []
    for items in _lists_from_text(masked, require_start=False):
        if not items or items[0].get("_ordinal"):
            continue
        pos = int(items[0]["_pos"])
        pre = masked[max(0, pos - 180) : pos]
        if re.search(r"(?i)\b(?:figure|fig\.|table|tab\.)\s*\d", pre):
            continue
        chains.append((str(items[0].get("_kind") or ""), items))
    return chains


def _merged_column_candidates(
    left_found: list[dict[str, object]], right_text: str
) -> list[dict[str, object]]:
    """Append a right-column list that continues the left column's indexes."""
    if not left_found or not right_text.strip():
        return []
    chains = _chains_for_merge(right_text)
    merged: list[dict[str, object]] = []
    for cand in left_found:
        items = cand["items"]
        if not isinstance(items, list) or not items:
            continue
        kind = str(cand.get("kind") or "")
        if not kind or kind == "ordinal":
            continue
        last = int(items[-1]["index"])
        for rkind, ritems in chains:
            if rkind != kind or not ritems or int(ritems[0]["index"]) != last + 1:
                continue
            if not all(_merge_item_ok(str(item["text"])) for item in ritems):
                continue
            combined = list(items) + _public_items(ritems)
            merged.append(
                {
                    "items": combined,
                    "strong": cand["strong"],
                    "in_introduction": cand["in_introduction"],
                    "kind": kind,
                    "distance": cand.get("distance", 0),
                    "pos": cand.get("pos", 0),
                }
            )
    return merged


def _claim_lists_from_stream(
    stream: str, *, strong: bool, in_introduction: bool
) -> list[dict[str, object]]:
    """Numbered claim lists that share a lead-in printed in the other column."""
    text = _dehyphenate(stream)
    if not text.strip():
        return []
    masked = _mask_spans(text, _caption_spans(text))
    found: list[dict[str, object]] = []
    for items in _plain_lists(_lists_from_text(masked)):
        if items[0].get("_ordinal"):
            continue
        public = _public_items(items)
        if _claim_items(public) == 0 or _is_math_list(public) or _instruction_list(public):
            continue
        found.append(
            {
                "items": public,
                "strong": strong,
                "in_introduction": in_introduction,
                "kind": str(items[0].get("_kind") or ""),
                "distance": int(items[0]["_pos"]),
                "pos": int(items[0]["_pos"]),
            }
        )
    return found


def extract_listed_contributions(text: str) -> list[dict[str, object]]:
    """Return [{index, text}, ...] for numbered contributions, else []."""
    if not text.strip():
        return []
    left, right, multi = _split_columns(text)
    candidates: list[dict[str, object]] = []
    if multi:
        left_found = _candidates_from_stream(left)
        candidates.extend(_merged_column_candidates(left_found, right))
        candidates.extend(left_found)
        if right.strip():
            candidates.extend(_candidates_from_stream(right))
            if any(cand.get("strong") or cand.get("in_introduction") for cand in left_found):
                candidates.extend(
                    _claim_lists_from_stream(
                        right,
                        strong=any(cand.get("strong") for cand in left_found),
                        in_introduction=any(cand.get("in_introduction") for cand in left_found),
                    )
                )
        if not candidates:
            candidates.extend(_candidates_from_stream(text))
    else:
        for stream in _column_streams(text):
            candidates.extend(_candidates_from_stream(stream))
    candidates = [
        candidate
        for candidate in candidates
        if isinstance(candidate.get("items"), list)
        and not _is_math_list(candidate["items"])
        and not _instruction_list(candidate["items"])
    ]
    if not candidates:
        return []
    best = max(candidates, key=_rank)
    items = best["items"]
    if not isinstance(items, list):
        return []
    return items
