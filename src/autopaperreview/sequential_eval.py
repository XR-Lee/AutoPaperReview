"""Small-sample sequential evaluation for research comparisons.

The locked ``forecast-k1`` rank path is not used here. Callers pass already
scored rows. Task A watches paired score drift against a cached A/A reference.
Task B screens a candidate with a group-sequential rule and a stratified
leave-one-out jackknife standard error. Nested samples are deterministic.
This module does not call a model and does not write paper identifiers to
stdout.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .public_calibration import kendall_tau, roc_auc, spearman
from .rank_metrics import TIER_ORDER, finite_number

LOOKS_4 = (24, 48, 96, 192)
LOOKS_5 = (24, 48, 96, 192, 400)
WIN_Z_4 = (6.23, 4.33, 2.96, 1.97)
KILL_Z_4 = (2.07, 1.99, 1.77, 1.56)
WIN_Z_5 = (math.inf, 6.36, 4.43, 3.03, 1.97)
KILL_Z_5 = (2.33, 2.26, 2.03, 1.79, 1.55)
TARGET_GAIN = {"spearman": 0.06, "auc": 0.05, "mae": 0.06}
DRIFT_LOOKS = (24, 48, 96)
PAPERS_PER_TIER_BASE = 6
READOUTS = ("forecast-k1", "forecast-k2", "forecast-k3")
PRIMARY_METRICS = ("spearman", "auc", "mae")
GUARDRAIL_METRICS = ("spearman", "auc", "mae")

# Documented checkpoints. The general critical-value functions must match these
# at the printed precision.
T_CRIT_N24 = 2.81
VAR_RATIO_N24 = 1.79
VAR_RATIO_N48 = 1.53


class SequentialEvalError(ValueError):
    """A sequential evaluation input is missing, inconsistent, or undefined."""


def _as_float(value: Any, *, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SequentialEvalError(f"{what} is not a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise SequentialEvalError(f"{what} is not a finite number")
    return number


def _require_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        raise SequentialEvalError("sequential evaluation needs at least one row")
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            raise SequentialEvalError("each sequential row must be an object")
        paper_id = str(row.get("id") or "")
        if not paper_id:
            raise SequentialEvalError("each sequential row needs an id")
        if paper_id in seen:
            raise SequentialEvalError("duplicate sequential row id")
        seen.add(paper_id)
        tier = str(row.get("tier") or "")
        if tier not in TIER_ORDER:
            raise SequentialEvalError("each sequential row needs one of the four tiers")
        cleaned.append(dict(row))
        cleaned[-1]["id"] = paper_id
        cleaned[-1]["tier"] = tier
    return cleaned


def _by_tier(rows: Sequence[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {name: [] for name in TIER_ORDER}
    for row in rows:
        grouped[str(row["tier"])].append(dict(row))
    return grouped


def nested_stratified_sample(
    rows: Sequence[Mapping[str, Any]],
    n: int,
    *,
    rotation: int = 0,
    candidate_id: str | None = None,
) -> list[dict[str, Any]]:
    """Deterministic nested stratified sample of ``n`` rows.

    ``n`` must be a multiple of the four tiers. Task A rotates groups of six
    papers per tier. Task B seeds a per-candidate shuffle so two candidates do
    not share the same first look. A later look keeps every paper from the
    previous look.
    """
    cleaned = _require_rows(rows)
    if n <= 0 or n % len(TIER_ORDER) != 0:
        raise SequentialEvalError("nested sample size must be a positive multiple of 4")
    per_tier = n // len(TIER_ORDER)
    grouped = _by_tier(cleaned)
    chosen: list[dict[str, Any]] = []
    for tier in TIER_ORDER:
        pool = sorted(grouped[tier], key=lambda item: str(item["id"]))
        if candidate_id is not None:
            rng = random.Random(f"sequential-eval:{candidate_id}:{tier}")
            rng.shuffle(pool)
        elif pool:
            shift = (int(rotation) * PAPERS_PER_TIER_BASE) % len(pool)
            pool = pool[shift:] + pool[:shift]
        if len(pool) < per_tier:
            raise SequentialEvalError("a tier does not have enough papers for this look")
        chosen.extend(pool[:per_tier])
    return chosen


def forecast_prefix_mean(record: Mapping[str, Any], k: int) -> float | None:
    """Mean of the first ``k`` forecast samples, or the stored prefix candidate.

    ``k`` is 1, 2, or 3. A missing prefix returns ``None``. This does not change
    the locked rank, which stays the stored ``rank_score``.
    """
    if k not in (1, 2, 3):
        raise SequentialEvalError("forecast readout k must be 1, 2, or 3")
    samples = record.get("forecast_samples") or []
    values: list[float] = []
    if isinstance(samples, Sequence) and not isinstance(samples, (str, bytes)):
        for item in samples:
            if finite_number(item):
                values.append(float(item))
    if len(values) >= k:
        return sum(values[:k]) / k
    candidates = record.get("candidates") if isinstance(record.get("candidates"), Mapping) else {}
    stored = candidates.get(f"forecast-k{k}") if isinstance(candidates, Mapping) else None
    if finite_number(stored):
        return float(stored)
    if k == 1 and finite_number(record.get("rank_score")):
        return float(record["rank_score"])
    return None


def readout_k(name: str) -> int:
    if name not in READOUTS:
        raise SequentialEvalError("readout must be forecast-k1, forecast-k2, or forecast-k3")
    return int(name[-1])


# --- critical values (stdlib only) -----------------------------------------


def _norm_ppf(probability: float) -> float:
    """Acklam inverse normal CDF. Accurate enough to seed chi-square and t inverses."""
    if not 0.0 < probability < 1.0:
        raise SequentialEvalError("normal quantile needs a probability in (0, 1)")
    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )
    plow = 0.02425
    phigh = 1.0 - plow
    if probability < plow:
        q = math.sqrt(-2.0 * math.log(probability))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if probability > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - probability))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    q = probability - 0.5
    r = q * q
    return (
        (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q
    ) / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)


def _log_gamma(value: float) -> float:
    return math.lgamma(value)


def _gamma_series(a: float, x: float) -> float:
    """Regularized lower gamma P(a, x) by series."""
    if x <= 0.0:
        return 0.0
    term = 1.0 / a
    total = term
    for index in range(1, 200):
        term *= x / (a + index)
        total += term
        if abs(term) < abs(total) * 1e-14:
            break
    return total * math.exp(-x + a * math.log(x) - _log_gamma(a))


def _gamma_continued_fraction(a: float, x: float) -> float:
    """Regularized upper gamma Q(a, x) by continued fraction."""
    tiny = 1e-30
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b if b != 0.0 else 1.0 / tiny
    h = d
    for index in range(1, 200):
        an = -index * (index - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return math.exp(-x + a * math.log(x) - _log_gamma(a)) * h


def regularized_gamma_p(a: float, x: float) -> float:
    if a <= 0.0 or x < 0.0:
        raise SequentialEvalError("regularized gamma needs a > 0 and x >= 0")
    if x == 0.0:
        return 0.0
    if x < a + 1.0:
        return min(1.0, max(0.0, _gamma_series(a, x)))
    return min(1.0, max(0.0, 1.0 - _gamma_continued_fraction(a, x)))


def chi2_cdf(x: float, df: int) -> float:
    if df < 1:
        raise SequentialEvalError("chi-square df must be at least 1")
    if x <= 0.0:
        return 0.0
    return regularized_gamma_p(df / 2.0, x / 2.0)


def chi2_ppf(probability: float, df: int) -> float:
    """Upper chi-square quantile. ``chi2_ppf(0.99, n)`` is the 99% critical value."""
    if not 0.0 < probability < 1.0:
        raise SequentialEvalError("chi-square quantile needs a probability in (0, 1)")
    if df < 1:
        raise SequentialEvalError("chi-square df must be at least 1")
    z = _norm_ppf(probability)
    # Wilson-Hilferty seed, then bisection on the CDF.
    seed = df * (1.0 - 2.0 / (9.0 * df) + z * math.sqrt(2.0 / (9.0 * df))) ** 3
    low = 0.0
    high = max(seed * 2.0, df + 10.0 * math.sqrt(2.0 * df) + 10.0)
    while chi2_cdf(high, df) < probability:
        high *= 2.0
        if high > 1e12:
            raise SequentialEvalError("chi-square quantile search failed")
    for _ in range(80):
        mid = 0.5 * (low + high)
        if chi2_cdf(mid, df) < probability:
            low = mid
        else:
            high = mid
    return 0.5 * (low + high)


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    tiny = 1e-30
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for index in range(1, 200):
        m = float(index)
        m2 = 2.0 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return h


def regularized_beta(a: float, b: float, x: float) -> float:
    if a <= 0.0 or b <= 0.0:
        raise SequentialEvalError("regularized beta needs a > 0 and b > 0")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_front = (
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log(1.0 - x)
    )
    front = math.exp(log_front)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _beta_continued_fraction(a, b, x) / a
    return 1.0 - front * _beta_continued_fraction(b, a, 1.0 - x) / b


def student_t_cdf(value: float, df: int) -> float:
    if df < 1:
        raise SequentialEvalError("t df must be at least 1")
    x = df / (df + value * value)
    ib = regularized_beta(df / 2.0, 0.5, x)
    if value >= 0.0:
        return 1.0 - 0.5 * ib
    return 0.5 * ib


def student_t_ppf(probability: float, df: int) -> float:
    """Student-t quantile. ``student_t_ppf(0.995, n-1)`` is the Task A mean-shift cut."""
    if not 0.0 < probability < 1.0:
        raise SequentialEvalError("t quantile needs a probability in (0, 1)")
    if df < 1:
        raise SequentialEvalError("t df must be at least 1")
    if probability == 0.5:
        return 0.0
    sign = 1.0 if probability > 0.5 else -1.0
    target = probability if probability > 0.5 else 1.0 - probability
    low = 0.0
    high = 1.0
    while student_t_cdf(high, df) < target:
        high *= 2.0
        if high > 1e6:
            raise SequentialEvalError("t quantile search failed")
    for _ in range(80):
        mid = 0.5 * (low + high)
        if student_t_cdf(mid, df) < target:
            low = mid
        else:
            high = mid
    return sign * 0.5 * (low + high)


def t_crit_mean_shift(n: int) -> float:
    """Two-sided 1% Student-t critical value, ``t_{0.995, n-1}``."""
    if n < 2:
        raise SequentialEvalError("mean-shift test needs n >= 2")
    return student_t_ppf(0.995, n - 1)


def variance_ratio_crit(n: int) -> float:
    """``chi2_{0.99, n} / n``, the Task A variance-inflation cut."""
    if n < 1:
        raise SequentialEvalError("variance test needs n >= 1")
    return chi2_ppf(0.99, n) / n


# --- metrics and jackknife --------------------------------------------------


def _score_lists(
    rows: Sequence[Mapping[str, Any]],
    field: str,
) -> tuple[list[float], list[float], list[int]]:
    scores: list[float] = []
    means: list[float] = []
    labels: list[int] = []
    for row in rows:
        if row.get("failed") is True:
            raise SequentialEvalError("a failed row cannot enter a metric")
        scores.append(_as_float(row.get(field), what=field))
        means.append(_as_float(row.get("human_mean"), what="human_mean"))
        accept = row.get("accept")
        if accept not in (True, False, 0, 1):
            raise SequentialEvalError("each metric row needs a boolean accept label")
        labels.append(1 if accept in (True, 1) else 0)
    return scores, means, labels


def metric_value(rows: Sequence[Mapping[str, Any]], metric: str, *, field: str) -> float | None:
    scores, means, labels = _score_lists(rows, field)
    if metric == "spearman":
        return spearman(scores, means)
    if metric == "kendall":
        return kendall_tau(scores, means)
    if metric == "auc":
        return roc_auc(scores, labels)
    if metric == "mae":
        errors = [abs(score - mean) for score, mean in zip(scores, means, strict=True)]
        return (sum(errors) / len(errors)) if errors else None
    if metric == "pearson":
        from .public_calibration import _pearson

        return _pearson(scores, means)
    raise SequentialEvalError(f"unknown metric {metric}")


def directional_gain(
    rows: Sequence[Mapping[str, Any]],
    metric: str,
    *,
    candidate_field: str = "s_new",
    baseline_field: str = "s_ref",
) -> float | None:
    """Paired gain. Higher is better. MAE gain is baseline MAE minus candidate MAE."""
    candidate = metric_value(rows, metric, field=candidate_field)
    baseline = metric_value(rows, metric, field=baseline_field)
    if candidate is None or baseline is None:
        return None
    if metric == "mae":
        return float(baseline) - float(candidate)
    return float(candidate) - float(baseline)


def jackknife_se(
    rows: Sequence[Mapping[str, Any]],
    statistic: Callable[[Sequence[Mapping[str, Any]]], float | None],
) -> float:
    """Stratified leave-one-out jackknife standard error.

    ``SE^2 = sum_h ((n_h - 1) / n_h) * sum_{i in h} (delta_{-i} - mean_h)^2``
    where ``delta_{-i}`` is the statistic with row ``i`` left out and
    ``mean_h`` is the mean of those leave-one-out values inside tier ``h``.
    """
    cleaned = _require_rows(rows)
    count = len(cleaned)
    if count < 3:
        raise SequentialEvalError("jackknife SE needs at least 3 rows")
    leave_one: list[float] = []
    for index in range(count):
        kept = cleaned[:index] + cleaned[index + 1 :]
        value = statistic(kept)
        if value is None or not finite_number(value):
            raise SequentialEvalError("a leave-one-out statistic is undefined")
        leave_one.append(float(value))
    grouped: dict[str, list[int]] = {name: [] for name in TIER_ORDER}
    for index, row in enumerate(cleaned):
        grouped[str(row["tier"])].append(index)
    variance = 0.0
    for indexes in grouped.values():
        n_h = len(indexes)
        if n_h <= 1:
            continue
        mean_h = sum(leave_one[index] for index in indexes) / n_h
        variance += ((n_h - 1) / n_h) * sum((leave_one[index] - mean_h) ** 2 for index in indexes)
    if variance < 0.0 or not math.isfinite(variance):
        raise SequentialEvalError("jackknife variance is not finite")
    return math.sqrt(variance)


def jackknife_gain_se(
    rows: Sequence[Mapping[str, Any]],
    metric: str,
    *,
    candidate_field: str = "s_new",
    baseline_field: str = "s_ref",
) -> float:
    def statistic(sample: Sequence[Mapping[str, Any]]) -> float | None:
        return directional_gain(
            sample,
            metric,
            candidate_field=candidate_field,
            baseline_field=baseline_field,
        )

    return jackknife_se(rows, statistic)


def _z_score(gain: float, se: float) -> float:
    if se < 0.0 or not math.isfinite(se) or not math.isfinite(gain):
        raise SequentialEvalError("z-score inputs are not finite")
    if se == 0.0:
        if gain > 0.0:
            return math.inf
        if gain < 0.0:
            return -math.inf
        return 0.0
    return gain / se


# --- Task A -----------------------------------------------------------------


def _row_failed(row: Mapping[str, Any]) -> bool:
    if row.get("failed") is True:
        return True
    if row.get("parse_failure") is True or row.get("pipeline_failure") is True:
        return True
    state = row.get("state")
    return state in {"error", "failed", "parse_failure", "pipeline_failure"}


def paired_differences(rows: Sequence[Mapping[str, Any]]) -> list[float]:
    diffs: list[float] = []
    for row in rows:
        if _row_failed(row):
            raise SequentialEvalError("a failed row cannot enter a paired difference")
        new = _as_float(row.get("s_new"), what="s_new")
        ref = _as_float(row.get("s_ref"), what="s_ref")
        diffs.append(new - ref)
    return diffs


def drift_watch(
    rows: Sequence[Mapping[str, Any]],
    *,
    msd_ref: float,
    n: int | None = None,
    rotation: int = 0,
    failure_count: int = 0,
) -> dict[str, Any]:
    """Task A routine tracking. Alarm on failure, mean shift, or variance inflation."""
    cleaned = _require_rows(rows)
    look = int(n) if n is not None else DRIFT_LOOKS[0]
    if look not in DRIFT_LOOKS:
        raise SequentialEvalError("drift watch look must be 24, 48, or 96")
    sample = nested_stratified_sample(cleaned, look, rotation=rotation)
    failed = int(failure_count) + sum(1 for row in sample if _row_failed(row))
    reference = _as_float(msd_ref, what="msd_ref")
    if reference <= 0.0:
        raise SequentialEvalError("msd_ref must be positive")
    t_cut = t_crit_mean_shift(look)
    var_cut = variance_ratio_crit(look)
    reasons: list[str] = []
    mean_shift = None
    t_stat = None
    msd = None
    var_ratio = None
    if failed:
        reasons.append("pipeline_or_parse_failure")
    else:
        diffs = paired_differences(sample)
        mean_shift = sum(diffs) / look
        msd = sum(delta * delta for delta in diffs) / look
        if look > 1:
            centered = sum((delta - mean_shift) ** 2 for delta in diffs) / (look - 1)
            sd = math.sqrt(centered) if centered > 0.0 else 0.0
        else:
            sd = 0.0
        if sd == 0.0:
            t_stat = 0.0 if mean_shift == 0.0 else math.copysign(math.inf, mean_shift)
        else:
            t_stat = mean_shift / (sd / math.sqrt(look))
        var_ratio = msd / reference
        if abs(t_stat) > t_cut:
            reasons.append("mean_shift")
        if var_ratio > var_cut:
            reasons.append("variance_inflation")
    alarm = bool(reasons)
    if not alarm:
        status = "OK"
    elif look <= 24:
        status = "ALARM_ESCALATE_48"
    elif look <= 48:
        status = "ALARM_ESCALATE_96"
    else:
        status = "REBUILD_BASELINE"
    return {
        "task": "drift",
        "n": look,
        "rotation": int(rotation),
        "status": status,
        "alarm": alarm,
        "reasons": reasons,
        "failure_count": failed,
        "mean_shift": mean_shift,
        "t_stat": t_stat,
        "t_crit": t_cut,
        "msd": msd,
        "msd_ref": reference,
        "variance_ratio": var_ratio,
        "variance_ratio_crit": var_cut,
        "papers_per_tier": look // len(TIER_ORDER),
    }


# --- Task B -----------------------------------------------------------------


def look_schedule(looks: Sequence[int] | None = None, *, five_look: bool = False) -> tuple[int, ...]:
    if looks is None:
        return LOOKS_5 if five_look else LOOKS_4
    chosen = tuple(int(item) for item in looks)
    if chosen == LOOKS_4 or chosen == LOOKS_5:
        return chosen
    raise SequentialEvalError("looks must be the 4-look or 5-look schedule")


def boundaries_for(looks: Sequence[int]) -> tuple[tuple[float, ...], tuple[float, ...]]:
    schedule = look_schedule(looks)
    if schedule == LOOKS_5:
        return WIN_Z_5, KILL_Z_5
    return WIN_Z_4, KILL_Z_4


def look_index(n: int, looks: Sequence[int]) -> int:
    schedule = look_schedule(looks)
    try:
        return schedule.index(int(n))
    except ValueError as exc:
        raise SequentialEvalError("n is not a look on this schedule") from exc


def sequential_verdict(
    *,
    n: int,
    gain: float,
    se: float,
    metric: str = "spearman",
    target_gain: Mapping[str, float] | None = None,
    guardrail_z: Mapping[str, float] | None = None,
    looks: Sequence[int] | None = None,
    five_look: bool = False,
) -> dict[str, Any]:
    """One look of Task B. Does not sample papers; the caller supplies gain and SE."""
    schedule = look_schedule(looks, five_look=five_look)
    index = look_index(n, schedule)
    win_z, kill_z = boundaries_for(schedule)
    targets = dict(TARGET_GAIN)
    if target_gain:
        for key, value in target_gain.items():
            targets[str(key)] = _as_float(value, what=f"target_gain.{key}")
    if metric not in targets:
        raise SequentialEvalError("primary metric has no target gain")
    target = float(targets[metric])
    z = _z_score(float(gain), float(se))
    win_cut = float(win_z[index])
    kill_cut = float(kill_z[index])
    harm_metrics: list[str] = []
    if guardrail_z:
        for name, value in guardrail_z.items():
            z_g = float(value)
            if not math.isfinite(z_g) and z_g != -math.inf:
                raise SequentialEvalError("a guardrail z-score is not finite")
            if z_g <= -win_cut:
                harm_metrics.append(str(name))
    futility_z = _z_score(float(gain) - target, float(se))
    last = index == len(schedule) - 1
    if harm_metrics:
        verdict = "HARM"
    elif math.isfinite(win_cut) and z >= win_cut:
        verdict = "WIN"
    elif z <= -kill_cut or futility_z <= -kill_cut:
        verdict = "KILL"
    elif last:
        verdict = "INCONCLUSIVE"
    else:
        verdict = "CONTINUE"
    return {
        "task": "screen",
        "n": int(n),
        "look_index": index,
        "looks": list(schedule),
        "metric": metric,
        "gain": float(gain),
        "se": float(se),
        "z": z,
        "target_gain": target,
        "win_z": win_cut,
        "kill_z": kill_cut,
        "futility_z": futility_z,
        "guardrail_z": dict(guardrail_z or {}),
        "harm_metrics": harm_metrics,
        "verdict": verdict,
        "last_look": last,
    }


def screen_candidate(
    rows: Sequence[Mapping[str, Any]],
    *,
    candidate_id: str,
    n: int,
    metric: str = "spearman",
    target_gain: Mapping[str, float] | None = None,
    guardrails: Sequence[str] | None = None,
    looks: Sequence[int] | None = None,
    five_look: bool = False,
    candidate_field: str = "s_new",
    baseline_field: str = "s_ref",
) -> dict[str, Any]:
    """Task B look: nested sample, jackknife SE, directional gain, sequential verdict."""
    if not str(candidate_id):
        raise SequentialEvalError("screening needs a candidate_id")
    schedule = look_schedule(looks, five_look=five_look)
    look_index(n, schedule)
    sample = nested_stratified_sample(rows, n, candidate_id=str(candidate_id))
    failed = sum(1 for row in sample if _row_failed(row))
    if failed:
        return {
            "task": "screen",
            "n": int(n),
            "candidate_id": str(candidate_id),
            "verdict": "KILL",
            "reasons": ["pipeline_or_parse_failure"],
            "failure_count": failed,
            "metric": metric,
        }
    gain = directional_gain(
        sample,
        metric,
        candidate_field=candidate_field,
        baseline_field=baseline_field,
    )
    if gain is None:
        raise SequentialEvalError("primary gain is undefined at this look")
    se = jackknife_gain_se(
        sample,
        metric,
        candidate_field=candidate_field,
        baseline_field=baseline_field,
    )
    guard_names = tuple(guardrails) if guardrails is not None else tuple(
        name for name in GUARDRAIL_METRICS if name != metric
    )
    guardrail_z: dict[str, float] = {}
    guardrail_gain: dict[str, float] = {}
    for name in guard_names:
        g_gain = directional_gain(
            sample,
            name,
            candidate_field=candidate_field,
            baseline_field=baseline_field,
        )
        if g_gain is None:
            raise SequentialEvalError("a guardrail gain is undefined at this look")
        g_se = jackknife_gain_se(
            sample,
            name,
            candidate_field=candidate_field,
            baseline_field=baseline_field,
        )
        guardrail_gain[name] = float(g_gain)
        guardrail_z[name] = _z_score(float(g_gain), float(g_se))
    report = sequential_verdict(
        n=n,
        gain=float(gain),
        se=float(se),
        metric=metric,
        target_gain=target_gain,
        guardrail_z=guardrail_z,
        looks=schedule,
    )
    report["candidate_id"] = str(candidate_id)
    report["guardrail_gain"] = guardrail_gain
    report["failure_count"] = 0
    report["papers_per_tier"] = n // len(TIER_ORDER)
    report["sample_ids"] = [str(row["id"]) for row in sample]
    return report


def screen_until_stop(
    rows: Sequence[Mapping[str, Any]],
    *,
    candidate_id: str,
    metric: str = "spearman",
    target_gain: Mapping[str, float] | None = None,
    guardrails: Sequence[str] | None = None,
    five_look: bool = False,
) -> dict[str, Any]:
    """Run looks in order and stop at WIN, KILL, HARM, or the last look."""
    schedule = LOOKS_5 if five_look else LOOKS_4
    history: list[dict[str, Any]] = []
    last: dict[str, Any] | None = None
    for look in schedule:
        last = screen_candidate(
            rows,
            candidate_id=candidate_id,
            n=look,
            metric=metric,
            target_gain=target_gain,
            guardrails=guardrails,
            looks=schedule,
        )
        history.append({key: last[key] for key in ("n", "verdict", "gain", "se", "z") if key in last})
        if last["verdict"] != "CONTINUE":
            break
    assert last is not None
    public = dict(last)
    public.pop("sample_ids", None)
    public["history"] = history
    public["stopped_at"] = last["n"]
    return public


def load_pair_file(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SequentialEvalError("pair file cannot be read") from exc
    if not isinstance(payload, dict):
        raise SequentialEvalError("pair file must be an object")
    papers = payload.get("papers")
    if not isinstance(papers, list) or not papers:
        raise SequentialEvalError("pair file needs a papers list")
    return payload


def sequential_cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="small-sample sequential evaluation")
    parser.add_argument("--protocol", choices=("sequential",), required=True)
    parser.add_argument("--task", choices=("drift", "screen"), required=True)
    parser.add_argument("--pairs", required=True, help="gitignored pair file with papers and scores")
    parser.add_argument("--output", required=True)
    parser.add_argument("--n", type=int, default=0, help="look size; drift default 24, screen default 24")
    parser.add_argument("--rotation", type=int, default=0)
    parser.add_argument("--msd-ref", type=float, default=None)
    parser.add_argument("--candidate-id", default="")
    parser.add_argument("--metric", choices=PRIMARY_METRICS, default="spearman")
    parser.add_argument("--five-look", action="store_true")
    parser.add_argument("--target-spearman", type=float, default=TARGET_GAIN["spearman"])
    parser.add_argument("--target-auc", type=float, default=TARGET_GAIN["auc"])
    parser.add_argument("--target-mae", type=float, default=TARGET_GAIN["mae"])
    parser.add_argument("--readout", choices=READOUTS, default="forecast-k1")
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        from .proposal.file_io import local_output, protected_output, write_text
        from .public_calibration import assert_local_only

        pairs_path = assert_local_only(Path(args.pairs))
        output = local_output(Path(args.output))
        payload = load_pair_file(pairs_path)
        papers = _apply_readout(payload["papers"], args.readout)
        look = args.n or 24
        if args.task == "drift":
            msd_ref = args.msd_ref if args.msd_ref is not None else payload.get("msd_ref")
            if msd_ref is None:
                raise SequentialEvalError("drift watch needs msd_ref")
            report = drift_watch(
                papers,
                msd_ref=float(msd_ref),
                n=look,
                rotation=args.rotation,
                failure_count=int(payload.get("failure_count") or 0),
            )
        else:
            if not args.candidate_id:
                raise SequentialEvalError("screening needs --candidate-id")
            report = screen_candidate(
                papers,
                candidate_id=args.candidate_id,
                n=look,
                metric=args.metric,
                target_gain={
                    "spearman": args.target_spearman,
                    "auc": args.target_auc,
                    "mae": args.target_mae,
                },
                five_look=args.five_look,
            )
            report.pop("sample_ids", None)
        report["readout"] = args.readout
        with protected_output(output):
            output.parent.mkdir(parents=True, exist_ok=True)
            write_text(output, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        if args.task == "drift":
            print(f"task=drift n={report['n']} status={report['status']}")
        else:
            print(
                f"task=screen n={report['n']} verdict={report['verdict']} "
                f"metric={report['metric']} readout={args.readout}"
            )
        return 0
    except (OSError, RuntimeError, SequentialEvalError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _apply_readout(papers: Sequence[Mapping[str, Any]], readout: str) -> list[dict[str, Any]]:
    k = readout_k(readout)
    applied: list[dict[str, Any]] = []
    for row in papers:
        item = dict(row)
        if item.get("s_new") is None:
            value = forecast_prefix_mean(item, k)
            if value is None and not _row_failed(item):
                raise SequentialEvalError("a paper is missing the requested forecast prefix")
            if value is not None:
                item["s_new"] = value
        applied.append(item)
    return applied


def protocol_requested(argv: Sequence[str]) -> bool:
    args = list(argv)
    if "--protocol" not in args:
        return False
    index = args.index("--protocol")
    return index + 1 < len(args) and args[index + 1] == "sequential"


if __name__ == "__main__":
    raise SystemExit(sequential_cli())
