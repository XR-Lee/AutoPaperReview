"""Render a standardized experimental data report from aggregate JSON inputs.

The input directory and the Markdown output stay outside the git checkout.
The rendered report is aggregate only. A confidentiality scan fails the
command when a paper id, title, or per-paper score appears.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from autopaperreview.exp_report import main

if __name__ == "__main__":
    raise SystemExit(main())
