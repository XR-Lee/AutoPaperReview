#!/usr/bin/env python3
"""Compare extracted manuscript text before and after the PDF text-fidelity fix.

The before side is the furniture strip from commit fd9799e. Once half the pages
carry twenty standalone 3–4 digit lines, that strip deletes every such line.
The after side is the current ``read_manuscript_pdf``.

The printed report is counts only: how many PDFs changed, and how many tokens
were added, removed, or reordered. It does not print paths, titles, page text,
or token values. ``--pdf-dir`` accepts a private directory under the same rule.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from autopaperreview.main_pdf import extract_pages, read_manuscript_pdf

# Copied from commit fd9799e. This is the comparison baseline, not the stripper
# the package uses.
_LEGACY_LINE_NUMBER_MIN_PER_PAGE = 20
_LEGACY_RUNNING_WINDOW = 6
_LEGACY_RUNNING_LINE_SHARE = 0.8
_LEGACY_RUNNING_LINE_MIN_PAGES = 4
_LEGACY_LINE_NUMBER = re.compile(r"^\d{3,4}$")


def _legacy_lines(page: str) -> list[str]:
    return [line.strip() for line in page.splitlines()]


def _legacy_windows(lines: list[str]) -> set[int]:
    filled = [index for index, line in enumerate(lines) if line]
    return set(filled[:_LEGACY_RUNNING_WINDOW]) | set(filled[-_LEGACY_RUNNING_WINDOW:])


def legacy_strip_page_furniture(pages: list[str]) -> list[str]:
    """Return pages after the fd9799e document-wide line-number strip."""
    page_lines = [_legacy_lines(page) for page in pages]
    dense = sum(
        1
        for lines in page_lines
        if sum(1 for line in lines if _LEGACY_LINE_NUMBER.fullmatch(line)) >= _LEGACY_LINE_NUMBER_MIN_PER_PAGE
    )
    if dense and dense * 2 >= len(pages):
        page_lines = [
            [line for line in lines if not _LEGACY_LINE_NUMBER.fullmatch(line)] for lines in page_lines
        ]
    running: set[str] = set()
    if len(pages) >= _LEGACY_RUNNING_LINE_MIN_PAGES:
        seen = Counter(
            line for lines in page_lines for line in {lines[index] for index in _legacy_windows(lines)}
        )
        running = {line for line, count in seen.items() if count >= _LEGACY_RUNNING_LINE_SHARE * len(pages)}
    cleaned: list[str] = []
    for number, lines in enumerate(page_lines, start=1):
        window = _legacy_windows(lines)
        header = {index for index in window if lines[index] in running}
        filled = [index for index, line in enumerate(lines) if line and index not in header]
        page_number = {index for index in filled[:1] + filled[-1:] if lines[index] == str(number)}
        kept = [line for index, line in enumerate(lines) if index not in header and index not in page_number]
        cleaned.append(re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip())
    return cleaned


def _marked(pages: list[str]) -> str:
    parts = [f"[Page {index + 1}]\n{page.strip()}" for index, page in enumerate(pages)]
    return "\n\n".join(parts).rstrip() + "\n"


def texts(pdf: Path) -> tuple[str, str]:
    """Return ``(before, after)`` manuscript text. Raises if the PDF cannot be read."""
    raw_pages, _extractor = extract_pages(Path(pdf))
    before = _marked(legacy_strip_page_furniture(raw_pages))
    after = read_manuscript_pdf(Path(pdf)).text
    return before, after


def measure(pdf: Path) -> dict[str, int | bool]:
    """Token delta for one PDF. The result has no path and no token values."""
    before, after = texts(pdf)
    before_tokens = before.split()
    after_tokens = after.split()
    added = sum((Counter(after_tokens) - Counter(before_tokens)).values())
    removed = sum((Counter(before_tokens) - Counter(after_tokens)).values())
    changed = before_tokens != after_tokens
    order_only = changed and added == 0 and removed == 0
    reordered = 0
    if order_only:
        matcher = difflib.SequenceMatcher(a=before_tokens, b=after_tokens, autojunk=False)
        matched = sum(block.size for block in matcher.get_matching_blocks())
        reordered = len(before_tokens) - matched
    return {
        "changed": changed,
        "multiset_changed": added > 0 or removed > 0,
        "order_only": order_only,
        "tokens_added": added,
        "tokens_removed": removed,
        "tokens_reordered": reordered,
    }


def aggregate(paths: list[Path]) -> dict[str, int]:
    """Sum ``measure`` over PDFs. An unreadable file increments one counter and adds nothing else."""
    totals = {
        "papers": 0,
        "papers_unreadable": 0,
        "papers_changed": 0,
        "papers_multiset_changed": 0,
        "papers_order_only": 0,
        "tokens_added": 0,
        "tokens_removed": 0,
        "tokens_reordered": 0,
    }
    for path in paths:
        totals["papers"] += 1
        try:
            delta = measure(path)
        except Exception:
            totals["papers_unreadable"] += 1
            continue
        if delta["changed"]:
            totals["papers_changed"] += 1
        if delta["multiset_changed"]:
            totals["papers_multiset_changed"] += 1
        if delta["order_only"]:
            totals["papers_order_only"] += 1
        totals["tokens_added"] += int(delta["tokens_added"])
        totals["tokens_removed"] += int(delta["tokens_removed"])
        totals["tokens_reordered"] += int(delta["tokens_reordered"])
    return totals


def _text(x: int, y: int, value: str, font: int = 9) -> str:
    safe = value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"BT /F1 {font} Tf 1 0 0 1 {x} {y} Tm ({safe}) Tj ET"


def _write_pdf(path: Path, pages: list[list[str]]) -> Path:
    page_ids = list(range(4, 4 + 2 * len(pages), 2))
    kids = " ".join(f"{number} 0 R" for number in page_ids)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for number, commands in zip(page_ids, pages, strict=True):
        stream = ("\n".join(commands) + "\n").encode("ascii")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {number + 1} 0 R >>".encode("ascii")
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream")
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n".encode("ascii") + obj + b"\nendobj\n"
    xref = len(output)
    output += f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii")
    output += b"".join(f"{offset:010d} 00000 n \n".encode("ascii") for offset in offsets[1:])
    output += f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
    path.write_bytes(output)
    return path


def _prose_page() -> list[str]:
    return [
        _text(72, 720, "A synthetic counting note.", 12),
        _text(72, 690, "The window slides over a generated image."),
        _text(72, 670, "A bead is counted when the mean passes a threshold."),
    ]


def _table_page() -> list[str]:
    """Compact six-column grid. Reading order is column by column; layout is by row."""
    columns = [
        ("Method", "Baseline-A", "Baseline-B", "Ours"),
        ("PSNR", "21.3", "22.0", "23.4"),
        ("SSIM", "0.71", "0.74", "0.81"),
        ("LPIPS", "0.42", "0.38", "0.29"),
        ("CD", "1.20", "1.05", "0.77"),
        ("Time", "80", "95", "70"),
    ]
    prose = (
        "Left column discusses synthetic beads.",
        "Left column ends before the grid.",
        "Right column discusses synthetic beads.",
        "Right column ends before the grid.",
        "Lower left follows the grid.",
        "Lower right ends the exercise.",
    )
    page = [_text(43, 740, "Synthetic quality exercise", 12)]
    for x, start in ((43, 0), (325, 2)):
        page.extend(_text(x, 712 - 12 * i, prose[start + i]) for i in range(2))
    origins = [48, 139, 236, 336, 436, 538]
    pitch, top, end = 8, 634, 582
    page.extend([_text(43, 648, "Table 1. Synthetic quality."), "0.35 w"])
    for y in [top - i * pitch for i in range(5)]:
        page.append(f"43 {y} m {end} {y} l S")
    for x in [43, *(origin - 4 for origin in origins[1:]), end]:
        page.append(f"{x} {top - 4 * pitch} m {x} {top} l S")
    for x, cells in zip(origins, columns, strict=True):
        page.extend(_text(x, 629 - pitch * i, cell, 6) for i, cell in enumerate(cells))
    page.extend([_text(43, 551, prose[4]), _text(325, 551, prose[5])])
    return page


def _cells_page() -> list[str]:
    """A margin ruler plus standalone table cells the old rule deleted."""
    page: list[str] = []
    for offset in range(25):
        y = 760 - offset * 18
        page.append(_text(18, y, f"{offset + 1:03d}", 8))
        page.append(_text(90, y - 8, f"Body sentence {offset} stays.", 9))
    page.append(_text(200, 300, "Table 1. Runtime and count."))
    for index, cell in enumerate(
        ("Method", "Points", "Time", "Ours", "1269", "100", "Baseline", "2048", "350")
    ):
        page.append(_text(200, 280 - index * 14, cell, 9))
    return page


def write_synthetic(directory: Path) -> dict[str, Path]:
    """Write the public synthetic corpus. Keys are roles, not document titles."""
    directory.mkdir(parents=True, exist_ok=True)
    pages = {"prose": _prose_page(), "table": _table_page(), "cells": _cells_page()}
    return {role: _write_pdf(directory / f"{role}.pdf", [commands]) for role, commands in pages.items()}


def _pdf_paths(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*.pdf") if path.is_file())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pdf-dir",
        type=Path,
        help="Extra directory of PDFs. Names and text stay out of the report.",
    )
    parser.add_argument(
        "--no-synthetic",
        action="store_true",
        help="Skip the built-in synthetic corpus.",
    )
    args = parser.parse_args(argv)
    paths: list[Path] = []
    temporary: tempfile.TemporaryDirectory[str] | None = None
    try:
        if not args.no_synthetic:
            temporary = tempfile.TemporaryDirectory()
            paths.extend(write_synthetic(Path(temporary.name)).values())
        if args.pdf_dir is not None:
            root = args.pdf_dir.expanduser()
            if not root.is_dir():
                print("pdf directory is not a directory", file=sys.stderr)
                return 2
            paths.extend(_pdf_paths(root))
        report = aggregate(paths)
    finally:
        if temporary is not None:
            temporary.cleanup()
    json.dump(report, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
