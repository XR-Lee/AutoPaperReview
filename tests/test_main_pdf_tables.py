"""Table reconstruction checks using only runtime-generated PDF bytes."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from autopaperreview import main_pdf

try:
    import pymupdf
except ImportError:  # pragma: no cover - the pdf extra is installed in CI
    pymupdf = None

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
# Issue 82: a full-width six-column grid whose reading order is column by column.
_QUALITY_COLUMNS = (
    ("Method", "Baseline-A", "Baseline-B", "Ours"),
    ("PSNR", "21.3", "22.0", "23.4"),
    ("SSIM", "0.71", "0.74", "0.81"),
    ("LPIPS", "0.42", "0.38", "0.29"),
    ("CD", "1.20", "1.05", "0.77"),
    ("Time", "80", "95", "70"),
)
_QUALITY_ROWS = (
    "Method PSNR SSIM LPIPS CD Time",
    "Baseline-A 21.3 0.71 0.42 1.20 80",
    "Baseline-B 22.0 0.74 0.38 1.05 95",
    "Ours 23.4 0.81 0.29 0.77 70",
)
_QUALITY_PROSE = (
    "Left column discusses synthetic beads.",
    "Left column ends before the grid.",
    "Right column discusses synthetic beads.",
    "Right column ends before the grid.",
    "Lower left follows the grid.",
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


def _quality_page() -> list[str]:
    """Compact six-column grid from issue 82, drawn at 6 pt under two columns."""
    page = [_text(43, 740, "Synthetic quality exercise", 12)]
    for x, start in ((43, 0), (325, 2)):
        page.extend(_text(x, 712 - 12 * i, _QUALITY_PROSE[start + i]) for i in range(2))
    columns = [48, 139, 236, 336, 436, 538]
    pitch = 8
    top, end = 634, 582
    page.extend([_text(43, 648, "Table 1. Synthetic quality."), "0.35 w"])
    for y in [top - i * pitch for i in range(5)]:
        page.append(f"43 {y} m {end} {y} l S")
    for x in [43, *(column - 4 for column in columns[1:]), end]:
        page.append(f"{x} {top - 4 * pitch} m {x} {top} l S")
    for x, cells in zip(columns, _QUALITY_COLUMNS, strict=True):
        page.extend(_text(x, 629 - pitch * i, cell, 6) for i, cell in enumerate(cells))
    page.extend([_text(43, 551, _QUALITY_PROSE[4]), _text(325, 551, _QUALITY_PROSE[5])])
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

    def test_six_column_grid_is_read_by_row(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = _pdf(Path(folder) / "quality.pdf", [_quality_page()])
            raw, extractor = main_pdf.extract_pages(path)
            self.assertEqual(extractor, "pdftotext")
            raw_lines = [line.strip() for line in raw[0].splitlines() if line.strip()]
            self.assertLess(raw_lines.index("Baseline-A"), raw_lines.index("SSIM"))
            result = main_pdf.read_manuscript_pdf(path)
        lines = [" ".join(line.split()) for line in result.pages[0].splitlines()]
        self.assertEqual([line for line in lines if line in _QUALITY_ROWS], list(_QUALITY_ROWS))
        self.assertEqual([line for line in lines if line in _QUALITY_PROSE], list(_QUALITY_PROSE))
        ours = next(line for line in lines if line.startswith("Ours"))
        self.assertEqual(ours, _QUALITY_ROWS[-1])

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

    def test_only_the_captioned_physical_page_is_repaired(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = _pdf(
                Path(folder) / "three.pdf",
                [[_text(45, 700, "First page marker")], _page("wide"), [_text(45, 700, "Third page marker")]],
            )
            result = main_pdf.read_manuscript_pdf(path)
        self.assertEqual(result.total_pages, 3)
        self.assertEqual(result.pages[0].strip(), "First page marker")
        self.assertEqual(result.pages[2].strip(), "Third page marker")
        self.assertIn("[Page 2]\nFictional geometry exercise", result.text)
        self.assertIn(_EXPECTED_ROWS[2], " ".join(result.pages[1].split()))


@unittest.skipIf(pymupdf is None, "PyMuPDF is needed to read word positions")
class WordPositionTableTests(unittest.TestCase):
    def test_pymupdf_fallback_keeps_rows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = _pdf(Path(folder) / "quality.pdf", [_quality_page()])
            raw, extractor = main_pdf.extract_pages(path, extractor="pymupdf")
            self.assertEqual(extractor, "pymupdf")
            raw_lines = [line.strip() for line in raw[0].splitlines() if line.strip()]
            self.assertLess(raw_lines.index("Baseline-A"), raw_lines.index("SSIM"))
            # CI images have no Poppler binary, so this must succeed from word positions.
            with patch.object(main_pdf.shutil, "which", return_value=None):
                result = main_pdf.read_manuscript_pdf(path, extractor="pymupdf")
        self.assertEqual(result.extractor, "pymupdf")
        lines = [" ".join(line.split()) for line in result.pages[0].splitlines()]
        self.assertEqual([line for line in lines if line in _QUALITY_ROWS], list(_QUALITY_ROWS))
        self.assertEqual([line for line in lines if line in _QUALITY_PROSE], list(_QUALITY_PROSE))

    def test_word_positions_keep_scaled_rows_without_poppler(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            for kind in ("wide", "compact", "narrow"):
                with self.subTest(kind=kind):
                    path = _pdf(Path(folder) / f"{kind}.pdf", [_page(kind)])
                    with patch.object(main_pdf.shutil, "which", return_value=None):
                        result = main_pdf.read_manuscript_pdf(path, extractor="pymupdf")
                    lines = [" ".join(line.split()) for line in result.pages[0].splitlines()]
                    self.assertEqual([line for line in lines if line in _EXPECTED_ROWS], list(_EXPECTED_ROWS))
                    self.assertEqual([line for line in lines if line in _PROSE], list(_PROSE))


class TableRepairFallbackTests(unittest.TestCase):
    plain = "Table A: Fictional measurements\nAgent\nHeat\nRate\nBirch\n11\n21\nCoral\n12\n22\n"
    layout = "Table A: Fictional measurements\nAgent  Heat  Rate\nBirch  11    21\nCoral  12    22\n"

    def test_layout_failures_keep_original_pages(self) -> None:
        for physical in (None, OSError("unavailable")):
            with self.subTest(physical=physical):
                with (
                    patch.object(main_pdf.shutil, "which", return_value="pdftotext"),
                    patch.object(main_pdf, "_read_poppler_layout", side_effect=[physical]),
                ):
                    restored = main_pdf._restore_captioned_tables(
                        Path("sample.pdf"), [self.plain], [[]], None
                    )
                    self.assertEqual(restored, [self.plain])

    def test_ambiguous_pages_keep_the_original(self) -> None:
        fixtures = [
            (self.plain + "11\n", self.layout + "11\n"),
            (self.plain, self.layout.replace("22", "99")),
            (self.plain + "Table B: Separate table\n", self.layout + "Table B: Separate table\n"),
            (self.plain + "Dune\n31\nunknown\n", self.layout + "Dune   31   unknown\n"),
        ]
        for plain, layout in fixtures:
            with self.subTest(layout=layout):
                self.assertEqual(main_pdf._repair_table(plain, layout), plain)

    def test_only_selected_pages_receive_a_layout_attempt(self) -> None:
        oversized = self.plain + ("x" * (128 * 1024))
        pages = ["Plain prose.", oversized, self.plain, self.plain, self.plain]
        with (
            patch.object(main_pdf.shutil, "which", return_value="pdftotext"),
            patch.object(main_pdf, "_TABLE_LAYOUT_PAGE_LIMIT", 2),
            patch.object(main_pdf, "_read_poppler_layout", return_value=self.layout) as read,
        ):
            output = main_pdf._restore_captioned_tables(
                Path("sample.pdf"), pages, [[] for _ in pages], None
            )
        self.assertEqual([call.args[2] for call in read.call_args_list], [3, 4])
        self.assertEqual(output[:2], pages[:2])
        self.assertEqual(output[4], self.plain)
        self.assertIn("Coral  12  22", output[2])
        self.assertIn("Coral  12  22", output[3])

    def test_captioned_pages_are_not_cut_off_by_a_clock(self) -> None:
        with (
            patch.object(main_pdf.shutil, "which", return_value="pdftotext"),
            patch.object(main_pdf, "_read_poppler_layout", return_value=self.layout) as read,
        ):
            output = main_pdf._restore_captioned_tables(
                Path("sample.pdf"), [self.plain] * 3, [[], [], []], None
            )
        self.assertEqual([call.args[2] for call in read.call_args_list], [1, 2, 3])
        self.assertTrue(all("Coral  12  22" in page for page in output))
        source = Path(main_pdf.__file__).read_text(encoding="utf-8")
        self.assertNotIn("monotonic", source)
        self.assertNotIn("Timer", source)

    def test_layout_output_has_a_byte_limit_and_searches_one_page(self) -> None:
        process = MagicMock()
        process.stdout.read.return_value = b"x" * 17
        process.poll.return_value = None
        with (
            patch.object(main_pdf, "_TABLE_LAYOUT_BYTE_LIMIT", 16),
            patch.object(main_pdf.subprocess, "Popen") as popen,
        ):
            popen.return_value.__enter__.return_value = process
            self.assertIsNone(main_pdf._read_poppler_layout("pdftotext", Path("sample.pdf"), 6))
        self.assertEqual(popen.call_args.args[0][1:6], ["-layout", "-f", "6", "-l", "6"])
        self.assertEqual(popen.call_args.kwargs["stderr"], subprocess.DEVNULL)
        process.stdout.read.assert_called_once_with(17)
        process.kill.assert_called_once()

    def test_missing_extra_or_failed_layout_never_repairs_a_page(self) -> None:
        for output, result in ((b"", 0), (b"one\ftwo\f", 0), (b"one\f", 1)):
            with self.subTest(output=output, result=result):
                process = MagicMock()
                process.stdout.read.return_value = output
                process.wait.return_value = result
                process.poll.return_value = result
                with patch.object(main_pdf.subprocess, "Popen") as popen:
                    popen.return_value.__enter__.return_value = process
                    self.assertIsNone(main_pdf._read_poppler_layout("pdftotext", Path("sample.pdf"), 1))

    def test_cell_grouped_with_prose_cannot_use_a_later_matching_line(self) -> None:
        plain = self.plain.replace("Coral\n12\n22\n", "Coral\n12\n22 Discussion\n22\n")
        layout = self.layout + "Discussion\n22\n"
        self.assertEqual(main_pdf._repair_table(plain, layout), plain)

    def test_layout_never_repairs_a_prefix_of_a_wrapped_or_misaligned_table(self) -> None:
        cases = (
            ("Deep\nPine\n13\n23\n", "Deep\nPine   13    23\n"),
            ("Deep\nPine\n13\n23\n", "Deep\n\nPine   13    23\n"),
            ("Deep\nPine\n13\n23\n", "Deep\n\n    Pine   13    23\n"),
            ("Deep\nPine\n13\n23\n", "Deep\nPine   13 23\n"),
            ("Wide timber label\nPine\n13\n23\n", "Wide timber label\n\nPine   13    23\n"),
            ("Wide timber label\nPine 13 23\n", "Wide timber label\n\nPine 13 23\n"),
        )
        for plain_tail, layout_tail in cases:
            with self.subTest(layout=layout_tail):
                plain = self.plain + plain_tail
                self.assertEqual(main_pdf._repair_table(plain, self.layout + layout_tail), plain)

    def test_prose_does_not_request_layout(self) -> None:
        output = subprocess.CompletedProcess([], 0, b"Ordinary prose only.\n")
        with (
            patch.object(main_pdf.shutil, "which", return_value="pdftotext"),
            patch.object(main_pdf.subprocess, "run", return_value=output) as run,
            patch.object(main_pdf, "_read_poppler_layout") as read,
        ):
            self.assertEqual(main_pdf._pdftotext_pages(Path("sample.pdf")), ["Ordinary prose only.\n"])
        self.assertEqual(run.call_count, 1)
        read.assert_not_called()
        with patch.object(main_pdf, "_read_poppler_layout") as read:
            restored = main_pdf._restore_captioned_tables(
                Path("sample.pdf"), ["Ordinary prose only.\n"], [[]], None
            )
        self.assertEqual(restored, ["Ordinary prose only.\n"])
        read.assert_not_called()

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
