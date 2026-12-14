"""Recompute the paired choice summary from the archived trial rows.

The archive stores graded rows, not the model responses, so this script cannot
regenerate the experiment. It only replays the comparison that the rows support.
"""

from __future__ import annotations

import json
import math
from fractions import Fraction
from pathlib import Path

from autopaperreview.eval_outcomes import summarize_labels


def _bit(trial: dict) -> int:
    return 1 if trial.get("correct") is True else 0


def _eval_error(trial: dict) -> bool:
    """True when the row is an infrastructure or eval failure, not a wrong answer.

    A missing trial, an explicit error, or a choice row with no revision and
    no correctness bit did not produce a score. ``correct: false`` with a
    revision stays in the conditional denominator.
    """
    if not trial:
        return True
    if trial.get("eval_error") is True or trial.get("counts_in_denominator") is False:
        return True
    if trial.get("error"):
        return True
    if trial.get("grade") == "unevaluated":
        return True
    if "correct" in trial and trial.get("correct") is None and not trial.get("revision"):
        return True
    return False


def _conditional_trial(trial: dict) -> bool:
    """A conditional-accuracy trial has a boolean judgment and a real revision.

    A missing result or a missing boolean bit is not a wrong answer and does
    not enter that denominator. An infrastructure error is handled separately.
    """
    if _eval_error(trial):
        return False
    if not isinstance(trial.get("correct"), bool):
        return False
    revision = trial.get("revision")
    return isinstance(revision, str) and bool(revision.strip())


def _task_success(trial: dict) -> bool:
    return _conditional_trial(trial) and trial.get("correct") is True


def _mcnemar_exact(improved: int, worse: int) -> float:
    """Two-sided exact McNemar probability, capped at 1.

    Equal discordant counts return 1, ``(3, 0)`` returns 0.25, and every
    non-negative integer pair stays inside ``[0, 1]``.
    """
    if type(improved) is not int or type(worse) is not int:
        raise TypeError("McNemar counts must be integers")
    if improved < 0 or worse < 0:
        raise ValueError("McNemar counts must be non-negative")
    discordant = improved + worse
    if discordant == 0 or improved == worse:
        return 1.0
    smaller = min(improved, worse)
    if discordant <= 4096:
        total = sum(math.comb(discordant, index) for index in range(smaller + 1))
        probability = Fraction(2 * total, 1 << discordant)
        if probability >= 1:
            return 1.0
        return float(probability)
    log_term = -discordant * math.log(2.0)
    for index in range(1, smaller + 1):
        log_term += math.log(discordant - smaller + index) - math.log(index)
    total = 0.0
    for count in range(smaller, -1, -1):
        total += math.exp(log_term)
        if 2.0 * total >= 1.0:
            return 1.0
        if count == 0:
            break
        log_term += math.log(count) - math.log(discordant - count + 1)
    probability = 2.0 * total
    if not math.isfinite(probability) or probability >= 1.0:
        return 1.0
    if probability < 0.0:
        return 0.0
    return probability


def _wald_interval(diffs: list[int]) -> tuple[float, float, float]:
    count = len(diffs)
    mean = sum(diffs) / count
    variance = sum((value - mean) ** 2 for value in diffs) / (count - 1)
    margin = 1.959963984540054 * math.sqrt(variance / count)
    return mean, mean - margin, mean + margin


def paired_choice(results: dict) -> dict:
    """Baseline versus the archived disjoint-evidence arm.

    An eval error is removed from the accuracy denominator and counted separately.
    A wrong answer stays in the denominator.
    """
    arms = results["choice"]
    baseline = {(row["case"], row["version"]): row for row in arms["baseline"]["trials"]}
    final = {
        (row["case"], row["version"]): row
        for row in arms["disjoint_evidence_and_dispatch"]["trials"]
    }
    keys = sorted(set(baseline) | set(final))
    ties = improved = worse = errors = unjudged = 0
    diffs = []
    labels: list[str] = []
    final_correct = 0
    successes = 0
    for key in keys:
        base = baseline.get(key) or {}
        done = final.get(key) or {}
        if _task_success(done):
            successes += 1
        if _eval_error(base) or _eval_error(done):
            errors += 1
            labels.append("eval_error")
            continue
        if not _conditional_trial(base) or not _conditional_trial(done):
            unjudged += 1
            labels.append("incomplete")
            continue
        change = _bit(done) - _bit(base)
        diffs.append(change)
        labels.append("scored")
        if done.get("correct") is True:
            final_correct += 1
        if change > 0:
            improved += 1
        elif change < 0:
            worse += 1
        else:
            ties += 1
    judged = len(diffs)
    if judged == 0:
        mean = low = high = None
    elif judged < 2:
        mean = sum(diffs) / judged
        low = high = mean
    else:
        mean, low, high = _wald_interval(diffs)
    population = judged + errors
    probability = _mcnemar_exact(improved, worse)
    if low is None or high is None or not math.isfinite(low) or not math.isfinite(high):
        significant = False
    else:
        significant = not (low <= 0 <= high) and probability < 0.05
    conditional = None if judged == 0 else final_correct / judged
    scheduled = len(keys)
    outcome = summarize_labels(labels, accuracy=conditional)
    return {
        "n": judged,
        "ties": ties,
        "improved": improved,
        "worse": worse,
        "error_count": errors,
        "unjudged": unjudged,
        "error_rate": (errors / population) if population else 0.0,
        "mcnemar_exact_two_sided": probability,
        "paired_difference_mean": mean,
        "paired_wald_95": [low, high],
        "significant": significant,
        "second_grader": False,
        "scheduled": scheduled,
        "scheduled_successes": successes,
        "scheduled_success_rate": (successes / scheduled) if scheduled else None,
        "conditional_accuracy": outcome["accuracy"],
        "planned": outcome["planned"],
        "outcomes": outcome["counts"],
        "outcomes_balanced": outcome["balanced"],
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
