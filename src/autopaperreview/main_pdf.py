"""Manuscript text from a PDF, optionally cut to the main paper.

``read_manuscript_pdf`` extracts every page in reading order, removes page
furniture (running headers and margin line numbers), puts a captioned numeric
table back into rows when that does not add or drop tokens, and joins the
pages with ``[Page N]`` markers. With ``main_only`` it also finds where the
main paper ends and keeps only those pages: the body and the reference list,
without the appendix or supplementary material that follows.

The main paper ends at, in this order:

1. an explicit page range (``main_pages``, such as ``1-10``);
2. the PDF outline: an entry titled Appendix or Supplementary Material, or
   the first top-level entry after the reference list;
3. an appendix heading in the text, at or after the reference list.

When none of them finds an appendix, every page is kept and ``detection`` is
``none``. When the appendix starts partway down a page, that page stays in the
PDF and its text is cut at the heading.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .hashing import sha256_file

SOURCE_PDF_SCHEMA = "apr-source-pdf-v1"
# The appendix starts "inside" a page when this much text precedes its heading there.
MIN_BODY_CHARS_BEFORE_HEADING = 200
# A running header or footer is a line in the top or bottom window of most pages.
RUNNING_WINDOW = 6
RUNNING_LINE_SHARE = 0.8
RUNNING_LINE_MIN_PAGES = 4
# Text-only fallback: a run this long is a ruler even with no word positions.
LINE_NUMBER_MIN_PER_PAGE = 20
# With word positions, a fragment of this many 3–4 digit values is still a ruler.
_RULER_MIN_RUN = 4
# A normal ruler steps by 1, or by a few lines. A larger step is a figure gap.
_RULER_MAX_STEP = 5
_RULER_MAX_GAP = 20
# A ruler sits this far from body text, in its own x column.
_RULER_TEXT_GAP = 8.0
_MARGIN_COLUMN_X = 12.0
# Outer band, plus a wider side zone for line numbers that sit just inside it.
_MARGIN_BAND = 0.08
_RULER_SIDE_FRACTION = 0.25
HEADING_MAX_CHARS = 80

_REFERENCES_LINE = re.compile(r"^(?:\d+\.?\s+|[A-Z]\.\s+)?(?i:r\s?eferences|b\s?ibliography)$")
_APPENDIX_WORD = re.compile(
    r"^(?:[A-Z]\.?\s+)?(?i:appendix|appendices|supplementary|supplemental)\b"
)
# "A. Extra results" or "A Extra results" near the top of a page after the reference list.
_LETTER_HEADING = re.compile(r"^A\.?\s+[A-Z][^,]{2,78}$")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_LINE_NUMBER = re.compile(r"^\d{3,4}$")
_HEADING_PREFIX = re.compile(r"^(?:[A-Z]\.|\d+(?:\.\d+)*\.?)\s+")
_TABLE_CAPTION = re.compile(r"(?i)^table\s+(?:\d+(?:\.\d+)*[a-z]?|[a-z]|[ivxlcdm]+)(?=[.:\s]|$)")
_LAYOUT_CELL = re.compile(r"\S+(?: \S+)*")
_NUMERIC_CELL = re.compile(r"[+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)(?:[eE][+-]?\d+)?%?")
# Captioned pages, source characters, and layout bytes. No wall clock: a slow
# machine must not drop a table that a fast machine restores.
_TABLE_LAYOUT_PAGE_LIMIT = 8
_TABLE_SOURCE_CHAR_LIMIT = 128 * 1024
_TABLE_LAYOUT_BYTE_LIMIT = 256 * 1024
_WORD_ROW_Y = 1.5
# Wider than a word space, narrower than the gap between scaled table columns.
_WORD_CELL_GAP = 8.0
_WORD_COLUMN_X = 8.0


class ManuscriptPdfError(ValueError):
    """The PDF cannot be read, or the page range is invalid."""


@dataclass
class ManuscriptPdf:
    """The extracted manuscript and the part of the PDF it covers."""

    source: Path
    source_sha256: str
    pages: list[str]
    total_pages: int
    last_page: int
    main_only: bool
    detection: str
    extractor: str
    references_page: int | None = None
    appendix_page: int | None = None
    appendix_heading: str | None = None
    cut_inside_page: bool = False
    removed_lines: dict[str, int] = field(default_factory=dict)
    preserved_numeric_lines: list[dict[str, Any]] = field(default_factory=list)

    @property
    def text(self) -> str:
        """Pages ``1..last_page`` with ``[Page N]`` markers."""
        parts = [
            f"[Page {index + 1}]\n{page.strip()}" for index, page in enumerate(self.pages[: self.last_page])
        ]
        return "\n\n".join(parts).rstrip() + "\n"

    def record(self) -> dict[str, Any]:
        """Provenance written next to the manuscript as ``source_pdf.json``."""
        dropped = [self.last_page + 1, self.total_pages] if self.last_page < self.total_pages else None
        return {
            "schema": SOURCE_PDF_SCHEMA,
            "source_name": self.source.name,
            "source_sha256": self.source_sha256,
            "pages_total": self.total_pages,
            "pages_kept": [1, self.last_page],
            "pages_dropped": dropped,
            "main_only": self.main_only,
            "detection": self.detection,
            "references_page": self.references_page,
            "appendix_page": self.appendix_page,
            "appendix_heading": self.appendix_heading,
            "cut_inside_page": self.cut_inside_page,
            "extractor": self.extractor,
            "removed_lines": dict(sorted(self.removed_lines.items())),
            "preserved_numeric_lines": [dict(item) for item in self.preserved_numeric_lines],
            "text_chars": len(self.text),
        }


def is_pdf(path: Path) -> bool:
    with Path(path).open("rb") as handle:
        return handle.read(5) == b"%PDF-"


def parse_main_pages(spec: str, total: int) -> int:
    """The last main page for ``N`` or ``1-N``. The main paper starts on page 1."""
    match = re.fullmatch(r"\s*(?:(\d+)\s*-\s*)?(\d+)\s*", spec or "")
    if not match:
        raise ManuscriptPdfError(f"main pages must look like 1-10 or 10, not {spec!r}")
    first = int(match.group(1) or 1)
    last = int(match.group(2))
    if first != 1:
        raise ManuscriptPdfError("main pages must start at page 1")
    if not 1 <= last <= total:
        raise ManuscriptPdfError(f"main pages end at {last}, but the PDF has {total} pages")
    return last


def _poppler_output_pages(output: bytes) -> list[str]:
    pages = output.decode("utf-8", errors="replace").split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    return pages


def _read_poppler_pages(executable: str, pdf: Path) -> list[str] | None:
    completed = subprocess.run(
        [executable, "-enc", "UTF-8", str(pdf), "-"],
        capture_output=True,
        check=False,
    )
    return _poppler_output_pages(completed.stdout) if completed.returncode == 0 else None


def _read_poppler_layout(executable: str, pdf: Path, page: int) -> str | None:
    """Read one physical page in layout mode, or ``None`` past the byte cap.

    The cap is the output size, not a clock. A page that fits is restored the
    same way on a slow machine and on a fast one.
    """
    number = str(page)
    command = [executable, "-layout", "-f", number, "-l", number, "-enc", "UTF-8", str(pdf), "-"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        assert process.stdout is not None
        output = process.stdout.read(_TABLE_LAYOUT_BYTE_LIMIT + 1)
        if len(output) > _TABLE_LAYOUT_BYTE_LIMIT:
            process.kill()
            process.wait()
            return None
        if process.wait() != 0:
            return None
    pages = _poppler_output_pages(output)
    return pages[0] if len(pages) == 1 else None


def _layout_table(page: str) -> tuple[str, list[list[str]]] | None:
    """Find one caption followed by an aligned, rectangular numeric table."""
    lines = page.splitlines()
    captions = [i for i, line in enumerate(lines) if _TABLE_CAPTION.match(line.strip())]
    if len(captions) != 1:
        return None
    caption = captions[0]
    following = (line for line in lines[caption + 1 :] if line.strip())
    header = list(_LAYOUT_CELL.finditer(next(following, "")))
    if len(header) < 3 or any(_NUMERIC_CELL.fullmatch(cell.group()) for cell in header):
        return None

    rows = [[cell.group() for cell in header]]
    past_rows = False
    for line in following:
        cells = list(_LAYOUT_CELL.finditer(line))
        aligned = len(cells) == len(header) and all(
            abs(cell.start() - heading.start()) <= 2 for cell, heading in zip(cells, header)
        )
        numbers = [_NUMERIC_CELL.fullmatch(cell.group()) is not None for cell in cells]
        if not past_rows and aligned and not numbers[0] and all(numbers[1:]):
            rows.append([cell.group() for cell in cells])
            continue
        # A fragment or another row after a break can belong to the same
        # table. Do not reconstruct only the prefix before that fragment.
        row_label = (
            len(cells) == 1
            and abs(cells[0].start() - header[0].start()) <= 2
            and cells[0].end() < header[1].start()
        )
        if aligned or row_label or any(_NUMERIC_CELL.fullmatch(token) for token in line.split()):
            return None
        past_rows = True
    return (lines[caption].strip(), rows) if len(rows) >= 3 else None


def _repair_table(page: str, layout: str) -> str:
    """Replace only whole lines that can be accounted for by the table cells."""
    candidate = _layout_table(layout)
    if candidate is None or Counter(page.split()) != Counter(layout.split()):
        return page
    caption, rows = candidate
    return _replace_table_lines(page, caption, rows)


def _replace_table_lines(page: str, caption: str, rows: list[list[str]]) -> str:
    """Move whole-line cells into ``rows`` when every cell is accounted for."""
    lines = page.splitlines(keepends=True)
    captions = [i for i, line in enumerate(lines) if _TABLE_CAPTION.match(line.strip())]
    if len(captions) != 1 or lines[captions[0]].strip() != caption:
        return page

    expected = Counter(cell for row in rows for cell in row)
    indexes = [i for i, line in enumerate(lines) if line.strip() in expected]
    if Counter(lines[i].strip() for i in indexes) != expected:
        return page
    start = indexes[0]
    if start <= captions[0] or any(line.strip() for line in lines[captions[0] + 1 : start]):
        return page

    matched = set(indexes)
    table_tokens = {token for cell in expected for token in cell.split()}
    # A token embedded in a different line could be the actual table cell.
    # Its presence makes an identical standalone token unsafe to move.
    if any(
        table_tokens.intersection(line.split())
        for i, line in enumerate(lines[start:], start)
        if i not in matched
    ):
        return page

    table = "".join("  ".join(row) + "\n" for row in rows)
    return "".join(lines[:start]) + table + "".join(
        line for i, line in enumerate(lines[start:], start) if i not in matched
    )


def _pdftotext_pages(pdf: Path) -> list[str] | None:
    executable = shutil.which("pdftotext")
    if not executable:
        return None
    # Reading order. Layout is applied later, after margin line numbers are
    # removed, and only for captioned pages whose tokens still match.
    return _read_poppler_pages(executable, pdf)


def _page_has_table_caption(page: str) -> bool:
    return any(_TABLE_CAPTION.match(line.strip()) for line in page.splitlines())


def _drop_layout_line_number_tokens(layout: str, tokens: list[str]) -> str:
    """Remove margin line-number tokens so layout can match a stripped page."""
    if not tokens:
        return layout
    counts = Counter(tokens)
    kept: list[str] = []
    for line in layout.splitlines(keepends=True):
        newline = "\n" if line.endswith("\n") else ""
        body = line[: -len(newline)] if newline else line
        stripped = body.strip()
        if _LINE_NUMBER.fullmatch(stripped) and counts[stripped] > 0:
            counts[stripped] -= 1
            continue
        match = re.match(r"^([ \t]*)(\d{3,4})(?=[ \t]|$)", body)
        if match and counts[match.group(2)] > 0:
            counts[match.group(2)] -= 1
            body = body[match.end() :].lstrip(" \t")
        kept.append(body + newline)
    return "".join(kept)


def _pymupdf_page_geometry(pdf: Path) -> tuple[list[float], list[list[tuple]]] | None:
    """Page widths and word boxes, or ``None`` when PyMuPDF cannot read ``pdf``."""
    try:
        import pymupdf
    except ImportError:
        return None
    # Geometry is a hint. Any failure leaves the text-only ruler rule in place.
    try:
        document = pymupdf.open(str(pdf))
    except Exception:
        return None
    try:
        widths = [float(page.rect.width) for page in document]
        words = [list(page.get_text("words") or []) for page in document]
    except Exception:
        return None
    finally:
        document.close()
    return widths, words


def _increasing_runs(texts: list[str]) -> list[list[str]]:
    """Split ``texts`` where the integer step is outside ``1.._RULER_MAX_GAP``."""
    runs: list[list[str]] = []
    for text in texts:
        value = int(text)
        if runs:
            delta = value - int(runs[-1][-1])
            if 1 <= delta <= _RULER_MAX_GAP:
                runs[-1].append(text)
                continue
        runs.append([text])
    return runs


def _run_is_ruler(texts: list[str]) -> bool:
    """A ruler fragment is at least four values whose typical step is small."""
    if len(texts) < _RULER_MIN_RUN:
        return False
    steps = [int(b) - int(a) for a, b in zip(texts, texts[1:])]
    median = sorted(steps)[len(steps) // 2]
    return median <= _RULER_MAX_STEP


def _margin_rulers(words: list[tuple], width: float) -> Counter[str]:
    """3–4 digit words in a margin or gutter column, including short fragments.

    Word x is the signal. A column qualifies when it sits in the outer band, in
    the side zone just inside that band, or in a gap with body text on both
    sides (the gutter of a two-column page). A figure may skip up to
    ``_RULER_MAX_GAP`` numbers. A table cell in the text block is not in one of
    these columns, and a run whose typical step is large is not a ruler.
    """
    numeric: list[tuple[float, float, float, str]] = []
    body: list[tuple[float, float, float, float]] = []
    for word in words:
        text = str(word[4])
        x0, y0, x1, y1 = (float(word[0]), float(word[1]), float(word[2]), float(word[3]))
        if _LINE_NUMBER.fullmatch(text):
            numeric.append((y0, x0, x1, text))
        else:
            body.append((y0, y1, x0, x1))
    if not numeric:
        return Counter()
    numeric.sort(key=lambda item: (item[1] + item[2]) / 2)
    columns: list[list[tuple[float, float, float, str]]] = []
    for item in numeric:
        center = (item[1] + item[2]) / 2
        if columns and abs(center - (columns[-1][-1][1] + columns[-1][-1][2]) / 2) <= _MARGIN_COLUMN_X:
            columns[-1].append(item)
        else:
            columns.append([item])
    kept: Counter[str] = Counter()
    for column in columns:
        if not _column_is_margin(column, body, width):
            continue
        ordered = sorted(column, key=lambda item: item[0])
        for run in _increasing_runs([item[3] for item in ordered]):
            if _run_is_ruler(run):
                kept.update(run)
    return kept


def _column_is_margin(
    column: list[tuple[float, float, float, str]],
    body: list[tuple[float, float, float, float]],
    width: float,
) -> bool:
    """True when ``column`` is a page margin or the gutter between text columns."""
    centers = sorted((item[1] + item[2]) / 2 for item in column)
    median_x = centers[len(centers) // 2]
    band = width * _MARGIN_BAND
    if median_x < band or median_x > width - band:
        return True
    y0 = min(item[0] for item in column) - 4
    y1 = max(item[0] for item in column) + 12
    x0 = min(item[1] for item in column)
    x1 = max(item[2] for item in column)
    left = False
    right = False
    for by0, by1, bx0, bx1 in body:
        if by1 < y0 or by0 > y1:
            continue
        if bx0 < x1 and bx1 > x0:
            return False
        if bx1 <= x0 - _RULER_TEXT_GAP:
            left = True
        elif bx0 >= x1 + _RULER_TEXT_GAP:
            right = True
    if left and right:
        return True
    side = width * _RULER_SIDE_FRACTION
    if right and not left and median_x < side:
        return True
    if left and not right and median_x > width - side:
        return True
    return False


def _consecutive_line_number_indexes(lines: list[str], *, fragments: bool) -> set[int]:
    """Indexes of standalone ruler numbers when word positions are unavailable.

    A later number extends the newest run it continues by one, so two margin
    columns that interleave in reading order stay separate. A table cell that
    is not the next integer starts its own short run and is kept. With
    ``fragments``, a padded run of ``_RULER_MIN_RUN`` and two pieces of one
    sequence separated by a figure are rulers too.
    """
    candidates = [
        (index, int(line), line) for index, line in enumerate(lines) if _LINE_NUMBER.fullmatch(line)
    ]
    runs: list[list[int]] = []
    last_values: list[int] = []
    for cand_index, (_index, value, _text) in enumerate(candidates):
        placed = False
        for run_index in range(len(runs) - 1, -1, -1):
            if value == last_values[run_index] + 1:
                runs[run_index].append(cand_index)
                last_values[run_index] = value
                placed = True
                break
        if not placed:
            runs.append([cand_index])
            last_values.append(value)
    chosen: set[int] = set()

    def take(run: list[int]) -> None:
        for cand_index in run:
            chosen.add(candidates[cand_index][0])

    for run in runs:
        if len(run) >= LINE_NUMBER_MIN_PER_PAGE:
            take(run)
    if not fragments:
        return chosen
    for run in runs:
        if len(run) < _RULER_MIN_RUN:
            continue
        if all(candidates[cand_index][2].startswith("0") for cand_index in run):
            take(run)
    parent = list(range(len(runs)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for left, run in enumerate(runs):
        if len(run) < _RULER_MIN_RUN:
            continue
        start = candidates[run[0]][1]
        for right, other in enumerate(runs):
            if left == right or len(other) < _RULER_MIN_RUN:
                continue
            delta = start - candidates[other[-1]][1]
            if 1 <= delta <= _RULER_MAX_GAP:
                parent[find(left)] = find(right)
    groups: dict[int, list[int]] = {}
    for index in range(len(runs)):
        groups.setdefault(find(index), []).append(index)
    for members in groups.values():
        if len(members) < 2:
            continue
        for index in members:
            take(runs[index])
    return chosen


def _document_would_drop_every_number(page_lines: list[list[str]]) -> bool:
    """The previous rule: half the pages look dense, so every page loses every number."""
    if not page_lines:
        return False
    dense = sum(
        1
        for lines in page_lines
        if sum(1 for line in lines if _LINE_NUMBER.fullmatch(line)) >= LINE_NUMBER_MIN_PER_PAGE
    )
    return dense * 2 >= len(page_lines)


def _drop_line_numbers(
    page_lines: list[list[str]],
    margin_numbers: list[Counter[str]] | None,
) -> tuple[list[list[str]], int, list[dict[str, Any]], list[list[str]]]:
    """Drop margin rulers. Return lines, a count, kept values, and removed tokens.

    Kept values are the standalone 3–4 digit lines the old document-wide rule
    would have deleted. They are recorded for ``source_pdf.json``.
    """
    would_drop = _document_would_drop_every_number(page_lines)
    removed = 0
    preserved: list[dict[str, Any]] = []
    removed_tokens: list[list[str]] = []
    updated: list[list[str]] = []
    for page_index, lines in enumerate(page_lines):
        margin = None
        if margin_numbers is not None and page_index < len(margin_numbers):
            margin = margin_numbers[page_index]
        # Any positioned ruler wins, including a fragment shorter than 20.
        # Geometry that finds nothing still allows the long text-only run.
        # Aggressive fragment rules apply only when positions were unavailable,
        # so a body column geometry rejected is not deleted afterward.
        if margin is not None and sum(margin.values()) > 0:
            counts = margin.copy()
            drop = set()
            for index, line in enumerate(lines):
                if _LINE_NUMBER.fullmatch(line) and counts[line] > 0:
                    counts[line] -= 1
                    drop.add(index)
        else:
            drop = _consecutive_line_number_indexes(lines, fragments=margin is None)
        tokens = [lines[index] for index in range(len(lines)) if index in drop]
        removed += len(tokens)
        removed_tokens.append(tokens)
        if would_drop:
            for index, line in enumerate(lines):
                if _LINE_NUMBER.fullmatch(line) and index not in drop:
                    preserved.append({"page": page_index + 1, "value": line})
        updated.append([line for index, line in enumerate(lines) if index not in drop])
    return updated, removed, preserved, removed_tokens


def _cluster_word_lines(words: list[tuple]) -> list[list[tuple]]:
    # PyMuPDF word y grows downward, so the top of the page is the smaller y.
    ordered = sorted(words, key=lambda word: (float(word[1]), float(word[0])))
    lines: list[list[tuple]] = []
    for word in ordered:
        if lines and abs(float(word[1]) - float(lines[-1][0][1])) <= _WORD_ROW_Y:
            lines[-1].append(word)
        else:
            lines.append([word])
    for line in lines:
        line.sort(key=lambda word: float(word[0]))
    return lines


def _cells_from_line(line: list[tuple]) -> list[tuple[float, str]]:
    cells: list[tuple[float, list[tuple]]] = []
    for word in line:
        gap = float(word[0]) - float(cells[-1][1][-1][2]) if cells else 0.0
        if cells and gap <= _WORD_CELL_GAP:
            cells[-1][1].append(word)
        else:
            cells.append((float(word[0]), [word]))
    return [
        (origin, " ".join(str(word[4]) for word in group))
        for origin, group in cells
    ]


def _table_rows_from_words(words: list[tuple], caption: str) -> list[list[str]] | None:
    """One rectangular numeric grid under ``caption``, using word positions."""
    lines = [_cells_from_line(line) for line in _cluster_word_lines(words)]
    joined = [" ".join(cell for _origin, cell in line) for line in lines]
    matches = [index for index, text in enumerate(joined) if text == caption]
    if len(matches) != 1:
        return None
    following = lines[matches[0] + 1 :]
    if not following:
        return None
    header = following[0]
    if len(header) < 3 or any(_NUMERIC_CELL.fullmatch(cell) for _origin, cell in header):
        return None
    rows = [[cell for _origin, cell in header]]
    header_x = [origin for origin, _cell in header]
    past_rows = False
    for cells in following[1:]:
        origins = [origin for origin, _cell in cells]
        values = [cell for _origin, cell in cells]
        aligned = len(cells) == len(header) and all(
            abs(origin - expected) <= _WORD_COLUMN_X for origin, expected in zip(origins, header_x)
        )
        numbers = [_NUMERIC_CELL.fullmatch(cell) is not None for cell in values]
        if not past_rows and aligned and not numbers[0] and all(numbers[1:]):
            rows.append(values)
            continue
        row_label = (
            len(cells) == 1
            and abs(cells[0][0] - header_x[0]) <= _WORD_COLUMN_X
            and cells[0][0] < header_x[1]
        )
        if aligned or row_label or any(_NUMERIC_CELL.fullmatch(token) for token in " ".join(values).split()):
            return None
        past_rows = True
    return rows if len(rows) >= 3 else None


def _without_line_number_words(words: list[tuple], tokens: list[str]) -> list[tuple]:
    if not tokens:
        return list(words)
    counts = Counter(tokens)
    kept: list[tuple] = []
    for word in words:
        text = str(word[4])
        if _LINE_NUMBER.fullmatch(text) and counts[text] > 0:
            counts[text] -= 1
            continue
        kept.append(word)
    return kept


def _repair_with_words(page: str, words: list[tuple], ignore: list[str]) -> str:
    """Row-restore ``page`` from word positions when the tokens are the same."""
    captions = [line.strip() for line in page.splitlines() if _TABLE_CAPTION.match(line.strip())]
    if len(captions) != 1:
        return page
    kept = _without_line_number_words(words, ignore)
    if Counter(str(word[4]) for word in kept) != Counter(page.split()):
        return page
    rows = _table_rows_from_words(kept, captions[0])
    if rows is None:
        return page
    return _replace_table_lines(page, captions[0], rows)


def _restore_captioned_tables(
    pdf: Path,
    pages: list[str],
    removed_tokens: list[list[str]],
    geometry: tuple[list[float], list[list[tuple]]] | None,
) -> list[str]:
    """Put captioned numeric tables back into rows. Prose tokens stay put.

    At most ``_TABLE_LAYOUT_PAGE_LIMIT`` captioned pages are considered. Each
    attempt is decided by token identity and output size, not by elapsed time.
    Line numbers have already been removed from ``pages``; the same tokens are
    ignored in the layout so a review copy can still match.
    """
    if not pages:
        return pages
    executable = shutil.which("pdftotext")
    word_pages = geometry[1] if geometry is not None and len(geometry[1]) == len(pages) else None
    restored = list(pages)
    attempts = 0
    for number, page in enumerate(pages, start=1):
        if attempts >= _TABLE_LAYOUT_PAGE_LIMIT:
            break
        if len(page) > _TABLE_SOURCE_CHAR_LIMIT or not _page_has_table_caption(page):
            continue
        attempts += 1
        ignore = removed_tokens[number - 1] if number - 1 < len(removed_tokens) else []
        updated = page
        if executable:
            try:
                physical = _read_poppler_layout(executable, pdf, number)
            except OSError:
                physical = None
            if physical is not None:
                updated = _repair_table(page, _drop_layout_line_number_tokens(physical, ignore))
        if updated == page and word_pages is not None:
            updated = _repair_with_words(page, word_pages[number - 1], ignore)
        restored[number - 1] = updated
    return restored


def _pymupdf_pages(pdf: Path) -> list[str] | None:
    try:
        import pymupdf
    except ImportError:
        return None
    with pymupdf.open(str(pdf)) as document:
        return [page.get_text() for page in document]


def _pypdfium2_pages(pdf: Path) -> list[str] | None:
    try:
        import pypdfium2
    except ImportError:
        return None
    document = pypdfium2.PdfDocument(str(pdf))
    try:
        return [document[index].get_textpage().get_text_bounded() for index in range(len(document))]
    finally:
        document.close()


_EXTRACTORS = {
    "pdftotext": _pdftotext_pages,
    "pymupdf": _pymupdf_pages,
    "pypdfium2": _pypdfium2_pages,
}


def page_count(pdf: Path) -> int | None:
    """Page count from PyMuPDF or pypdfium2, or ``None`` when neither is installed."""
    try:
        import pymupdf
    except ImportError:
        pymupdf = None
    if pymupdf is not None:
        with pymupdf.open(str(pdf)) as document:
            return document.page_count
    try:
        import pypdfium2
    except ImportError:
        return None
    document = pypdfium2.PdfDocument(str(pdf))
    try:
        return len(document)
    finally:
        document.close()


def extract_pages(pdf: Path, *, extractor: str | None = None) -> tuple[list[str], str]:
    """Text of every page in reading order, and the extractor that produced it.

    ``pdftotext`` is tried first, then PyMuPDF, then pypdfium2. An extract whose
    page count disagrees with the PDF is skipped.
    """
    names = [extractor] if extractor else list(_EXTRACTORS)
    for name in names:
        if name not in _EXTRACTORS:
            raise ManuscriptPdfError(f"unknown PDF text extractor {name!r}")
    expected = page_count(pdf)
    for name in names:
        pages = _EXTRACTORS[name](pdf)
        if pages is None or (expected is not None and len(pages) != expected):
            continue
        if not any(page.strip() for page in pages):
            raise ManuscriptPdfError("the PDF has no extractable text; it may be a scan")
        return pages, name
    raise ManuscriptPdfError("extracting PDF text needs pdftotext, or the pdf or visual extra")


def _lines(page: str) -> list[str]:
    return [line.strip() for line in page.splitlines()]


def _windows(lines: list[str]) -> set[int]:
    filled = [index for index, line in enumerate(lines) if line]
    return set(filled[:RUNNING_WINDOW]) | set(filled[-RUNNING_WINDOW:])


def _strip_running_furniture(pages: list[str]) -> tuple[list[str], dict[str, int]]:
    """Remove running headers, footers, and a page's own number from the edge."""
    removed = {"running_header": 0, "page_number": 0}
    page_lines = [_lines(page) for page in pages]
    running: set[str] = set()
    if len(pages) >= RUNNING_LINE_MIN_PAGES:
        seen = Counter(
            line for lines in page_lines for line in {lines[index] for index in _windows(lines)}
        )
        running = {line for line, count in seen.items() if count >= RUNNING_LINE_SHARE * len(pages)}
    cleaned: list[str] = []
    for number, lines in enumerate(page_lines, start=1):
        window = _windows(lines)
        header = {index for index in window if lines[index] in running}
        removed["running_header"] += len(header)
        filled = [index for index, line in enumerate(lines) if line and index not in header]
        # A printed page number is the first or last remaining line and equals the page's own number.
        page_number = {index for index in filled[:1] + filled[-1:] if lines[index] == str(number)}
        removed["page_number"] += len(page_number)
        kept = [line for index, line in enumerate(lines) if index not in header and index not in page_number]
        cleaned.append(re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip())
    return cleaned, {key: value for key, value in removed.items() if value}


