"""Standardized experimental data report.

The renderer consumes aggregate JSON only: preregistration, metrics, paired
contrasts, cost, and integrity. The Markdown report has nine sections and
must not contain paper identifiers, titles, or per-paper scores. A leak scan
runs on the rendered text and fails the command when a pattern matches.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Mapping

from .hashing import hash_json
from .rank_metrics import finite_number

SECTION_TITLES = (
    "0. 裁决",
    "1. 身份与预注册",
    "2. 数据与输入完整性",
    "3. 主指标",
    "4. 次指标",
    "5. 参照线",
    "6. 审稿质量",
    "7. 调用与成本核算",
    "8. 退化红线检查",
    "9. 保密校验",
)

INPUT_NAMES = ("prereg.json", "metrics.json", "paired.json", "cost.json", "integrity.json")

ENGINEERING_GATES = ("PASS", "FAIL", "BLOCKED")
SCIENTIFIC_VERDICTS = ("WIN", "INCONCLUSIVE", "LOSS")

_OPENREVIEW = re.compile(r"openreview\.net/(forum|pdf)\?id=", re.IGNORECASE)
_SUBMISSION = re.compile(r"(?i)\bsub\d{3,6}\b")
_ID_FIELD = re.compile(
    r"(?i)\b(forum_id|paper_id|note_id|submission_id|openreview_id)\b"
)
_TITLE_FIELD = re.compile(r"(?i)(?:^|\n)\s*(?:paper[_ -]?title|title)\s*[:=]")
_PER_PAPER_SCORE = re.compile(
    r"(?i)(?:\bper[-_ ]paper[-_ ]score\s*[:=]\s*-?\d|"
    r"\brank_score\s*[:=]\s*-?\d|"
    r"\bs_new\s*[:=]\s*-?\d|"
    r"\bs_ref\s*[:=]\s*-?\d)"
)
_SCORE_TABLE = re.compile(
    r"(?i)\|\s*(?:paper|forum|id)\s*\|\s*(?:score|rank|s_new|s_ref)\s*\|"
)


class ExpReportError(ValueError):
    """The experimental report cannot be rendered or failed the leak scan."""


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ExpReportError(f"missing input {path.name}") from exc
    except (OSError, ValueError) as exc:
        raise ExpReportError(f"input {path.name} cannot be read") from exc
    if not isinstance(payload, dict):
        raise ExpReportError(f"input {path.name} must be an object")
    return payload


def load_inputs(directory: Path) -> dict[str, dict[str, Any]]:
    loaded: dict[str, dict[str, Any]] = {}
    for name in INPUT_NAMES:
        loaded[name] = _read_json(directory / name)
    return loaded


def _fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "NA"
    if isinstance(value, bool):
        return "true" if value else "false"
    if finite_number(value):
        number = float(value)
        if math.isinf(number):
            return "inf" if number > 0 else "-inf"
        return f"{number:.{digits}f}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_fmt(item, digits) for item in value) + "]"
    if isinstance(value, Mapping):
        parts = [f"{key}={_fmt(value[key], digits)}" for key in sorted(value)]
        return "{" + ", ".join(parts) + "}"
    text = str(value).strip()
    return text if text else "NA"


def _interval(block: Any) -> str:
    if not isinstance(block, Mapping):
        return _fmt(block)
    point = block.get("point", block.get("estimate"))
    low = block.get("low")
    high = block.get("high")
    if finite_number(point) and finite_number(low) and finite_number(high):
        return f"{_fmt(point)} [{_fmt(low)}, {_fmt(high)}]"
    if finite_number(point):
        return _fmt(point)
    return "NA"


def _get(mapping: Mapping[str, Any] | None, *keys: str, default: Any = None) -> Any:
    current: Any = mapping
    for key in keys:
        if not isinstance(current, Mapping) or key not in current:
            return default
        current = current[key]
    return current


def preregistration_hash(prereg: Mapping[str, Any]) -> str:
    body = {key: prereg[key] for key in prereg if key != "preregistration_sha256"}
    return hash_json(body)


def _scientific_verdict(metrics: Mapping[str, Any], paired: Mapping[str, Any]) -> tuple[str, str]:
    sequential = _get(metrics, "sequential") or _get(paired, "sequential") or {}
    raw = None
    stopping = "fixed-n complete"
    if isinstance(sequential, Mapping) and sequential.get("verdict"):
        raw = str(sequential.get("verdict"))
        look = sequential.get("n") or sequential.get("look")
        stopping = f"sequential {raw} at n={look}" if look is not None else f"sequential {raw}"
    elif paired.get("scientific_verdict"):
        raw = str(paired.get("scientific_verdict"))
        stopping = str(paired.get("stopping_reason") or stopping)
    mapping = {
        "WIN": "WIN",
        "INCONCLUSIVE": "INCONCLUSIVE",
        "CONTINUE": "INCONCLUSIVE",
        "KILL": "LOSS",
        "HARM": "LOSS",
        "LOSS": "LOSS",
    }
    verdict = mapping.get(str(raw).upper(), "INCONCLUSIVE") if raw else "INCONCLUSIVE"
    if verdict not in SCIENTIFIC_VERDICTS:
        verdict = "INCONCLUSIVE"
    return verdict, stopping


def _alpha_ledger(prereg: Mapping[str, Any], metrics: Mapping[str, Any]) -> str:
    looks = prereg.get("looks") or _get(metrics, "sequential", "looks") or [24, 48, 96, 192]
    win = prereg.get("win_z") or _get(metrics, "sequential", "win_z_schedule")
    kill = prereg.get("kill_z") or _get(metrics, "sequential", "kill_z_schedule")
    spent = _get(metrics, "sequential", "look_index")
    parts = [f"looks={_fmt(looks)}"]
    if win is not None:
        parts.append(f"WIN_Z={_fmt(win)}")
    if kill is not None:
        parts.append(f"KILL_Z={_fmt(kill)}")
    if spent is not None:
        parts.append(f"stopped_look_index={_fmt(spent)}")
    alpha = prereg.get("alpha", 0.05)
    parts.append(f"familywise_alpha={_fmt(alpha)}")
    return "; ".join(parts)


def red_line_table(
    prereg: Mapping[str, Any] | None,
    metrics: Mapping[str, Any],
    paired: Mapping[str, Any],
    integrity: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Automated pass/fail rows for the degradation red lines."""
    error_rate = integrity.get("error_rate")
    if error_rate is None:
        planned = integrity.get("planned") or 0
        errors = integrity.get("errors") or 0
        error_rate = (float(errors) / float(planned)) if planned else None
    empty_body = integrity.get("empty_body_count", integrity.get("empty_body"))
    leak_count = integrity.get("leak_count", integrity.get("leaks"))
    ranking_regression = _ci_regression(paired, "spearman", higher_is_better=True) or _ci_regression(
        paired, "auc", higher_is_better=True
    )
    mae_regression = _ci_regression(paired, "mae", higher_is_better=False)
    missing_prereg = not isinstance(prereg, Mapping) or not prereg
    rows = [
        {
            "name": "error_rate",
            "rule": "error rate > 1%",
            "value": error_rate,
            "fail": finite_number(error_rate) and float(error_rate) > 0.01,
        },
        {
            "name": "empty_body",
            "rule": "empty body > 0",
            "value": empty_body,
            "fail": finite_number(empty_body) and float(empty_body) > 0,
        },
        {
            "name": "leak",
            "rule": "leak > 0",
            "value": leak_count,
            "fail": finite_number(leak_count) and float(leak_count) > 0,
        },
        {
            "name": "ranking_ci_regression",
            "rule": "ranking CI entirely worse than baseline",
            "value": ranking_regression,
            "fail": bool(ranking_regression),
        },
        {
            "name": "mae_ci_regression",
            "rule": "MAE CI entirely worse than baseline",
            "value": mae_regression,
            "fail": bool(mae_regression),
        },
        {
            "name": "missing_preregistration",
            "rule": "missing preregistration",
            "value": missing_prereg,
            "fail": bool(missing_prereg),
        },
    ]
    for row in rows:
        row["status"] = "FAIL" if row["fail"] else "PASS"
    return rows


