"""Paper-level agreement metrics for a score vector.

Spearman and Kendall are against the mean official rating. AUC is accept
versus reject with ties counted as 0.5. Intervals are a 95% paper-level
percentile bootstrap. Undefined and non-finite resamples are skipped. This module does not
read a manuscript and does not fit a coefficient.
"""

from __future__ import annotations

import math
import random
from typing import Any, Callable, Sequence

from .public_calibration import kendall_tau, roc_auc, spearman

BOOTSTRAP_RESAMPLES = 4000
BOOTSTRAP_SEED = 20261021

# Promotion rule R1 has not set a minimum ``defined_resamples / resamples`` ratio.
# Zero defined resamples are invalid. A positive count stays comparable until that rule exists.
SAMPLING_FLOOR: float | None = None


def finite_number(value: Any) -> bool:
    """True for a real finite number. Booleans are not numbers here."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def assess_interval(interval: dict[str, Any] | None) -> dict[str, Any]:
    """Whether a bootstrap interval may be compared with zero.

    A finite, ordered interval with at least one defined resample is comparable.
    A finite interval that collapsed to a point is comparable and ``degenerate``.
    Missing bounds, non-finite bounds, a reversed interval, a non-finite point,
    and zero defined resamples are not comparable. The sampling floor is not applied.
    """
    reason = "undefined"
    low: float | None = None
    high: float | None = None
    if isinstance(interval, dict):
        reason = None
        if "defined_resamples" in interval:
            defined = interval.get("defined_resamples")
            if not finite_number(defined) or float(defined) <= 0.0:
                reason = "empty"
        if reason is None and interval.get("point_nonfinite"):
            reason = "nonfinite"
        if (
            reason is None
            and "point" in interval
            and interval.get("point") is not None
            and not finite_number(interval.get("point"))
        ):
            reason = "nonfinite"
        raw_low = interval.get("low")
        raw_high = interval.get("high")
        if reason is None and (raw_low is None or raw_high is None):
            reason = "undefined"
        if finite_number(raw_low):
            low = float(raw_low)
        if finite_number(raw_high):
            high = float(raw_high)
        if reason is None and (low is None or high is None):
            reason = "nonfinite"
        if reason is None and low is not None and high is not None and low > high:
            reason = "reversed"
    comparable = reason is None
    return {
        "comparable": comparable,
        "degenerate": bool(comparable and low is not None and high is not None and low == high),
        "reason": reason,
        "sampling_floor": SAMPLING_FLOOR,
        "sampling_floor_applied": False,
    }


def annotate_interval(interval: dict[str, Any]) -> dict[str, Any]:
    """Attach the comparability flags. Numeric endpoints are left unchanged."""
    assessment = assess_interval(interval)
    interval["comparable"] = assessment["comparable"]
    interval["degenerate"] = assessment["degenerate"]
    interval["invalid_reason"] = assessment["reason"]
    interval["sampling_floor"] = SAMPLING_FLOOR
    interval["sampling_floor_applied"] = False
    return interval


def _resample_fraction(interval: dict[str, Any]) -> str:
    if "defined_resamples" not in interval or "resamples" not in interval:
        return ""
    defined = interval.get("defined_resamples")
    total = interval.get("resamples")
    if not finite_number(defined) or not finite_number(total):
        return ""
    return f" ({int(defined)}/{int(total)})"


def _linear_percentile(sorted_values: list[float], probability: float) -> float:
    """NumPy's linear percentile, without a NumPy dependency."""
    if not sorted_values:
        raise ValueError("percentile of an empty sample")
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    weight = position - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight


def agreement(scores: Sequence[float], means: Sequence[float], labels: Sequence[int]) -> dict[str, float | None]:
    """Point estimates. ``labels`` is 1 for accept and 0 for reject."""
    score_list = [float(item) for item in scores]
    mean_list = [float(item) for item in means]
    label_list = [int(item) for item in labels]
    errors = [score - mean for score, mean in zip(score_list, mean_list, strict=True)]
    absolute = [abs(item) for item in errors]
    return {
        "n": float(len(score_list)),
        "spearman": spearman(score_list, mean_list),
        "kendall": kendall_tau(score_list, mean_list),
        "auc": roc_auc(score_list, label_list),
        "mae": (sum(absolute) / len(absolute)) if absolute else None,
        "bias": (sum(errors) / len(errors)) if errors else None,
    }


