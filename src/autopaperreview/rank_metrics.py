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
    a missing resample count, and zero defined resamples are not comparable.
    The sampling floor is not applied.
    """
    reason = "undefined"
    low: float | None = None
    high: float | None = None
    if isinstance(interval, dict):
        reason = None
        if "defined_resamples" not in interval or "resamples" not in interval:
            reason = "empty"
        else:
            defined = interval.get("defined_resamples")
            total = interval.get("resamples")
            if (
                not finite_number(defined)
                or not finite_number(total)
                or float(defined) <= 0.0
                or float(total) <= 0.0
            ):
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


# Mean-rating tiers used by the locked dev manifest. Ordinal scores are only a
# structure diagnosis of the decision, not a model score.
TIER_ORDER = ("clear_reject", "borderline_reject", "borderline_accept", "clear_accept")
_TIER_INDEX = {name: index for index, name in enumerate(TIER_ORDER)}


def _midranks(values: Sequence[float]) -> list[float]:
    """1-based average ranks. Ties share the mean of the ranks they cover.

    This is the same ranking ``public_calibration.spearman`` uses. Within-tier
    Spearman is a different statistic and is not a term in the covariance split.
    """
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    cursor = 0
    while cursor < len(values):
        end = cursor
        while end + 1 < len(values) and values[order[end + 1]] == values[order[cursor]]:
            end += 1
        average = (cursor + end) / 2 + 1
        for index in range(cursor, end + 1):
            ranks[order[index]] = average
        cursor = end + 1
    return ranks


def _population_covariance(left: Sequence[float], right: Sequence[float]) -> float:
    count = len(left)
    if count == 0:
        return 0.0
    mean_left = sum(left) / count
    mean_right = sum(right) / count
    return sum((x - mean_left) * (y - mean_right) for x, y in zip(left, right, strict=True)) / count


def rank_covariance_decomposition(
    scores: Sequence[float],
    outcomes: Sequence[float],
    tiers: Sequence[str],
) -> dict[str, Any]:
    """Split the covariance of global average ranks into between-tier and within-tier parts.

    Both rank vectors are computed once on the full sample, with ties sharing an
    average rank. The population law of total covariance then makes
    ``between + within == total``. Averaging the within-tier Spearman values is
    not that split and is not returned as one.
    """
    score_list = [float(item) for item in scores]
    outcome_list = [float(item) for item in outcomes]
    tier_list = [str(item) for item in tiers]
    count = len(score_list)
    if not (count == len(outcome_list) == len(tier_list)):
        raise ValueError("scores, outcomes, and tiers must have the same length")
    unknown = sorted({tier for tier in tier_list if tier not in _TIER_INDEX})
    if unknown:
        raise ValueError(f"unknown tier: {unknown[0]}")
    if count == 0:
        return {
            "n": 0,
            "total_covariance": 0.0,
            "between_covariance": 0.0,
            "within_covariance": 0.0,
            "absolute_gap": 0.0,
        }
    rank_score = _midranks(score_list)
    rank_outcome = _midranks(outcome_list)
    mean_score = sum(rank_score) / count
    mean_outcome = sum(rank_outcome) / count
    total = _population_covariance(rank_score, rank_outcome)
    grouped: dict[str, list[tuple[float, float]]] = {name: [] for name in TIER_ORDER}
    for score_rank, outcome_rank, tier in zip(rank_score, rank_outcome, tier_list, strict=True):
        grouped[tier].append((score_rank, outcome_rank))
    between = 0.0
    within = 0.0
    for pairs in grouped.values():
        if not pairs:
            continue
        size = len(pairs)
        group_score = sum(item[0] for item in pairs) / size
        group_outcome = sum(item[1] for item in pairs) / size
        between += (size / count) * (group_score - mean_score) * (group_outcome - mean_outcome)
        within += sum((item[0] - group_score) * (item[1] - group_outcome) for item in pairs) / count
    return {
        "n": count,
        "total_covariance": total,
        "between_covariance": between,
        "within_covariance": within,
        "absolute_gap": abs(total - (between + within)),
    }


def _pair_decision_auc(
    scores: Sequence[float],
    labels: Sequence[int],
    tiers: Sequence[str],
    *,
    same_tier: bool | None,
) -> dict[str, float | int | None]:
    """AUC on accept/reject pairs filtered by whether the two papers share a tier."""
    positive = [(float(score), tier) for score, label, tier in zip(scores, labels, tiers, strict=True) if label == 1]
    negative = [(float(score), tier) for score, label, tier in zip(scores, labels, tiers, strict=True) if label == 0]
    wins = 0.0
    total = 0
    for high, high_tier in positive:
        for low, low_tier in negative:
            shared = high_tier == low_tier
            if same_tier is True and not shared:
                continue
            if same_tier is False and shared:
                continue
            total += 1
            if high > low:
                wins += 1.0
            elif high == low:
                wins += 0.5
    return {
        "auc": (wins / total) if total else None,
        "pairs": total,
    }


def _adjacent_tier_auc(scores: Sequence[float], tiers: Sequence[str]) -> dict[str, float | None]:
    """How well ``scores`` separate each pair of neighboring tiers. The higher tier is the positive class."""
    found: dict[str, float | None] = {}
    for low, high in zip(TIER_ORDER, TIER_ORDER[1:], strict=False):
        selected_scores: list[float] = []
        selected_labels: list[int] = []
        for score, tier in zip(scores, tiers, strict=True):
            if tier == high:
                selected_scores.append(float(score))
                selected_labels.append(1)
            elif tier == low:
                selected_scores.append(float(score))
                selected_labels.append(0)
        found[f"{low} vs {high}"] = roc_auc(selected_scores, selected_labels) if selected_scores else None
    return found


def tier_decision_structure(tiers: Sequence[str], labels: Sequence[int]) -> dict[str, Any]:
    """Pair counts and the AUC of the tier ordinal against the accept/reject label.

    The ordinal is clear_reject < borderline_reject < borderline_accept < clear_accept.
    Ties inside a tier count as 0.5. This uses no model score.
    """
    tier_list = [str(item) for item in tiers]
    label_list = [int(item) for item in labels]
    if len(tier_list) != len(label_list):
        raise ValueError("tiers and labels must have the same length")
    unknown = sorted({tier for tier in tier_list if tier not in _TIER_INDEX})
    if unknown:
        raise ValueError(f"unknown tier: {unknown[0]}")
    bad = sorted({label for label in label_list if label not in (0, 1)})
    if bad:
        raise ValueError("labels must be 1 for accept and 0 for reject")
    ordinal = [float(_TIER_INDEX[tier]) for tier in tier_list]
    positive = sum(label_list)
    negative = len(label_list) - positive
    same = 0
    for tier in TIER_ORDER:
        accept = sum(1 for name, label in zip(tier_list, label_list, strict=True) if name == tier and label == 1)
        reject = sum(1 for name, label in zip(tier_list, label_list, strict=True) if name == tier and label == 0)
        same += accept * reject
    pairs = positive * negative
    return {
        "n": len(tier_list),
        "n_accept": positive,
        "n_reject": negative,
        "pos_neg_pairs": pairs,
        "same_tier_pairs": same,
        "cross_tier_pairs": pairs - same,
        "tier_diagnostic_auc": roc_auc(ordinal, label_list),
        "denominator": pairs,
    }


def tier_rank_report(
    scores: Sequence[float],
    outcomes: Sequence[float],
    tiers: Sequence[str],
    labels: Sequence[int],
) -> dict[str, Any]:
    """Per-tier correlation, decision AUCs, adjacent-tier AUC, and leave-one-tier sensitivity.

    ``scores`` are the model values. ``outcomes`` are the human means used for
    Spearman. ``labels`` are 1 for accept and 0 for reject. Covariance parts use
    global average ranks. Each tier's Spearman is recomputed inside that tier
    and is reported beside the covariance split, not instead of it.
    """
    score_list = [float(item) for item in scores]
    outcome_list = [float(item) for item in outcomes]
    tier_list = [str(item) for item in tiers]
    label_list = [int(item) for item in labels]
    count = len(score_list)
    if not (count == len(outcome_list) == len(tier_list) == len(label_list)):
        raise ValueError("scores, outcomes, tiers, and labels must have the same length")
    covariance = rank_covariance_decomposition(score_list, outcome_list, tier_list)
    per_tier: dict[str, dict[str, Any]] = {}
    for name in TIER_ORDER:
        indexes = [index for index, tier in enumerate(tier_list) if tier == name]
        chosen_scores = [score_list[index] for index in indexes]
        chosen_outcomes = [outcome_list[index] for index in indexes]
        chosen_labels = [label_list[index] for index in indexes]
        per_tier[name] = {
            "n": len(indexes),
            "n_accept": sum(chosen_labels),
            "n_reject": len(chosen_labels) - sum(chosen_labels),
            "spearman": spearman(chosen_scores, chosen_outcomes) if len(indexes) >= 2 else None,
            "decision_auc": roc_auc(chosen_scores, chosen_labels) if chosen_labels else None,
        }
    same = _pair_decision_auc(score_list, label_list, tier_list, same_tier=True)
    cross = _pair_decision_auc(score_list, label_list, tier_list, same_tier=False)
    overall_spearman = spearman(score_list, outcome_list) if count >= 2 else None
    overall_auc = roc_auc(score_list, label_list) if count else None
    sensitivity: dict[str, dict[str, Any]] = {}
    for name in TIER_ORDER:
        kept = [index for index, tier in enumerate(tier_list) if tier != name]
        kept_scores = [score_list[index] for index in kept]
        kept_outcomes = [outcome_list[index] for index in kept]
        kept_labels = [label_list[index] for index in kept]
        kept_spearman = spearman(kept_scores, kept_outcomes) if len(kept) >= 2 else None
        kept_auc = roc_auc(kept_scores, kept_labels) if kept else None
        sensitivity[name] = {
            "n": len(kept),
            "n_accept": sum(kept_labels),
            "n_reject": len(kept_labels) - sum(kept_labels),
            "spearman": kept_spearman,
            "auc": kept_auc,
            "spearman_delta": (
                None
                if kept_spearman is None or overall_spearman is None
                else kept_spearman - overall_spearman
            ),
            "auc_delta": None if kept_auc is None or overall_auc is None else kept_auc - overall_auc,
        }
    return {
        "n": count,
        "n_accept": sum(label_list),
        "n_reject": count - sum(label_list),
        "spearman": overall_spearman,
        "decision_auc": overall_auc,
        "covariance": covariance,
        "per_tier": per_tier,
        "same_tier_decision_auc": same,
        "cross_tier_decision_auc": cross,
        "adjacent_tier_auc": _adjacent_tier_auc(score_list, tier_list),
        "leave_one_tier_out": sensitivity,
        "denominators": {
            "n": count,
            "pos_neg_pairs": same["pairs"] + cross["pairs"],
            "same_tier_pairs": same["pairs"],
            "cross_tier_pairs": cross["pairs"],
        },
    }