def _ci_regression(paired: Mapping[str, Any], metric: str, *, higher_is_better: bool) -> bool:
    block = None
    delta = paired.get("delta") if isinstance(paired.get("delta"), Mapping) else paired
    if isinstance(delta, Mapping):
        block = delta.get(metric)
    if not isinstance(block, Mapping):
        return False
    low = block.get("low")
    high = block.get("high")
    if not finite_number(low) or not finite_number(high):
        return False
    if higher_is_better:
        return float(high) < 0.0
    # paired MAE in this report is candidate minus baseline unless marked directional.
    direction = str(block.get("direction") or paired.get("mae_direction") or "candidate_minus_baseline")
    if metric == "mae" and direction == "baseline_minus_candidate":
        return float(high) < 0.0
    return float(low) > 0.0


def engineering_gate(
    prereg: Mapping[str, Any] | None,
    integrity: Mapping[str, Any],
    red_lines: list[dict[str, Any]],
) -> str:
    if not isinstance(prereg, Mapping) or not prereg:
        return "BLOCKED"
    if integrity.get("blocked") is True:
        return "BLOCKED"
    if any(row.get("fail") for row in red_lines):
        return "FAIL"
    return "PASS"


def scan_report_leaks(markdown: str) -> list[str]:
    """Return leak-pattern names found in a rendered report. Does not echo the match."""
    found: list[str] = []
    if _OPENREVIEW.search(markdown):
        found.append("openreview-url")
    if _SUBMISSION.search(markdown):
        found.append("submission-id")
    if _ID_FIELD.search(markdown):
        found.append("paper-id-field")
    if _TITLE_FIELD.search(markdown):
        found.append("title-field")
    if _PER_PAPER_SCORE.search(markdown):
        found.append("per-paper-score")
    if _SCORE_TABLE.search(markdown):
        found.append("per-paper-score-table")
    return found


