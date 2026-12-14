"""Exclusive terminal states for an evaluation summary.

Accuracy uses only ``scored`` rows. An error-state record never contributes a
score, a correctness bit, or a rank. When nothing is scored, accuracy is empty
rather than zero. The counts are a pure function of the labels the caller
passes, so repeating the summary does not change them.

The promotion sampling floor is not chosen here. ``rank_metrics.SAMPLING_FLOOR``
stays unset until that rule is fixed.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

TERMINAL_STATES = (
    "scored",
    "eval_error",
    "abstained",
    "unscorable",
    "incomplete",
    "skipped",
)


def summarize_labels(labels: Sequence[str], *, accuracy: float | None = None) -> dict[str, Any]:
    """``planned`` is the number of labels. It equals the sum of the six states."""
    counts = {name: 0 for name in TERMINAL_STATES}
    for label in labels:
        if label not in counts:
            raise ValueError(f"unknown terminal state {label!r}")
        counts[label] += 1
    planned = len(labels)
    scored = counts["scored"]
    errors = counts["eval_error"]
    denominator = scored + errors
    if scored == 0 or accuracy is None or not _finite_accuracy(accuracy):
        reported = None
    else:
        reported = float(accuracy)
    return {
        "planned": planned,
        "counts": counts,
        "balanced": sum(counts.values()) == planned,
        "scored": scored,
        "error_count": errors,
        "error_rate": (errors / denominator) if denominator else 0.0,
        "accuracy": reported,
    }


def record_blocks_accuracy(status: Mapping[str, Any] | None, score: Mapping[str, Any] | None) -> bool:
    """True when a stored score must not enter an accuracy denominator.

    A status of ``error`` or ``failed``, or an error flag left on the score
    itself, blocks the row. A missing status does not. Callers still decide
    whether a clean score is usable.
    """
    state = dict(status or {})
    if state.get("state") in {"error", "failed"} or state.get("eval_error") is True:
        return True
    if not isinstance(score, Mapping):
        return False
    if score.get("state") in {"error", "failed"} or score.get("eval_error") is True:
        return True
    message = score.get("error")
    return isinstance(message, str) and bool(message.strip())


def parsed_row_terminal(row: Mapping[str, Any], *, tier_known: bool) -> str:
    """One CVPR parsed file, one terminal state. A stale score next to an error is not scored."""
    status = row.get("status")
    if status == "skipped":
        return "skipped"
    if status == "abstained" or row.get("abstained") is True:
        return "abstained"
    if status in {"error", "failed"} or row.get("eval_error") is True:
        return "eval_error"
    message = row.get("error")
    if isinstance(message, str) and message.strip():
        return "eval_error"
    if "score" not in row or row.get("predicted_tier") in (None, ""):
        return "incomplete"
    score = row.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(float(score)):
        return "unscorable"
    if not tier_known:
        return "unscorable"
    return "scored"


def _finite_accuracy(value: float) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))