def bootstrap_interval(
    scores: Sequence[float],
    means: Sequence[float],
    labels: Sequence[int],
    statistic: str,
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Percentile interval for one statistic. Constant-score resamples are omitted."""
    score_list = [float(item) for item in scores]
    mean_list = [float(item) for item in means]
    label_list = [int(item) for item in labels]
    count = len(score_list)
    if not (count == len(mean_list) == len(label_list)):
        raise ValueError("scores, means, and labels must have the same length")
    if count == 0:
        return annotate_interval(
            {
                "statistic": statistic,
                "point": None,
                "low": None,
                "high": None,
                "defined_resamples": 0,
                "resamples": resamples,
                "seed": seed,
                "point_nonfinite": False,
            }
        )
    point = agreement(score_list, mean_list, label_list).get(statistic)
    point_nonfinite = point is not None and not finite_number(point)
    if point_nonfinite:
        point = None
    rng = random.Random(seed)
    sample: list[float] = []
    for _ in range(resamples):
        indexes = [rng.randrange(count) for _ in range(count)]
        drawn_scores = [score_list[index] for index in indexes]
        drawn_means = [mean_list[index] for index in indexes]
        drawn_labels = [label_list[index] for index in indexes]
        value = agreement(drawn_scores, drawn_means, drawn_labels).get(statistic)
        if not finite_number(value):
            continue
        sample.append(float(value))
    sample.sort()
    if not sample:
        low = high = None
    else:
        low = _linear_percentile(sample, 0.025)
        high = _linear_percentile(sample, 0.975)
    return annotate_interval(
        {
            "statistic": statistic,
            "point": point,
            "low": low,
            "high": high,
            "defined_resamples": len(sample),
            "resamples": resamples,
            "seed": seed,
            "point_nonfinite": point_nonfinite,
        }
    )


def metric_row(
    scores: Sequence[float],
    means: Sequence[float],
    labels: Sequence[int],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    point = agreement(scores, means, labels)
    intervals = {
        name: bootstrap_interval(scores, means, labels, name, resamples=resamples, seed=seed)
        for name in ("spearman", "kendall", "auc", "mae", "bias")
    }
    return {"point": point, "intervals": intervals}


def format_interval(interval: dict[str, Any]) -> str:
    """Point and percentile interval, with ``defined_resamples/resamples`` when those fields exist.

    A degenerate finite interval is marked ``degenerate``. An interval that cannot
    be compared with zero is marked with its reason instead of looking like a pass.
    """
    if not isinstance(interval, dict):
        return "n/a undefined"
    assessment = assess_interval(interval)
    fraction = _resample_fraction(interval)
    point = float(interval["point"]) if finite_number(interval.get("point")) else None
    if not assessment["comparable"]:
        reason = assessment["reason"] or "invalid"
        if point is None:
            return f"n/a{fraction} {reason}"
        return f"{point:.3f}{fraction} {reason}"
    if point is None:
        return f"n/a{fraction}"
    low = float(interval["low"])
    high = float(interval["high"])
    text = f"{point:.3f} [{low:.3f}, {high:.3f}]"
    if assessment["degenerate"]:
        text += " degenerate"
    return text + fraction


class RankScoreError(ValueError):
    """A locked rank is missing, non-finite, or outside the venue scale."""


def locked_rank_score(value: Any) -> float:
    """A finite venue rank on [1, 10]. The message does not echo the value."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RankScoreError("locked rank is not a finite score")
    number = float(value)
    if not math.isfinite(number) or number < 1.0 or number > 10.0:
        raise RankScoreError("locked rank is outside the venue scale")
    return number


def candidate_table(
    records: Sequence[dict[str, Any]],
    score_of: Callable[[dict[str, Any], str], float | None],
    names: Sequence[str],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
    require_complete: bool = False,
) -> dict[str, dict[str, Any]]:
    """Metrics per candidate. A record needs ``human_mean``, ``accept``, and the score source.

    ``require_complete`` refuses a missing score instead of dropping that paper.
    The metric denominator then stays equal to the number of records.
    """
    table: dict[str, dict[str, Any]] = {}
    means = [float(item["human_mean"]) for item in records]
    labels = [1 if item.get("accept") else 0 for item in records]
    for name in names:
        scores: list[float] = []
        kept_means: list[float] = []
        kept_labels: list[int] = []
        for record, mean, label in zip(records, means, labels, strict=True):
            value = score_of(record, name)
            if value is None:
                if require_complete:
                    raise RankScoreError("locked rank is missing")
                continue
            scores.append(float(value))
            kept_means.append(mean)
            kept_labels.append(label)
        if require_complete and len(scores) != len(records):
            raise RankScoreError("locked metric denominator does not match the scored set")
        table[name] = metric_row(scores, kept_means, kept_labels, resamples=resamples, seed=seed)
        table[name]["n"] = len(scores)
    return table