def render_report(
    prereg: Mapping[str, Any],
    metrics: Mapping[str, Any],
    paired: Mapping[str, Any],
    cost: Mapping[str, Any],
    integrity: Mapping[str, Any],
) -> str:
    red_lines = red_line_table(prereg, metrics, paired, integrity)
    gate = engineering_gate(prereg, integrity, red_lines)
    scientific, stopping = _scientific_verdict(metrics, paired)
    experiment_id = str(prereg.get("experiment_id") or "EXP-000")
    prereg_hash = prereg.get("preregistration_sha256") or preregistration_hash(prereg)
    lines: list[str] = [
        f"# {experiment_id}",
        "",
        f"## {SECTION_TITLES[0]}",
        "",
        f"- Engineering Gate: **{gate}**",
        f"- Scientific SOTA Verdict: **{scientific}**",
        f"- Stopping reason: {stopping}",
        f"- α ledger: {_alpha_ledger(prereg, metrics)}",
        "",
        f"## {SECTION_TITLES[1]}",
        "",
        f"- git commit: {_fmt(prereg.get('git_commit'))}",
        f"- git ref: {_fmt(prereg.get('git_ref'))}",
        f"- coefficient set: {_fmt(prereg.get('coefficient_set'))}",
        f"- model: {_fmt(prereg.get('model'))}",
        f"- effort: {_fmt(prereg.get('effort'))}",
        f"- channel: {_fmt(prereg.get('channel'))}",
        f"- calls/paper: {_fmt(prereg.get('calls_per_paper'))}",
        f"- switches: {_fmt(prereg.get('switches'))}",
        f"- readout: {_fmt(prereg.get('readout', 'forecast-k1'))}",
        f"- preregistration hash: `{prereg_hash}`",
        f"- expected delta: {_fmt(prereg.get('expected_delta'))}",
        "",
        f"## {SECTION_TITLES[2]}",
        "",
        f"- dataset digest: {_fmt(integrity.get('dataset_digest'))}",
        f"- planned: {_fmt(integrity.get('planned'), 0)}",
        f"- scored: {_fmt(integrity.get('scored'), 0)}",
        f"- errors: {_fmt(integrity.get('errors'), 0)}",
        f"- abstain: {_fmt(integrity.get('abstain'), 0)}",
        f"- refusal: {_fmt(integrity.get('refusal'), 0)}",
        f"- visible_body match rate: {_fmt(integrity.get('visible_body_match_rate'))}",
        f"- request_sha256 match rate: {_fmt(integrity.get('request_sha256_match_rate'))}",
        f"- empty-body count: {_fmt(integrity.get('empty_body_count'), 0)}",
        f"- leak count: {_fmt(integrity.get('leak_count'), 0)}",
        "",
        f"## {SECTION_TITLES[3]}",
        "",
    ]
    primary = metrics.get("primary") if isinstance(metrics.get("primary"), Mapping) else {}
    delta = paired.get("delta") if isinstance(paired.get("delta"), Mapping) else {}
    sequential = metrics.get("sequential") if isinstance(metrics.get("sequential"), Mapping) else {}
    for name in ("spearman", "auc", "mae"):
        lines.append(f"- {name} point + 95% CI: {_interval(primary.get(name) if isinstance(primary, Mapping) else None)}")
        lines.append(f"- {name} paired delta + 95% CI: {_interval(delta.get(name) if isinstance(delta, Mapping) else None)}")
    lines.extend(
        [
            f"- jackknife SE: {_fmt(paired.get('jackknife_se', sequential.get('se')))}",
            f"- sequential verdict: {_fmt(sequential.get('verdict', paired.get('scientific_verdict')))}",
            f"- sequential boundary: WIN_Z={_fmt(sequential.get('win_z'))} KILL_Z={_fmt(sequential.get('kill_z'))} z={_fmt(sequential.get('z'))}",
            "",
            f"## {SECTION_TITLES[4]}",
            "",
        ]
    )
    secondary = metrics.get("secondary") if isinstance(metrics.get("secondary"), Mapping) else {}
    for name in (
        "pearson",
        "kendall",
        "auc",
        "adjacent_tier_auc",
        "mae",
        "bias",
        "score_sd",
        "human_sd",
        "sd_ratio",
        "mse_decomposition",
    ):
        value = secondary.get(name) if isinstance(secondary, Mapping) else None
        if name == "sd_ratio" and value is None and isinstance(secondary, Mapping):
            score_sd = secondary.get("score_sd")
            human_sd = secondary.get("human_sd")
            if finite_number(score_sd) and finite_number(human_sd) and float(human_sd) != 0.0:
                value = float(score_sd) / float(human_sd)
        label = "score SD / human SD ratio" if name == "sd_ratio" else name
        if name == "mse_decomposition":
            label = "MSE 3-way decomposition"
        lines.append(f"- {label}: {_interval(value) if isinstance(value, Mapping) and 'point' in value else _fmt(value)}")
    reference = metrics.get("reference") if isinstance(metrics.get("reference"), Mapping) else {}
    lines.extend(
        [
            "",
            f"## {SECTION_TITLES[5]}",
            "",
            f"- human one-vs-rest: {_fmt(reference.get('human_one_vs_rest') if isinstance(reference, Mapping) else None)}",
            f"- same-backbone: {_fmt(reference.get('same_backbone') if isinstance(reference, Mapping) else None)}",
            f"- test-retest reliability: {_fmt(reference.get('test_retest') if isinstance(reference, Mapping) else None)}",
            f"- msd_ref: {_fmt((reference.get('msd_ref') if isinstance(reference, Mapping) else None) or metrics.get('msd_ref'))}",
            "",
            f"## {SECTION_TITLES[6]}",
            "",
        ]
    )
    quality = metrics.get("review_quality") if isinstance(metrics.get("review_quality"), Mapping) else {}
    loc = quality.get("grounded_weaknesses_locatability") if isinstance(quality, Mapping) else None
    feedback = quality.get("feedback_quality") if isinstance(quality, Mapping) else None
    lines.append(f"- grounded-weaknesses locatability: {_fmt(loc) if loc is not None else 'NA'}")
    lines.append(f"- feedback_quality: {_fmt(feedback) if feedback is not None else 'NA'}")
    lines.extend(
        [
            "",
            f"## {SECTION_TITLES[7]}",
            "",
            f"- actual calls: {_fmt(cost.get('calls'), 0)}",
            f"- cache hits: {_fmt(cost.get('cache_hits'), 0)}",
            f"- input tokens: {_fmt(cost.get('input_tokens'), 0)}",
            f"- output tokens: {_fmt(cost.get('output_tokens'), 0)}",
            f"- subscription quota note: {_fmt(cost.get('subscription_quota_note'))}",
            f"- equivalent API cost estimate: {_fmt(cost.get('equivalent_api_cost_usd'))}",
            f"- p50 latency: {_fmt(cost.get('latency_p50_ms'))}",
            f"- p95 latency: {_fmt(cost.get('latency_p95_ms'))}",
            f"- retries: {_fmt(cost.get('retries'), 0)}",
            "",
            f"## {SECTION_TITLES[8]}",
            "",
            "| Red line | Rule | Value | Status |",
            "| --- | --- | --- | --- |",
        ]
    )
    for row in red_lines:
        lines.append(f"| {row['name']} | {row['rule']} | {_fmt(row['value'])} | {row['status']} |")
    markdown = "\n".join(lines) + "\n"
    leaks = scan_report_leaks(markdown)
    lines.extend(
        [
            "",
            f"## {SECTION_TITLES[9]}",
            "",
        ]
    )
    if leaks:
        lines.append("- confidentiality scan: **FAIL**")
        lines.append("- leak patterns: " + ", ".join(leaks))
        raise ExpReportError("confidentiality scan failed: " + ", ".join(leaks))
    lines.append("- confidentiality scan: **PASS**")
    lines.append("- paper identifiers, titles, and individual score rows: none detected")
    return "\n".join(lines) + "\n"


