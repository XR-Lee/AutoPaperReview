"""Aggregate before/after text for the PDF fidelity change. No document text in the report."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from autopaperreview.main_pdf import read_manuscript_pdf
from tests.test_main_pdf import _paper

REPO_ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "pdf_text_fidelity_diff",
    REPO_ROOT / "scripts" / "pdf_text_fidelity_diff.py",
)
assert _SPEC is not None and _SPEC.loader is not None
diff = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(diff)


class PdfTextFidelityDiffTests(unittest.TestCase):
    def test_synthetic_roles_match_the_two_fixes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            cases = diff.write_synthetic(Path(folder))
            prose_before, prose_after = diff.texts(cases["prose"])
            prose = diff.measure(cases["prose"])
            table = diff.measure(cases["table"])
            cells = diff.measure(cases["cells"])
            kept = {item["value"] for item in read_manuscript_pdf(cases["cells"]).preserved_numeric_lines}
        self.assertEqual(prose_before, prose_after)
        self.assertFalse(prose["changed"])
        self.assertEqual(prose["tokens_added"], 0)
        self.assertEqual(prose["tokens_removed"], 0)
        self.assertEqual(prose["tokens_reordered"], 0)
        self.assertTrue(table["order_only"])
        self.assertEqual(table["tokens_added"], 0)
        self.assertEqual(table["tokens_removed"], 0)
        self.assertGreater(table["tokens_reordered"], 0)
        self.assertTrue(cells["multiset_changed"])
        self.assertGreaterEqual(cells["tokens_added"], 4)
        self.assertEqual(cells["tokens_removed"], 0)
        self.assertEqual(kept, {"1269", "100", "2048", "350"})

    def test_legacy_baseline_still_deletes_non_sequence_cells(self) -> None:
        """The fd9799e strip is the before side, and it still drops the issue cells."""

        def page(index: int, *, table: bool = False) -> str:
            lines = []
            for offset in range(25):
                lines += [f"{index * 54 + offset:03d}", f"Body sentence {offset} on page {index}."]
            if table:
                lines += ["Ours", "1269", "100", "Baseline", "2048", "350"]
            return "\n".join(lines)

        cleaned = diff.legacy_strip_page_furniture([page(index, table=(index == 1)) for index in range(4)])
        self.assertNotIn("1269", cleaned[1])
        self.assertNotIn("100", cleaned[1])
        self.assertNotIn("2048", cleaned[1])
        self.assertNotIn("350", cleaned[1])
        self.assertIn("Ours", cleaned[1])

    def test_bead_manuscript_text_is_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            pdf = _paper(Path(folder) / "paper.pdf")
            before, after = diff.texts(pdf)
        self.assertEqual(before, after)

    def test_cli_prints_aggregates_only(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "pdf_text_fidelity_diff.py")],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, "")
        report = json.loads(completed.stdout)
        self.assertEqual(
            set(report),
            {
                "papers",
                "papers_unreadable",
                "papers_changed",
                "papers_multiset_changed",
                "papers_order_only",
                "tokens_added",
                "tokens_removed",
                "tokens_reordered",
            },
        )
        self.assertEqual(report["papers"], 3)
        self.assertEqual(report["papers_unreadable"], 0)
        self.assertEqual(report["papers_changed"], 2)
        self.assertEqual(report["papers_order_only"], 1)
        self.assertEqual(report["papers_multiset_changed"], 1)
        self.assertGreaterEqual(report["tokens_added"], 4)
        self.assertEqual(report["tokens_removed"], 0)
        self.assertGreater(report["tokens_reordered"], 0)
        for secret in ("1269", "2048", "Baseline", "PSNR", "bead", "/", "Table"):
            self.assertNotIn(secret, completed.stdout)
            self.assertNotIn(secret, completed.stderr)

    def test_a_private_directory_contributes_counts_only(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            private = root / "hold"
            private.mkdir()
            cases = diff.write_synthetic(private)
            # A name that must not appear in the report.
            secret_name = "forum-not-a-real-id-abc123.pdf"
            cases["prose"].replace(private / secret_name)
            (private / "broken.pdf").write_bytes(b"%PDF-1.4\nnot a document\n")
            completed = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "pdf_text_fidelity_diff.py"),
                    "--no-synthetic",
                    "--pdf-dir",
                    str(private),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        report = json.loads(completed.stdout)
        self.assertEqual(report["papers"], 4)
        self.assertEqual(report["papers_unreadable"], 1)
        self.assertEqual(report["papers_changed"], 2)
        self.assertNotIn(secret_name, completed.stdout)
        self.assertNotIn(secret_name, completed.stderr)
        self.assertNotIn(str(private), completed.stdout)
        self.assertNotIn(str(private), completed.stderr)
        for secret in ("1269", "Baseline", "PSNR"):
            self.assertNotIn(secret, completed.stdout)
