"""Extract author-listed contributions so review and retrieval can be per-item.

The list that becomes C1–Cn is chosen with structural checks only: a caption
label, a contribution lead-in, a section heading, item order, and whether an
item starts with "We ". Whether a sentence is actually a contribution is left
to the review harness.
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
_PAREN = re.compile(r"\((\d{1,2})\)\s+")
_DOTTED = re.compile(r"(?m)^\s*(\d{1,2})[.)]\s+")
_ROMAN = re.compile(r"\(([ivx]+)\)\s+", re.IGNORECASE)
_BULLET = re.compile(r"(?m)^\s*[•●▪\-–]\s+")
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
    r"(?:(?:\d{1,2}(?:\.\d+)*|[IVX]{1,4})[.)][ \t]+)?"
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
# Headings that end one contribution item without ending the scan. The
# introduction often follows an abstract list and holds another list.
_ITEM_HEADINGS = frozenset({"introduction", "abstract", "overview"})
_BOUNDARY_TITLES = frozenset(
    {
        "related work",
        "related works",
        "related-work",
        "methodology",
        "methods",
        "method",
        "experiments",
        "experiment",
        "preliminaries",
        "background",
        "conclusion",
        "conclusions",
        "discussion",
        "approach",
        "results",
        "result",
        "evaluation",
        "implementation",
        "appendix",
        "appendices",
        "references",
        "bibliography",
        "acknowledgements",
        "acknowledgments",
        "limitations",
        "limitation",
        "prior work",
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
    Short or mostly-uppercase fragments stay excluded so equation numbers and
    headings inside the same window are not promoted to contributions.
    """
    if _looks_like_claim(body) or (body[:1].islower() if body else False):
        return True
    if re.match(r"^(a|an|the|our|we|this|support)\b", body, re.I):
        return True
    words = re.findall(r"[A-Za-z][A-Za-z'-]+", body)
    if len(words) < 8:
        return False
    letters = [ch for ch in body if ch.isalpha()]
    if not letters:
        return False
    upper_ratio = sum(ch.isupper() for ch in letters) / len(letters)
    return upper_ratio <= 0.6


def _heading_title(line: str) -> str:
    stripped = re.sub(r"^#{1,6}\s+", "", line.strip())
    stripped = re.sub(
        r"^(?:\d{1,2}(?:\.\d+)*[.)]?|[IVX]{1,4}[.)])\s+",
        "",
        stripped,
        count=1,
        flags=re.IGNORECASE,
    )
    return stripped.strip()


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
    """A heading ends the current item even when the scan continues past it."""
    if _line_ends_window(line, line_offset=_GRACE + 1, anchor=0):
        return True
    stripped = line.strip()
    if not stripped:
        return False
    numbered = _NUMBERED_HEAD.match(stripped)
    title = numbered.group(1) if numbered else _heading_title(stripped)
    cleaned = title.strip().rstrip(":.")
    return _is_heading_shaped(cleaned) and cleaned.casefold() in _ITEM_HEADINGS


def _line_ends_window(line: str, *, line_offset: int, anchor: int) -> bool:
    """A section heading ends the contribution window.

    Numbered headings such as ``2. Related Work`` always end it. An unnumbered
    ``Methods are described below.`` still ends it, except in the first 120
    characters, which the previous extractor ignored.
    """
    stripped = line.strip()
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


def _window_end(text: str, anchor: int) -> int:
    hard = min(len(text), anchor + _WINDOW)
    newline = text.find("\n", anchor)
    pos = newline + 1 if newline != -1 and newline + 1 < hard else hard
    while pos < hard:
        newline = text.find("\n", pos)
        line_end = hard if newline == -1 or newline > hard else newline
        if _line_ends_window(text[pos:line_end], line_offset=pos, anchor=anchor):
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


def _gap_breaks(gap: str) -> bool:
    if _STRONG_LEAD.search(gap):
        return True
    paragraphs = re.split(r"\n\s*\n", gap)
    if len(paragraphs) >= 2 and paragraphs[-1].strip().endswith(":"):
        return True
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
    for match in matches:
        if previous is not None and _gap_breaks(window[previous.end() : match.start()]):
            if current:
                runs.append(current)
            current = []
            seen = set()
        if kind == "bullet":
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
    if len(parts) >= 2 and parts[-1].strip().endswith(":"):
        return "\n\n".join(parts[:-1])
    return region


