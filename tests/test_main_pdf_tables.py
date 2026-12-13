"""Table reconstruction checks using only runtime-generated PDF bytes."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from autopaperreview import main_pdf

_EXPECTED_ROWS = (
    "Agent Heat Rate Drift Cost Size",
    "Birch 11.21 0.31 0.41 1.51 6.10",
    "Coral 22.32 0.42 0.52 2.62 7.20",
    "Quartz 33.43 0.53 0.63 3.73 8.30",
)
_COLUMN_STREAMS = (
    ("Agent", "Birch", "Coral", "Quartz"),
    ("Heat", "11.21", "22.32", "33.43"),
    ("Rate", "0.31", "0.42", "0.53"),
    ("Drift", "0.41", "0.52", "0.63"),
    ("Cost", "1.51", "2.62", "3.73"),
    ("Size", "6.10", "7.20", "8.30"),
)
_PROSE = (
    "Left begins beside a wooden marker.",
    "Left finishes with a paper card.",
    "Right begins beside a cardboard box.",
    "Right finishes with a painted tile.",
    "Lower left follows the measurements.",
    "Lower right ends the exercise.",
)


def _text(x: int, y: int, value: str, font: int = 9) -> str:
    return f"BT /F1 {font} Tf 1 0 0 1 {x} {y} Tm ({value}) Tj ET"


def _page(kind: str) -> list[str]:
    page = [_text(43, 740, "Fictional geometry exercise", 12)]
    for x, start in ((43, 0), (325, 2)):
        page.extend(_text(x, 712 - 12 * i, _PROSE[start + i]) for i in range(2))
    if kind != "prose":
        narrow = kind == "narrow"
        columns = [48, 83, 113, 143, 173, 203] if narrow else [48, 139, 236, 336, 436, 538]
        pitch = 8 if kind == "compact" else 14
        font = 8 if narrow else 6
        top, end = 634, 216 if narrow else 582
        page.extend([_text(43, 648, "Table A: Fictional tray measurements"), "0.35 w"])
        for y in [top - i * pitch for i in range(5)]:
            page.append(f"43 {y} m {end} {y} l S")
        for x in [43, *(column - 4 for column in columns[1:]), end]:
            page.append(f"{x} {top - 4 * pitch} m {x} {top} l S")
        baseline = 629 if kind == "compact" else 625
        for x, cells in zip(columns, _COLUMN_STREAMS, strict=True):
            page.extend(_text(x, baseline - pitch * i, cell, font) for i, cell in enumerate(cells))
    page.extend([_text(43, 551, _PROSE[4]), _text(325, 551, _PROSE[5])])
    return page


def _pdf(path: Path, pages: list[list[str]]) -> Path:
    """Create a bare text PDF without adding a binary fixture to the repository."""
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


@unittest.skipUnless(shutil.which("pdftotext"), "requires the Poppler extractor")
class PopplerTableTests(unittest.TestCase):
    def test_three_geometries_keep_rows_and_prose(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            for kind in ("wide", "compact", "narrow"):
                with self.subTest(kind=kind):
                    path = _pdf(Path(folder) / f"{kind}.pdf", [_page(kind)])
                    result = main_pdf.read_manuscript_pdf(path)
                    self.assertEqual(result.extractor, "pdftotext")
                    self.assertEqual(result.total_pages, 1)
                    lines = [" ".join(line.split()) for line in result.pages[0].splitlines()]
                    self.assertEqual([line for line in lines if line in _EXPECTED_ROWS], list(_EXPECTED_ROWS))
                    self.assertEqual([line for line in lines if line in _PROSE], list(_PROSE))
                    self.assertEqual(result.text.count("[Page 1]"), 1)

    def test_prose_only_stays_in_reading_order(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = _pdf(Path(folder) / "prose.pdf", [_page("prose")])
            result = main_pdf.read_manuscript_pdf(path)
        lines = [line for line in result.pages[0].splitlines() if line in _PROSE]
        self.assertEqual(lines, list(_PROSE))
        self.assertNotIn("Table A:", result.text)

    def test_page_markers_and_main_only_cutoff(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = _pdf(Path(folder) / "two.pdf", [_page("compact"), [_text(45, 700, "Second page marker")]])
            all_pages = main_pdf.read_manuscript_pdf(path)
            main = main_pdf.read_manuscript_pdf(path, main_only=True, main_pages="1")
        self.assertEqual(all_pages.total_pages, 2)
        self.assertIn("[Page 2]\nSecond page marker", all_pages.text)
        self.assertEqual(main.last_page, 1)
        self.assertEqual(main.detection, "explicit")
        self.assertIn("[Page 1]", main.text)
        self.assertNotIn("[Page 2]", main.text)
        self.assertIn(_EXPECTED_ROWS[2], " ".join(main.pages[0].split()))
        self.assertNotIn("Second page marker", main.text)


class TableRepairFallbackTests(unittest.TestCase):
    plain = "Table A: Fictional measurements\nAgent\nHeat\nRate\nBirch\n11\n21\nCoral\n12\n22\n"
    layout = "Table A: Fictional measurements\nAgent  Heat  Rate\nBirch  11    21\nCoral  12    22\n"

    def test_layout_failures_keep_original_pages(self) -> None:
        for layout in (
            OSError("unavailable"),
            subprocess.TimeoutExpired("pdftotext", 30),
            b"",
            (self.layout + "\fExtra page").encode(),
        ):
            with self.subTest(layout=layout):
                default = subprocess.CompletedProcess([], 0, self.plain.encode())
                second = layout if isinstance(layout, (OSError, subprocess.TimeoutExpired)) else subprocess.CompletedProcess(
                    [], 1 if layout == b"" else 0, layout
                )
                with (
                    patch.object(main_pdf.shutil, "which", return_value="pdftotext"),
                    patch.object(main_pdf.subprocess, "run", side_effect=[default, second]) as run,
                ):
                    self.assertEqual(main_pdf._pdftotext_pages(Path("sample.pdf")), [self.plain])
                self.assertEqual(run.call_count, 2)

    def test_ambiguous_pages_keep_the_original(self) -> None:
        fixtures = [
            (self.plain + "11\n", self.layout + "11\n"),
            (self.plain, self.layout.replace("22", "99")),
            (self.plain + "Table B: Separate table\n", self.layout + "Table B: Separate table\n"),
            (self.plain + "Dune\n31\nunknown\n", self.layout + "Dune   31   unknown\n"),
        ]
        for plain, layout in fixtures:
            with self.subTest(layout=layout):
                first = subprocess.CompletedProcess([], 0, plain.encode())
                second = subprocess.CompletedProcess([], 0, layout.encode())
                with (
                    patch.object(main_pdf.shutil, "which", return_value="pdftotext"),
                    patch.object(main_pdf.subprocess, "run", side_effect=[first, second]) as run,
                ):
                    self.assertEqual(main_pdf._pdftotext_pages(Path("sample.pdf")), [plain])
                self.assertEqual(run.call_count, 2)

    def test_prose_does_not_request_layout(self) -> None:
        output = subprocess.CompletedProcess([], 0, b"Ordinary prose only.\n")
        with (
            patch.object(main_pdf.shutil, "which", return_value="pdftotext"),
            patch.object(main_pdf.subprocess, "run", return_value=output) as run,
        ):
            self.assertEqual(main_pdf._pdftotext_pages(Path("sample.pdf")), ["Ordinary prose only.\n"])
        self.assertEqual(run.call_count, 1)

    def test_separate_extractor_fallback_keeps_its_text(self) -> None:
        fallback = ["Table A: Fictional measurements\nAgent\nHeat\nRate\n"]
        with (
            patch.object(main_pdf, "page_count", return_value=1),
            patch.dict(main_pdf._EXTRACTORS, {
                "pdftotext": lambda _path: None,
                "pymupdf": lambda _path: fallback,
            }),
            patch.object(main_pdf.subprocess, "run") as run,
        ):
            self.assertEqual(main_pdf.extract_pages(Path("sample.pdf")), (fallback, "pymupdf"))
        run.assert_not_called()