def report_filename(prereg: Mapping[str, Any]) -> str:
    experiment_id = str(prereg.get("experiment_id") or "EXP-000")
    if not re.fullmatch(r"EXP-\d{3,}", experiment_id):
        raise ExpReportError("experiment_id must look like EXP-NNN")
    return f"{experiment_id}.md"


def write_report(input_dir: Path, output: Path) -> str:
    loaded = load_inputs(input_dir)
    markdown = render_report(
        loaded["prereg.json"],
        loaded["metrics.json"],
        loaded["paired.json"],
        loaded["cost.json"],
        loaded["integrity.json"],
    )
    leaks = scan_report_leaks(markdown)
    if leaks:
        raise ExpReportError("confidentiality scan failed: " + ", ".join(leaks))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(markdown, encoding="utf-8")
    return markdown


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="render a standardized experimental data report")
    parser.add_argument("--input-dir", required=True, help="directory with the five aggregate JSON inputs")
    parser.add_argument("--output", default="", help="Markdown path; default is EXP-NNN.md in --input-dir")
    args = parser.parse_args(argv)
    try:
        from .proposal.file_io import local_output, protected_output
        from .public_calibration import assert_local_only

        input_dir = assert_local_only(Path(args.input_dir))
        loaded = load_inputs(input_dir)
        destination = Path(args.output) if args.output else input_dir / report_filename(loaded["prereg.json"])
        output = local_output(destination)
        with protected_output(output):
            markdown = write_report(input_dir, output)
        print(f"wrote {output.name} gate_scan=PASS chars={len(markdown)}")
        return 0
    except (OSError, RuntimeError, ExpReportError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
