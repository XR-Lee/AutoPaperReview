"""Paired stratified bootstrap for the promotion benchmark.

The procedure is fixed in ``benchmark-v1.md``. A resample draws papers with
replacement inside each stratum, keeps each stratum's size, and applies the
same draw to both arms. The recorded difference is pre-release minus main.
The interval is the linear 2.5 and 97.5 percentiles of the defined resamples.
Non-finite resample values are omitted, the same way an undefined statistic is
omitted. A non-finite, reversed, or empty interval cannot be read as "no
degradation". The minimum share of defined resamples is not set here:
``rank_metrics.SAMPLING_FLOOR`` stays unset until promotion rule R1 chooses it.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from typing import Any, Callable, Sequence

from autopaperreview.rank_metrics import SAMPLING_FLOOR, assess_interval, finite_number

RESAMPLES = 4000
SEED = 20261029


def linear_percentile(sorted_values: Sequence[float], probability: float) -> float:
    """Same linear percentile as ``rank_metrics._linear_percentile``."""
    if not sorted_values:
        raise ValueError("percentile of an empty sample")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = (len(sorted_values) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(sorted_values[lower])
    weight = position - lower
    return float(sorted_values[lower]) * (1.0 - weight) + float(sorted_values[upper]) * weight


def stratified_indexes(strata: Sequence[str], *, resamples: int, seed: int) -> list[list[int]]:
    """Index draws. Stratum order is sorted by name so the seed does not depend on row order."""
    pools: dict[str, list[int]] = defaultdict(list)
    for index, stratum in enumerate(strata):
        pools[str(stratum)].append(index)
    rng = random.Random(seed)
    draws: list[list[int]] = []
    names = sorted(pools)
    for _ in range(resamples):
        chosen: list[int] = []
        for name in names:
            pool = pools[name]
            chosen.extend(pool[rng.randrange(len(pool))] for _ in range(len(pool)))
        draws.append(chosen)
    return draws


def paired_difference(
    rows: Sequence[dict[str, Any]],
    metric: Callable[[Sequence[dict[str, Any]]], float | None],
    *,
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> dict[str, Any]:
    """Point difference and paired stratified 95% interval.

    ``metric`` receives a list of row dicts and returns the arm-specific
    contrast's statistic on that list, or ``None`` when the statistic is
    undefined. Callers pass a closure that reads both arms from each row and
    returns pre-release minus main.
    """
    point = metric(rows)
    point_nonfinite = point is not None and not finite_number(point)
    if point_nonfinite or point is None:
        stored_point = None
    else:
        stored_point = float(point)
    draws = stratified_indexes(
        [str(row["stratum"]) for row in rows],
        resamples=resamples,
        seed=seed,
    )
    defined: list[float] = []
    for indexes in draws:
        sample = [rows[index] for index in indexes]
        value = metric(sample)
        if not finite_number(value):
            continue
        defined.append(float(value))
    if defined:
        ordered = sorted(defined)
        low: float | None = linear_percentile(ordered, 0.025)
        high: float | None = linear_percentile(ordered, 0.975)
    else:
        low = high = None
    interval = {
        "point": stored_point,
        "low": low,
        "high": high,
        "defined_resamples": len(defined),
        "resamples": resamples,
        "seed": seed,
        "n": len(rows),
        "point_nonfinite": point_nonfinite,
    }
    assessment = assess_interval(interval)
    interval["comparable"] = assessment["comparable"]
    interval["degenerate"] = assessment["degenerate"]
    interval["invalid_reason"] = assessment["reason"]
    interval["sampling_floor"] = SAMPLING_FLOOR
    interval["sampling_floor_applied"] = False
    return interval


def worse_beyond_interval(interval: dict[str, Any], *, higher_is_better: bool) -> bool:
    """True when the 95% interval lies entirely on the worse side of zero.

    An undefined, non-finite, reversed, or empty interval is not evidence of
    "no degradation": this returns True so a pass rule cannot treat it as safe.
    A finite point interval, including a zero-width interval, is judged from its
    endpoints. True here is not by itself a claim that the estimate got worse;
    ``intervals_allow_pass`` keeps that case separate from a blocked interval.
    """
    if not assess_interval(interval).get("comparable"):
        return True
    low = float(interval["low"])
    high = float(interval["high"])
    if higher_is_better:
        return high < 0.0
    return low > 0.0


def intervals_allow_pass(required: Sequence[tuple[dict[str, Any] | None, bool]]) -> dict[str, Any]:
    """PASS only when every required interval is comparable and none is worse beyond zero.

    A missing interval, a non-finite interval, a reversed interval, or zero
    defined resamples blocks the pass. Those blocks are counted apart from
    intervals that are finite and entirely on the worse side of zero.
    ``sampling_floor_applied`` stays false until R1 sets ``SAMPLING_FLOOR``.
    """
    if not required:
        return {
            "pass": False,
            "blocked": 0,
            "worse": 0,
            "reason": "no_required_intervals",
            "sampling_floor": SAMPLING_FLOOR,
            "sampling_floor_applied": False,
        }
    blocked = 0
    worse = 0
    for interval, higher_is_better in required:
        if not isinstance(interval, dict) or not assess_interval(interval)["comparable"]:
            blocked += 1
            continue
        if worse_beyond_interval(interval, higher_is_better=higher_is_better):
            worse += 1
    return {
        "pass": blocked == 0 and worse == 0,
        "blocked": blocked,
        "worse": worse,
        "reason": None if blocked == 0 and worse == 0 else "blocked_or_worse",
        "sampling_floor": SAMPLING_FLOOR,
        "sampling_floor_applied": False,
    }
