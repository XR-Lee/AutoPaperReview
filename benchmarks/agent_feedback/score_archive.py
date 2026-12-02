"""Recompute the paired choice summary from the archived trial rows.

The archive stores graded rows, not the model responses, so this script cannot
regenerate the experiment. It only replays the comparison that the rows support.
"""

from __future__ import annotations

import json
import math
from pathlib import Path


def _bit(trial: dict) -> int:
    return 1 if trial.get("correct") is True else 0


def _mcnemar_exact(improved: int, worse: int) -> float:
    discordant = improved + worse
    if discordant == 0:
        return 1.0
    smaller = min(improved, worse)
    total = sum(math.comb(discordant, index) for index in range(smaller + 1))
    return 2 * total / (2**discordant)


def _wald_interval(diffs: list[int]) -> tuple[float, float, float]:
    count = len(diffs)
    mean = sum(diffs) / count
    variance = sum((value - mean) ** 2 for value in diffs) / (count - 1)
    margin = 1.959963984540054 * math.sqrt(variance / count)
    return mean, mean - margin, mean + margin


def paired_choice(results: dict) -> dict:
    """Baseline versus the archived disjoint-evidence arm. A missing score is incorrect."""
    arms = results["choice"]
    baseline = {(row["case"], row["version"]): row for row in arms["baseline"]["trials"]}
    final = {
        (row["case"], row["version"]): row
        for row in arms["disjoint_evidence_and_dispatch"]["trials"]
    }
    keys = sorted(set(baseline) | set(final))
    ties = improved = worse = 0
    diffs = []
    for key in keys:
        change = _bit(final.get(key, {})) - _bit(baseline.get(key, {}))
        diffs.append(change)
        if change > 0:
            improved += 1
        elif change < 0:
            worse += 1
        else:
            ties += 1
    mean, low, high = _wald_interval(diffs)
    return {
        "n": len(keys),
        "ties": ties,
        "improved": improved,
        "worse": worse,
        "mcnemar_exact_two_sided": _mcnemar_exact(improved, worse),
        "paired_difference_mean": mean,
        "paired_wald_95": [low, high],
        "significant": not (low <= 0 <= high) and _mcnemar_exact(improved, worse) < 0.05,
        "second_grader": False,
    }


def main() -> None:
    path = Path(__file__).with_name("results.json")
    results = json.loads(path.read_text(encoding="utf-8"))
    summary = paired_choice(results)
    summary["source"] = str(path)
    summary["note"] = (
        "Archived pilot rows. Not a measurement of the current validator, "
        "and not significant. Free-text and re-review grades have one grader."
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