def strip_page_furniture(
    pages: list[str],
    *,
    margin_numbers: list[Counter[str]] | None = None,
) -> tuple[list[str], dict[str, int]]:
    """Remove running headers and footers, page numbers, and margin line numbers.

    A line number is a standalone 3–4 digit value in a margin or gutter column.
    Word positions remove a fragment of ``_RULER_MIN_RUN`` values there, and a
    figure may open a gap of up to ``_RULER_MAX_GAP``. Without positions, a run
    of ``LINE_NUMBER_MIN_PER_PAGE``, a padded fragment, or two pieces of one
    sequence are removed. A table cell that is not in that sequence stays. The
    decision is per page, so a supplement without a ruler keeps its numbers. A
    running line is an identical line in the top or bottom ``RUNNING_WINDOW`` lines of
    at least ``RUNNING_LINE_SHARE`` of the pages; it is removed from those
    windows only. A page number is a first or last line equal to the page's own
    number.
    """
    page_lines = [_lines(page) for page in pages]
    page_lines, line_count, _preserved, _tokens = _drop_line_numbers(page_lines, margin_numbers)
    cleaned, removed = _strip_running_furniture(["\n".join(lines) for lines in page_lines])
    if line_count:
        removed = {"line_number": line_count, **removed}
    return cleaned, removed