def _clean_body(region: str) -> str:
    body = _TRAILING_HEADING.sub("", _collapse(_trim_list_introducer(region))).strip(" ;.")
    return _TRAILING_HEADING.sub("", body).strip()


def _items_from_run(
    kind: str,
    run: list[re.Match[str]],
    matches: list[re.Match[str]],
    window: str,
) -> list[dict[str, object]]:
    found: dict[int, dict[str, object]] = {}
    for ordinal, match in enumerate(run, start=1):
        index = ordinal if kind == "bullet" else _marker_index(kind, match)
        if index is None:
            continue
        later = [item.start() for item in matches if item.start() > match.start()]
        fallback = later[0] if later else len(window)
        region = window[match.end() : _region_end(window, match.end(), fallback)]
        body = _clean_body(region)
        if len(body) < 24 or not _accept_numbered_body(body):
            continue
        found[index] = {"index": index, "text": body[:600], "_pos": match.start()}
    items: list[dict[str, object]] = []
    expected = 1
    while expected in found:
        items.append(found[expected])
        expected += 1
    return items


def _lists_from_text(window: str) -> list[list[dict[str, object]]]:
    lists: list[list[dict[str, object]]] = []
    for kind, pattern in (
        ("paren", _PAREN),
        ("dotted", _DOTTED),
        ("roman", _ROMAN),
        ("bullet", _BULLET),
    ):
        matches = list(pattern.finditer(window))
        if len(matches) < 2:
            continue
        for run in _runs(kind, matches, window):
            items = _items_from_run(kind, run, matches, window)
            if len(items) >= 2:
                lists.append(items)
    return lists


def _in_regions(pos: int, regions: list[tuple[int, int]]) -> bool:
    return any(start <= pos < end for start, end in regions)


def _collect(text: str, masked: str, anchors: list[_Anchor], intro: tuple[int, int] | None) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    for anchor in anchors:
        end = _window_end(text, anchor.start)
        lists = _lists_from_text(masked[anchor.start : end])
        if not lists:
            continue
        if anchor.strong:
            lists = [min(lists, key=lambda items: int(items[0]["_pos"]))]
        for items in lists:
            position = anchor.start + int(items[0]["_pos"])
            public = [{"index": item["index"], "text": item["text"]} for item in items]
            found.append(
                {
                    "items": public,
                    "strong": anchor.strong,
                    "in_introduction": bool(intro and intro[0] <= position < intro[1]),
                }
            )
    return found


def _rank(candidate: dict[str, object]) -> tuple[int, int, int, int, int, int]:
    """Prefer an introduction lead-in, then claim verbs, then list length.

    ``strong`` is a "contributions are/include:" lead-in or a Contributions
    heading. Inside that window only the first list is kept, so a later
    procedure cannot outrank it. Among the remaining lists, items that start
    with "We " outrank a longer list.
    """
    items = candidate["items"]
    if not isinstance(items, list):
        return (0, 0, 0, 0, 0, 0)
    we = sum(str(item["text"]).lower().startswith("we ") for item in items)
    count = len(items)
    strong = 1 if candidate["strong"] else 0
    intro = 1 if candidate["in_introduction"] else 0
    return (
        1 if strong and intro else 0,
        strong,
        intro,
        we,
        1 if count in {3, 4} else 0,
        count,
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
    if found:
        return found
    return _collect(text, masked, anchors, intro)


def extract_listed_contributions(text: str) -> list[dict[str, object]]:
    """Return [{index, text}, ...] for numbered contributions, else []."""
    if not text.strip():
        return []
    candidates: list[dict[str, object]] = []
    for stream in _column_streams(text):
        candidates.extend(_candidates_from_stream(stream))
    if not candidates:
        return []
    best = max(candidates, key=_rank)
    items = best["items"]
    if not isinstance(items, list):
        return []
    return items
