"""Author-facing feedback from the optional grounded forecast review."""

import re
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from .anchors import normalize_forecast_seat

if TYPE_CHECKING:
    from .model_exec import ForecastJudgment


GROUNDED_WEAKNESSES = """Keep the original diagnosis, then add one short fix. Each reviewer writes up to two weaknesses. The first sentence of every weakness is only that diagnosis: the specific flaw, with no remedy and no quotation in the sentence. Keep a second distinct concern when the reviewer has one. Do not drop it to lengthen the first, and do not drop a concern because the manuscript mentions a partial mitigation. State the gap that remains.

After both diagnoses are written, add one short fix to the last weakness only. That sentence asks for the smallest change, check, or narrowed claim that would resolve the gap, and it names the heading, table, or other printed label when one is available. End that same last string with <quote>one short distinctive passage copied exactly from the manuscript, at most 20 words, no ellipses</quote>. Earlier weaknesses are the diagnosis alone: no fix and no quote. Each weakness is still a single JSON string."""

# PDF extraction joins pages with this marker. A quote may cross it.
_PAGE_MARKER = re.compile(r"\[Page \d+\]")


class ForecastFeedbackReport(NamedTuple):
    """Counts for one feedback file. `dropped` lists quoted weaknesses that did not resolve."""

    dropped: list[str]
    located: int
    quoted: int
    diagnosis_only: int


def _drop_pattern(text: str, pattern: re.Pattern[str]) -> tuple[str, list[int]]:
    chars: list[str] = []
    origins: list[int] = []
    cursor = 0
    for match in pattern.finditer(text):
        for index in range(cursor, match.start()):
            chars.append(text[index])
            origins.append(index)
        cursor = match.end()
    for index in range(cursor, len(text)):
        chars.append(text[index])
        origins.append(index)
    return "".join(chars), origins


def _match_surface(text: str) -> tuple[str, list[int]]:
    """Case-folded text with page markers removed, and an origin for each character.

    Ligatures, line-break hyphens, dashes, and curly quotes are folded the same
    way as excerpt location. The match itself is case-insensitive.
    """
    from .model_exec import _normalize_with_origins

    stripped, strip_origins = _drop_pattern(text, _PAGE_MARKER)
    normalized, norm_origins = _normalize_with_origins(stripped)
    folded: list[str] = []
    origins: list[int] = []
    for index, char in enumerate(normalized):
        for out in char.casefold():
            folded.append(out)
            origins.append(strip_origins[norm_origins[index]])
    return "".join(folded), origins


def _quote_keeps_value(excerpt: str, source: str, start: int, end: int) -> bool:
    """True when the span does not cut or drop a sign, decimal, percent, or unit.

    A `[Page N]` marker inside the span is extraction furniture, not a value
    the quote was required to copy.
    """
    from .model_exec import _cuts_numeric_expression, _numeric_literal_key, _splits_number

    if _cuts_numeric_expression(source, start, end) or _splits_number(source, start) or _splits_number(source, end):
        return False
    visible = _PAGE_MARKER.sub(" ", source[start:end])
    return _numeric_literal_key(excerpt) == _numeric_literal_key(visible)


def _surface_spans(excerpt: str, source: str) -> list[tuple[int, int]]:
    from .model_exec import _flex_spans

    needle, _needle_origins = _match_surface(excerpt.strip())
    haystack, origins = _match_surface(source)
    if not needle or not origins:
        return []
    found: list[tuple[int, int]] = []
    for start, end in _flex_spans(needle, haystack):
        if end <= start or end > len(origins):
            continue
        origin = (origins[start], origins[end - 1] + 1)
        if _quote_keeps_value(excerpt, source, origin[0], origin[1]):
            found.append(origin)
    return list(dict.fromkeys(found))


def _choose_span(
    spans: list[tuple[int, int]], manuscript: str, shown_source: str
) -> tuple[int, int] | None:
    """Earliest span that sits in the text the reviewer was shown, else the earliest span."""
    if not spans:
        return None
    if shown_source:
        region = manuscript.find(shown_source)
        if region >= 0:
            limit = region + len(shown_source)
            visible = [span for span in spans if region <= span[0] and span[1] <= limit]
            if visible:
                return visible[0]
    return spans[0]


def locate_weakness(weakness: str, manuscript: str, shown_source: str) -> tuple[str, int, int] | None:
    """Return the comment and source offsets of its quote.

    Whitespace, case, ligatures, line-break hyphens, dashes, curly quotes, and
    `[Page N]` markers may differ. A quote that drops a sign, decimal, percent,
    exponent, comparison, or unit does not resolve. The quote must occur in the
    text the reviewer was shown. A sentence that also appears elsewhere resolves
    to the earliest shown copy.
    """
    comment, marker, tail = weakness.partition("<quote>")
    excerpt, closing, rest = tail.partition("</quote>")
    words = excerpt.split()
    if not (comment.strip() and marker and words and closing) or rest.strip() not in {"", "."}:
        return None
    if not _surface_spans(excerpt, shown_source):
        return None
    chosen = _choose_span(_surface_spans(excerpt, manuscript), manuscript, shown_source)
    if chosen is None:
        return None
    start, end = chosen
    return " ".join(comment.split()), start, end


def _quoted(weakness: str) -> bool:
    return "<quote>" in weakness or "</quote>" in weakness


def write_forecast_feedback(
    path: Path, panels: list["ForecastJudgment"], manuscript: str, shown_source: str
) -> ForecastFeedbackReport:
    """Write diagnoses and located quotes.

    A weakness with no quote tags is a diagnosis and is not part of the location
    rate. A quote is a fact check: it is kept when it is one continuous passage
    visible to the reviewer. A repeated sentence resolves to the earliest shown
    copy. Assessing whether the quote supports the criticism stays with the reader.
    """
    lines = ["Forecast review feedback", ""]
    dropped: list[str] = []
    quoted_dropped = 0
    quoted = 0
    diagnosis_only = 0
    located_count = 0
    for panel_no, panel in enumerate(panels, 1):
        for seat_no, review in enumerate(panel.reviews, 1):
            role = normalize_forecast_seat(review.reviewer) or f"reviewer {seat_no}"
            for point_no, weakness in enumerate(review.weaknesses, 1):
                item_id = f"P{panel_no}-R{seat_no}-W{point_no}"
                if not _quoted(weakness):
                    comment = " ".join(weakness.split())
                    if not comment:
                        dropped.append(item_id)
                        continue
                    diagnosis_only += 1
                    lines.extend([f"Panel {panel_no}, {role} (diagnosis)", comment, ""])
                    continue
                quoted += 1
                located = locate_weakness(weakness, manuscript, shown_source)
                if located is None:
                    quoted_dropped += 1
                    dropped.append(item_id)
                    continue
                comment, start, end = located
                located_count += 1
                first_line = manuscript.count("\n", 0, start) + 1
                last_line = first_line + manuscript.count("\n", start, end)
                location = f"line {first_line}" if first_line == last_line else f"lines {first_line}–{last_line}"
                excerpt = " ".join(manuscript[start:end].split())
                lines.extend([
                    f"Panel {panel_no}, {role} ({location}, characters {start}–{end})",
                    comment,
                    f"Manuscript: {excerpt}",
                    "",
                ])
    lines.append(
        f"Located {located_count} of {quoted} quoted weaknesses ({diagnosis_only} diagnosis-only)."
    )
    if quoted_dropped:
        noun = "weakness" if quoted_dropped == 1 else "weaknesses"
        lines.append(f"Dropped {quoted_dropped} quoted {noun}.")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ForecastFeedbackReport(dropped, located_count, quoted, diagnosis_only)