def outline(pdf: Path) -> list[tuple[int, str, int]]:
    """``(level, title, page)`` entries with 1-based pages. Empty without bookmarks or a PDF library."""
    try:
        import pymupdf
    except ImportError:
        pymupdf = None
    if pymupdf is not None:
        with pymupdf.open(str(pdf)) as document:
            entries = document.get_toc(simple=True)
        return [(int(level), str(title).strip(), int(page)) for level, title, page in entries if int(page) >= 1]
    try:
        import pypdfium2
    except ImportError:
        return []
    document = pypdfium2.PdfDocument(str(pdf))
    try:
        return [
            (int(item.level) + 1, str(item.title).strip(), int(item.page_index) + 1)
            for item in document.get_toc()
            if item.page_index is not None
        ]
    finally:
        document.close()


def _normal(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(folded.split())


def _heading_body(line: str) -> str:
    return _normal(_HEADING_PREFIX.sub("", line.strip()))


def _heading_like(line: str) -> bool:
    return 0 < len(line) <= HEADING_MAX_CHARS and not line.endswith(".") and not _YEAR.search(line)


def find_references_page(pages: list[str], entries: list[tuple[int, str, int]]) -> int | None:
    """Page of the reference-list heading, from the outline or else the text."""
    for _level, title, page in entries:
        if _REFERENCES_LINE.fullmatch(title.strip()):
            return page
    for index, page in enumerate(pages):
        if any(_REFERENCES_LINE.fullmatch(line) for line in _lines(page)):
            return index + 1
    return None


def _outline_appendix(entries: list[tuple[int, str, int]], refs_page: int | None) -> tuple[int, str] | None:
    for _level, title, page in entries:
        if _APPENDIX_WORD.match(title) and (refs_page is None or page >= refs_page):
            return page, title
    if refs_page is None or not entries:
        return None
    top = min(level for level, _title, _page in entries)
    after_refs = False
    for level, title, page in entries:
        if _REFERENCES_LINE.fullmatch(title.strip()):
            after_refs = True
            continue
        if level == top and (after_refs or page > refs_page):
            return page, title
    return None


def _text_appendix(pages: list[str], refs_page: int | None) -> tuple[int, str] | None:
    start = max((refs_page or 2) - 1, 1)
    for index in range(start, len(pages)):
        lines = [line for line in _lines(pages[index]) if line]
        for position, line in enumerate(lines):
            if not _heading_like(line):
                continue
            if _APPENDIX_WORD.match(line):
                return index + 1, line
            # A lettered heading counts only near the top of a page after the reference list.
            if refs_page is not None and index + 1 > refs_page and position < 3 and _LETTER_HEADING.fullmatch(line):
                return index + 1, line
    return None


def _heading_offset(page: str, heading: str) -> int | None:
    """Character offset of the heading line on a page: the identical line, else one that starts with it."""
    lines = page.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    for index, line in enumerate(lines):
        if line.strip() == heading.strip():
            return starts[index]
    wanted = _heading_body(heading)[:40]
    if len(wanted) < 12:
        return None
    for index, line in enumerate(lines):
        body = _heading_body(line)
        # A long outline title may wrap onto the next line, or carry a section letter in the text.
        if body and (body.startswith(wanted) or (len(body) >= 12 and wanted.startswith(body[:40]))):
            return starts[index]
    return None


def read_manuscript_pdf(
    pdf: Path,
    *,
    main_only: bool = False,
    main_pages: str | None = None,
    extractor: str | None = None,
) -> ManuscriptPdf:
    """Extract a manuscript PDF. With ``main_only``, keep the main paper only."""
    pdf = Path(pdf)
    if not pdf.is_file():
        raise ManuscriptPdfError(f"PDF does not exist: {pdf}")
    if not is_pdf(pdf):
        raise ManuscriptPdfError(f"not a PDF: {pdf}")
    if main_pages and not main_only:
        raise ManuscriptPdfError("a main page range applies only to a main-only review")
    raw_pages, extractor_name = extract_pages(pdf, extractor=extractor)
    geometry = _pymupdf_page_geometry(pdf)
    margin = None
    if geometry is not None and len(geometry[1]) == len(raw_pages):
        margin = [
            _margin_rulers(words, width) for width, words in zip(geometry[0], geometry[1], strict=True)
        ]
    # Line numbers come off before table repair, and the text rule does not
    # need a successful repair to keep a table cell.
    page_lines = [_lines(page) for page in raw_pages]
    page_lines, line_count, preserved, removed_tokens = _drop_line_numbers(page_lines, margin)
    stripped = ["\n".join(lines) for lines in page_lines]
    stripped = _restore_captioned_tables(pdf, stripped, removed_tokens, geometry)
    pages, removed = _strip_running_furniture(stripped)
    if line_count:
        removed = {"line_number": line_count, **removed}
    result = ManuscriptPdf(
        source=pdf,
        source_sha256=sha256_file(pdf),
        pages=pages,
        total_pages=len(pages),
        last_page=len(pages),
        main_only=main_only,
        detection="all_pages",
        extractor=extractor_name,
        removed_lines=removed,
        preserved_numeric_lines=preserved,
    )
    if not main_only:
        return result
    entries = outline(pdf)
    result.references_page = find_references_page(pages, entries)
    if main_pages:
        result.last_page = parse_main_pages(main_pages, result.total_pages)
        result.detection = "explicit"
        return result
    found = _outline_appendix(entries, result.references_page)
    detection = "outline"
    if found is None:
        found = _text_appendix(pages, result.references_page)
        detection = "heading"
    if found is None or found[0] <= 1:
        result.detection = "none"
        return result
    page, heading = found
    result.detection = detection
    result.appendix_page = page
    result.appendix_heading = heading
    offset = _heading_offset(pages[page - 1], heading)
    before = pages[page - 1][:offset] if offset is not None else ""
    if len(before.strip()) >= MIN_BODY_CHARS_BEFORE_HEADING:
        result.pages = [*pages[: page - 1], before.rstrip(), *pages[page:]]
        result.last_page = page
        result.cut_inside_page = True
    else:
        result.last_page = page - 1
    return result


def write_page_range(pdf: Path, output: Path, last_page: int) -> bool:
    """Write pages ``1..last_page`` of ``pdf`` to ``output``. False when no PDF library is installed."""
    total = page_count(pdf)
    if total is not None and last_page >= total:
        shutil.copyfile(pdf, output)
        return True
    try:
        import pymupdf
    except ImportError:
        pymupdf = None
    if pymupdf is not None:
        with pymupdf.open(str(pdf)) as source, pymupdf.open() as target:
            target.insert_pdf(source, from_page=0, to_page=last_page - 1)
            target.save(str(output), garbage=3, deflate=True)
        return True
    try:
        import pypdfium2
    except ImportError:
        return False
    source = pypdfium2.PdfDocument(str(pdf))
    target = pypdfium2.PdfDocument.new()
    try:
        target.import_pages(source, list(range(last_page)))
        target.save(str(output))
    finally:
        target.close()
        source.close()
    return True
