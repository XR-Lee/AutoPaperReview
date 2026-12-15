#!/usr/bin/env python3
"""Offline digest and rank comparison for the text-only figure-instruction change.

``--prompt-digest`` prints SHA-256 of a synthetic forecast user message under
the vision wording and under the command wording. The system prompt and the
forecast task are the same for both. This does not call a model.

``--before`` and ``--after`` read two local caches laid out like a calibration
cache (``papers/*/project/our_score.json`` and ``papers/*/heldout/human.json``).
The printed JSON is aggregates only: counts and rank metrics. It does not
print a paper id, a title, or a per-paper score.

Example, after two local command-transport forecast caches exist::

    PYTHONPATH=src python3 scripts/modality_rank_compare.py --prompt-digest
    PYTHONPATH=src python3 scripts/modality_rank_compare.py \
        --before workdir/gate1-before --after workdir/gate1-after \
        --output workdir/modality-rank-compare.json

The paired difference is after minus before. The script does not decide a
promotion. Gate 1 itself is run separately, with a local command, and is not
invoked here.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
for entry in (str(ROOT), str(SRC)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from autopaperreview.modality import compare_rank_caches, prompt_digest_report  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prompt-digest",
        action="store_true",
        help="print synthetic forecast prompt digests and exit",
    )
    parser.add_argument("--before", type=Path, help="local rank cache from the previous wording")
    parser.add_argument("--after", type=Path, help="local rank cache from the text-only wording")
    parser.add_argument("--output", type=Path, help="write the aggregate JSON here as well as stdout")
    parser.add_argument("--resamples", type=int, default=4000)
    parser.add_argument("--seed", type=int, default=20261029)
    parser.add_argument(
        "--grounded-weaknesses",
        action="store_true",
        help="digest the optional grounded-weaknesses forecast task; both arms still share it",
    )
    args = parser.parse_args(argv)
    if args.prompt_digest:
        report = prompt_digest_report(grounded_weaknesses=args.grounded_weaknesses)
        json.dump(report, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
        return 0
    if args.before is None or args.after is None:
        parser.error("pass --prompt-digest, or both --before and --after")
    try:
        report = compare_rank_caches(
            args.before,
            args.after,
            resamples=args.resamples,
            seed=args.seed,
        )
    except ValueError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    sys.stdout.write(text)
    if args.output is not None:
        from autopaperreview.public_calibration import assert_local_only

        destination = assert_local_only(args.output)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
