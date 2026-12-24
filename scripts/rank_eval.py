"""Aggregate rank metrics for a local calibration cache.

The cache, the id file, and ``--output`` stay outside the git checkout.
Stdout is aggregate metrics only. Per-paper rows are written to ``--output``.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

from autopaperreview.fixed_eval import (
    FORECAST_K1,
    RANK_BOOTSTRAP,
    FixedEvalError,
    assert_holdout_file,
    assert_manifest,
    assert_model_recorded,
    dev_ids,
    load_baseline_cache,
    manifest_path,
)
from autopaperreview.fusion import DIAGNOSTIC, LOCKED_CANDIDATE, SHIPPABLE, selection_report
from autopaperreview.hashing import sha256_bytes
from autopaperreview.model_exec import forecast_task_text, judgment_system_prompt
from autopaperreview.proposal.data import require_distinct_output
from autopaperreview.proposal.file_io import local_output, protected_output, read_text, write_text
from autopaperreview.public_calibration import assert_local_only
from autopaperreview.rank_metrics import (
    TIER_ORDER,
    RankScoreError,
    candidate_table,
    format_interval,
    locked_rank_score,
    tier_decision_structure,
    tier_rank_report,
)

_PROVENANCE_FIELDS = (
    "model_id",
    "effort",
    "task_sha256",
    "system_sha256",
    "score_path",
    "code_tree",
    "content_sha256",
    "coefficient_set",
)


def _directory_status(human_path: Path) -> dict:
    status_path = human_path.parents[1] / "status.json"
    if not status_path.is_file():
        return {}
    try:
        status = json.loads(read_text(status_path))
    except (OSError, ValueError):
        return {}
    return status if isinstance(status, dict) else {}


def _records(
    cache: Path,
    ids: set[str] | None,
    baseline_scores: dict[str, dict] | None = None,
    *,
    strict: bool = False,
) -> list[dict]:
    rows = []
    seen: set[str] = set()
    indexed: list[tuple[str, dict, Path, str]] = []
    for score_path in sorted(cache.glob("papers/*/project/our_score.json")):
        score = json.loads(read_text(score_path))
        directory_id = score_path.parents[1].name
        indexed.append((directory_id, score, score_path.parents[1] / "heldout" / "human.json", "local"))
    if baseline_scores:
        local_ids = {item[0] for item in indexed}
        for forum_id, score in baseline_scores.items():
            if forum_id in local_ids:
                if strict:
                    raise FixedEvalError("duplicate score record")
                continue
            indexed.append(
                (forum_id, score, cache / "papers" / forum_id / "heldout" / "human.json", "baseline")
            )
    for directory_id, score, human_path, origin in indexed:
        claimed = score.get("forum_id")
        if claimed not in (None, "") and str(claimed) != directory_id:
            if strict:
                raise FixedEvalError("score forum id does not match the cache directory")
            continue
        forum_id = directory_id
        if ids is not None and forum_id not in ids:
            continue
        if _score_blocks_accuracy(human_path, score):
            if strict:
                raise FixedEvalError("error-state score is not a locked rank")
            continue
        status = _directory_status(human_path)
        if status.get("state") in {"abstained", "skipped"} or status.get("abstained") is True:
            continue
        if forum_id in seen:
            if strict:
                raise FixedEvalError("duplicate score record")
            continue
        if not human_path.is_file():
            continue
        human = json.loads(read_text(human_path))
        decision = human.get("decision")
        if decision not in {"accept", "reject"}:
            continue
        ratings = [float(item) for item in human.get("ratings") or []]
        if len(ratings) < 2:
            continue
        if strict:
            locked_rank_score(score.get("rank_score"))
        seen.add(forum_id)
        label = score.get("coefficient_set")
        provenance = score.get("provenance")
        rows.append(
            {
                "forum_id": forum_id,
                "decision": decision,
                "accept": decision == "accept",
                "human_mean": sum(ratings) / len(ratings),
                "rank_score": score.get("rank_score"),
                "our_bin": score.get("our_bin"),
                "candidates": score.get("candidates") or {},
                "usage_totals": score.get("usage_totals") or {},
                "holistic": score.get("holistic"),
                "samples": score.get("samples") or [],
                "mean_samples": score.get("mean_samples") or [],
                "place_samples": score.get("place_samples") or [],
                "count_samples": score.get("count_samples") or [],
                "isolate_samples": score.get("isolate_samples") or [],
                "audited_samples": score.get("audited_samples") or [],
                "checks_samples": score.get("checks_samples") or [],
                "expert_samples": score.get("expert_samples") or [],
                "form_samples": score.get("form_samples") or [],
                "forecast_samples": score.get("forecast_samples") or [],
                "vote_samples": score.get("vote_samples") or [],
                "rebuttal_samples": score.get("rebuttal_samples") or [],
                "initial_samples": score.get("initial_samples") or [],
                "matched_samples": score.get("matched_samples") or [],
                "panel_samples": score.get("panel_samples") or [],
                "chair_samples": score.get("chair_samples") or [],
                "high_samples": score.get("high_samples") or [],
                "low_samples": score.get("low_samples") or [],
                "audit": score.get("audit") or [],
                "expert": score.get("expert") or [],
                "panel": score.get("panel") or [],
                "matched": score.get("matched") or [],
                "rebuttal": score.get("rebuttal") or [],
                "forecast": score.get("forecast") or [],
                "main_text": score.get("main_text") or {},
                "holistic_mode": score.get("holistic_mode"),
                "score_origin": origin,
                **({"coefficient_set": label} if isinstance(label, str) and label else {}),
                **({"provenance": provenance} if isinstance(provenance, dict) else {}),
                **({"grounded_weaknesses": score["grounded_weaknesses"]} if "grounded_weaknesses" in score else {}),
                "placements": score.get("placements") or [],
                "poles": score.get("poles") or [],
                "caps": score.get("caps") or [],
                "drop_counts": score.get("drop_counts") or {},
            }
        )
    return rows


def _read_json_dict(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(read_text(path))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _score_blocks_accuracy(human_path: Path, score: dict) -> bool:
    from autopaperreview.eval_outcomes import record_blocks_accuracy

    return record_blocks_accuracy(_directory_status(human_path), score)


def _label_rank_input(cache: Path, forum_id: str, score: dict) -> str:
    from autopaperreview.eval_outcomes import record_blocks_accuracy

    paper = cache / "papers" / forum_id
    status = _read_json_dict(paper / "status.json")
    if record_blocks_accuracy(status, score or None):
        return "eval_error"
    if status.get("state") == "skipped":
        return "skipped"
    if status.get("state") == "abstained" or status.get("abstained") is True:
        return "abstained"
    human = _read_json_dict(paper / "heldout" / "human.json")
    ratings = human.get("ratings") or []
    if human.get("decision") in {"accept", "reject"} and len(ratings) >= 2:
        return "scored"
    return "incomplete"


def _rank_outcomes(
    cache: Path,
    ids: set[str] | None,
    baseline_scores: dict[str, dict] | None,
) -> dict:
    """Count every cache or baseline input once, including rows a locked run refuses."""
    from autopaperreview.eval_outcomes import summarize_labels

    labels: list[str] = []
    seen: set[str] = set()
    for score_path in sorted(cache.glob("papers/*/project/our_score.json")):
        forum_id = score_path.parents[1].name
        if ids is not None and forum_id not in ids:
            continue
        seen.add(forum_id)
        labels.append(_label_rank_input(cache, forum_id, _read_json_dict(score_path)))
    for forum_id, score in (baseline_scores or {}).items():
        if forum_id in seen or (ids is not None and forum_id not in ids):
            continue
        payload = score if isinstance(score, dict) else {}
        labels.append(_label_rank_input(cache, forum_id, payload))
    return summarize_labels(labels, accuracy=None)


def _write_rejected_rank_summary(output: Path, outcome: dict) -> None:
    """Structured summary for a run whose accuracy denominator is empty."""
    output.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "preregistered": LOCKED_CANDIDATE,
        "confirmation": "rejected",
        "n": 0,
        "accuracy": None,
        "metrics": None,
        "rows": [],
        "planned": outcome["planned"],
        "outcomes": outcome["counts"],
        "outcomes_balanced": outcome["balanced"],
        "error_count": outcome["error_count"],
        "error_rate": outcome["error_rate"],
    }
    write_text(output, json.dumps(body, ensure_ascii=False, indent=2) + "\n")


def _dev_stamp(cache: Path) -> dict | None:
    try:
        stamp = json.loads(read_text(cache / "fixed-eval-run.json"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise FixedEvalError("fixed-run stamp cannot be read") from exc
    if not isinstance(stamp, dict):
        raise FixedEvalError("invalid fixed-run stamp")
    if stamp.get("run_state", "complete") != "complete":
        raise FixedEvalError("fixed-run stamp records an incomplete run")
    if "run_state" in stamp or "run_id" in stamp:
        if stamp.get("run_state") != "complete" or not re.fullmatch(r"[0-9a-f]{32}", str(stamp.get("run_id"))):
            raise FixedEvalError("invalid fixed-run identity")
    return stamp


def _check_fixed_prompt(records: list[dict], meta: dict, stamp: dict | None) -> None:
    flags = [row.get("grounded_weaknesses", False) for row in records]
    if any(type(flag) is not bool for flag in flags):
        raise FixedEvalError("invalid fixed-set forecast prompt flag")
    if len(set(flags)) > 1:
        raise FixedEvalError("fixed set mixes different forecast prompts")
    if meta["fixed_set"] not in {"iclr-dev", "iclr-holdout"} or stamp is None:
        return
    if any(stamp.get(k) != meta[k] for k in ("fixed_set", "content_sha256", "model_id", "effort", "status")):
        raise FixedEvalError("fixed-run stamp does not match this confirmation")
    for field in ("cheap", "coefficient_set", "holistic_mode", "holistic_samples", "related_work"):
        value = stamp.get(field)
        if type(value) is not type(FORECAST_K1[field]) or value != FORECAST_K1[field]:
            raise FixedEvalError("invalid forecast settings in fixed-run stamp")
    grounded = stamp.get("grounded_weaknesses", False)
    if type(grounded) is not bool or grounded != any(flags):
        raise FixedEvalError("fixed-run stamp does not match the scored forecast prompt")


def _load_workers(cache: Path, stamp: dict) -> list[dict]:
    path = cache / "fixed-eval-completion.json"
    if path.is_file():
        try:
            payload = json.loads(read_text(path))
        except (OSError, ValueError) as exc:
            raise FixedEvalError("formal confirmation completion manifest cannot be read") from exc
        workers = payload.get("workers") if isinstance(payload, dict) else None
        if not isinstance(workers, list) or not workers:
            raise FixedEvalError("formal confirmation completion manifest is empty")
        return workers
    completed = stamp.get("completed_ids")
    if not isinstance(completed, list) or not completed:
        raise FixedEvalError("formal confirmation has no completion manifest")
    return [
        {
            "run_id": stamp.get("run_id"),
            "forum_ids": list(completed),
            **{field: stamp.get(field) for field in _PROVENANCE_FIELDS},
        }
    ]


def _require_formal_provenance(cache: Path, records: list[dict], stamp: dict | None, meta: dict) -> dict:
    """Every formal row must come from one agreed run. Unknown sources stay unverified."""
    if not isinstance(stamp, dict):
        raise FixedEvalError("formal confirmation has no run stamp")
    if stamp.get("run_state") != "complete" or not re.fullmatch(r"[0-9a-f]{32}", str(stamp.get("run_id") or "")):
        raise FixedEvalError("formal confirmation needs a complete run id")
    for field in _PROVENANCE_FIELDS:
        if not isinstance(stamp.get(field), str) or not stamp.get(field):
            raise FixedEvalError("formal confirmation stamp is missing a provenance field")
    if stamp.get("score_path") != "rank_score":
        raise FixedEvalError("formal confirmation score path is not the locked rank")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", str(stamp.get("code_tree"))):
        raise FixedEvalError("formal confirmation code tree is not a git tree id")
    for field in ("task_sha256", "system_sha256", "content_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", str(stamp.get(field))):
            raise FixedEvalError("formal confirmation digest is not a sha256")
    grounded = any(bool(row.get("grounded_weaknesses", False)) for row in records)
    task = forecast_task_text(grounded_weaknesses=grounded)
    if stamp["task_sha256"] != sha256_bytes(task.encode("utf-8")):
        raise FixedEvalError("formal confirmation task text does not match this code")
    system = judgment_system_prompt("forecast")
    if stamp["system_sha256"] != sha256_bytes(system.encode("utf-8")):
        raise FixedEvalError("formal confirmation system prompt does not match this code")
    if any(stamp.get(field) != meta.get(field) for field in ("model_id", "effort", "content_sha256")):
        raise FixedEvalError("formal confirmation stamp does not match this confirmation")
    workers = _load_workers(cache, stamp)
    covered: list[str] = []
    run_ids: set[str] = set()
    for worker in workers:
        if not isinstance(worker, dict):
            raise FixedEvalError("formal confirmation worker record is invalid")
        run_id = str(worker.get("run_id") or "")
        if not re.fullmatch(r"[0-9a-f]{32}", run_id):
            raise FixedEvalError("formal confirmation worker run id is invalid")
        run_ids.add(run_id)
        for field in _PROVENANCE_FIELDS:
            if worker.get(field) != stamp.get(field):
                raise FixedEvalError("formal confirmation workers do not agree")
        forum_ids = worker.get("forum_ids")
        if not isinstance(forum_ids, list) or not forum_ids:
            raise FixedEvalError("formal confirmation worker lists no papers")
        covered.extend(str(item) for item in forum_ids)
    if len(workers) == 1 and stamp.get("run_id") not in run_ids:
        raise FixedEvalError("formal confirmation run id does not match the completion manifest")
    if len(workers) > 1 and stamp.get("run_id") not in run_ids:
        raise FixedEvalError("formal confirmation run id is not in the completion manifest")
    wanted = {str(row["forum_id"]) for row in records}
    if len(covered) != len(set(covered)) or set(covered) != wanted:
        raise FixedEvalError("formal confirmation completion does not cover the scored set")
    for row in records:
        provenance = row.get("provenance")
        if not isinstance(provenance, dict):
            continue
        for field in _PROVENANCE_FIELDS:
            if provenance.get(field) != stamp.get(field):
                raise FixedEvalError("a score provenance field does not match the run stamp")
        if str(provenance.get("run_id") or "") not in run_ids:
            raise FixedEvalError("a score provenance run id is not in the completion manifest")
    if any(row.get("score_origin") == "baseline" for row in records):
        raise FixedEvalError("formal confirmation mixes a baseline score")
    labels = {row.get("coefficient_set") for row in records if row.get("coefficient_set")}
    unlabeled = any(not row.get("coefficient_set") for row in records)
    if len(labels) > 1 or (labels and unlabeled):
        raise FixedEvalError("formal confirmation mixes coefficient sets")
    if labels and stamp.get("coefficient_set") not in labels:
        raise FixedEvalError("formal confirmation coefficient set does not match the scores")
    return {
        "coefficient_set": next(iter(labels)) if labels else stamp.get("coefficient_set"),
        "coefficient_set_source": "rows" if labels else "stamp",
        "provenance_coverage": 1.0,
    }


def _load_ids(path: Path | None, split: str | None) -> set[str] | None:
    if path is None:
        return None
    payload = json.loads(read_text(path))
    if isinstance(payload, dict):
        if not split or split not in payload:
            raise SystemExit("an id file that is an object needs --split")
        return {str(item) for item in payload[split]}
    if isinstance(payload, list):
        return {str(item) for item in payload}
    raise SystemExit("id file must be a list or an object of lists")


def tier_diagnostics_for_records(records: list[dict], names: tuple[str, ...] | list[str], score_of) -> dict | None:
    """Between-tier and within-tier diagnostics when every row is one of the four tiers.

    Rows with a missing or non-finite score stay out of that score's rank block
    and are counted in ``n_missing_score``. The structure block uses every row.
    A cache that is not stratified into the four tiers returns None.
    """
    tier_names = [str(record.get("stratum") or "") for record in records]
    if not tier_names or any(name not in TIER_ORDER for name in tier_names):
        return None
    decision_labels = [1 if record.get("accept") else 0 for record in records]
    by_score: dict[str, dict] = {}
    for name in names:
        kept_scores: list[float] = []
        kept_outcomes: list[float] = []
        kept_tiers: list[str] = []
        kept_labels: list[int] = []
        missing = 0
        for record, label, tier in zip(records, decision_labels, tier_names, strict=True):
            value = score_of(record, name)
            numeric = None
            if value is not None:
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    numeric = None
            if numeric is None or not math.isfinite(numeric):
                missing += 1
                continue
            kept_scores.append(numeric)
            kept_outcomes.append(float(record["human_mean"]))
            kept_tiers.append(tier)
            kept_labels.append(label)
        if kept_scores:
            score_report: dict = tier_rank_report(kept_scores, kept_outcomes, kept_tiers, kept_labels)
        else:
            score_report = {"n": 0}
        score_report["n_missing_score"] = missing
        score_report["n_records"] = len(records)
        by_score[name] = score_report
    return {
        "structure": tier_decision_structure(tier_names, decision_labels),
        "by_score": by_score,
    }


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv[1:] if argv is None else list(argv)
    from autopaperreview.sequential_eval import protocol_requested, sequential_cli

    if protocol_requested(raw):
        return sequential_cli(raw)
    parser = argparse.ArgumentParser(description="rank metrics for a local calibration cache")
    parser.add_argument("--cache", required=True)
    parser.add_argument("--ids")
    parser.add_argument("--split")
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--mode",
        choices=("candidates", "locked"),
        default="locked",
        help="locked reports the shipped rank (the preregistered candidate); candidates is diagnostic",
    )
    parser.add_argument(
        "--explore",
        action="store_true",
        help="score a locked cache without a formal pass; incomplete old caches are not forced",
    )
    parser.add_argument("--resamples", type=int, default=4000)
    parser.add_argument(
        "--fixed-set",
        choices=("iclr-dev", "none"),
        default="iclr-dev",
        help="iclr-dev scores the manifest dev set (192 papers, 48 per tier); none scores the cache as given",
    )
    parser.add_argument("--model-id", default="", help="required when --fixed-set iclr-dev")
    parser.add_argument("--effort", default="", help="required when --fixed-set iclr-dev")
    parser.add_argument(
        "--holdout-file",
        default="",
        help="gitignored private-holdout operator file (24 papers, 6 per tier); scores that slice instead of the dev set",
    )
    parser.add_argument(
        "--baseline-cache",
        default="",
        help="stored forecast-k1 scores (metadata.json plus papers/*/our_score.json) used when the local cache has no score",
    )
    parser.add_argument("--baseline-commit", default="", help="commit the baseline cache must name")
    parser.add_argument(
        "--baseline-digest",
        default="",
        help="manifest digest the baseline cache must name when --fixed-set is none",
    )
    parser.add_argument(
        "--readout",
        choices=("forecast-k1", "forecast-k2", "forecast-k3"),
        default="forecast-k1",
        help="research readout of a forecast prefix mean; the locked default stays forecast-k1",
    )
    args = parser.parse_args(argv)
    try:
        output = local_output(Path(args.output))
        with protected_output(output):
            return _run(args, output)
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _run(args, output):
    cache = assert_local_only(Path(args.cache))
    inputs = [Path(value) for value in (args.ids, args.holdout_file) if value]
    if args.fixed_set == "iclr-dev":
        inputs.append(manifest_path())
    inputs.append(cache / "fixed-eval-run.json")
    inputs.extend(cache.glob("papers/*/project/our_score.json"))
    inputs.extend(cache.glob("papers/*/heldout/human.json"))
    if args.baseline_cache:
        baseline = Path(args.baseline_cache).expanduser()
        inputs.append(baseline / "metadata.json")
        inputs.extend(baseline.glob("papers/*/our_score.json"))
    require_distinct_output(output, *inputs)
    fixed_meta: dict | None = None
    try:
        if args.fixed_set == "iclr-dev":
            manifest = assert_manifest()
            model_id, effort = assert_model_recorded(args.model_id, args.effort)
            if args.resamples != RANK_BOOTSTRAP["resamples"]:
                raise FixedEvalError(
                    f"fixed-set rank bootstrap resamples must be {RANK_BOOTSTRAP['resamples']}"
                )
            if args.holdout_file:
                if args.ids:
                    raise FixedEvalError("do not pass --ids with --holdout-file")
                holdout_papers = assert_holdout_file(assert_local_only(Path(args.holdout_file)), manifest)
                wanted = {str(paper["forum_id"]) for paper in holdout_papers}
                strata = {str(paper["forum_id"]): str(paper["tier"]) for paper in holdout_papers}
                slice_name = "iclr-holdout"
            else:
                if args.ids:
                    given = _load_ids(Path(args.ids), args.split)
                    if given != set(dev_ids(manifest)):
                        raise FixedEvalError("ICLR run ids do not match the fixed dev set")
                wanted = set(dev_ids(manifest))
                strata = {str(paper["forum_id"]): str(paper["tier"]) for paper in manifest["iclr"]["papers"]}
                slice_name = "iclr-dev"
            fixed_meta = {
                "bootstrap": dict(RANK_BOOTSTRAP),
                "content_sha256": manifest["content_sha256"],
                "effort": effort,
                "fixed_set": slice_name,
                "model_id": model_id,
                "status": manifest["status"],
            }
        else:
            if args.holdout_file:
                raise FixedEvalError("--holdout-file requires --fixed-set iclr-dev")
            wanted = _load_ids(Path(args.ids) if args.ids else None, args.split)
            strata = {}
    except FixedEvalError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    baseline_scores = None
    if args.baseline_cache:
        if not args.baseline_commit.strip():
            print("baseline cache requires --baseline-commit", file=sys.stderr)
            return 2
        if not args.model_id.strip() or not args.effort.strip():
            print("baseline cache requires --model-id and --effort", file=sys.stderr)
            return 2
        digest = fixed_meta["content_sha256"] if fixed_meta is not None else args.baseline_digest.strip()
        if not digest:
            print("baseline cache requires --baseline-digest when --fixed-set is none", file=sys.stderr)
            return 2
        try:
            loaded = load_baseline_cache(
                assert_local_only(Path(args.baseline_cache)),
                commit=args.baseline_commit.strip(),
                model_id=args.model_id.strip(),
                effort=args.effort.strip(),
                content_sha256=digest,
            )
        except FixedEvalError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        baseline_scores = loaded["scores"]
    dev_confirmation = fixed_meta is not None and fixed_meta["fixed_set"] == "iclr-dev"
    formal = fixed_meta is not None and not args.explore
    strict = args.mode == "locked" and not args.explore
    provenance = None
    outcome = _rank_outcomes(cache, wanted, baseline_scores)

    def _reject_empty() -> None:
        _write_rejected_rank_summary(output, outcome)
        print(
            "n=0 accuracy=empty "
            f"error_count={outcome['error_count']} "
            f"error_rate={outcome['error_rate']:.4f} "
            f"planned={outcome['planned']} confirmation=rejected"
        )

    try:
        stamp = _dev_stamp(cache) if formal else None
        records = _records(cache, wanted, baseline_scores, strict=strict)
        if formal and stamp != _dev_stamp(cache):
            raise FixedEvalError("fixed-run stamp changed while reading scores")
    except (FixedEvalError, RankScoreError) as exc:
        if outcome["planned"] > 0 and outcome["scored"] == 0 and "error-state" in str(exc):
            _reject_empty()
        print(str(exc), file=sys.stderr)
        return 2
    if outcome["planned"] > 0 and outcome["scored"] == 0:
        _reject_empty()
        return 2
    if strict and fixed_meta is None:
        if wanted is not None:
            target = set(wanted)
        else:
            target = {path.parents[1].name for path in cache.glob("papers/*/project/our_score.json")}
            target.update(baseline_scores or {})
        scored_ids = {str(record["forum_id"]) for record in records}
        if scored_ids != target:
            print(
                f"locked set incomplete: scored {len(scored_ids)} of {len(target)}",
                file=sys.stderr,
            )
            return 2
    if fixed_meta is not None and not args.explore:
        scored = {str(record["forum_id"]) for record in records}
        if scored != wanted:
            print(
                f"fixed set incomplete: scored {len(scored)} of {len(wanted or ())}",
                file=sys.stderr,
            )
            return 2
        for record in records:
            record["stratum"] = strata.get(str(record["forum_id"]))
    try:
        if fixed_meta is not None and not args.explore:
            _check_fixed_prompt(records, fixed_meta, stamp)
        elif fixed_meta is not None:
            _check_fixed_prompt(records, fixed_meta, None)
        if formal:
            provenance = _require_formal_provenance(cache, records, stamp, fixed_meta)
    except FixedEvalError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if len(records) < 2:
        print("not enough scored papers", file=sys.stderr)
        return 2

    readout = getattr(args, "readout", "forecast-k1") or "forecast-k1"
    if readout != "forecast-k1":
        if formal or (fixed_meta is not None and args.mode == "locked" and not args.explore):
            print("research readout is not the locked forecast-k1 confirmation", file=sys.stderr)
            return 2
        from autopaperreview.sequential_eval import SequentialEvalError, forecast_prefix_mean, readout_k

        width = readout_k(readout)
        for record in records:
            try:
                value = forecast_prefix_mean(record, width)
            except SequentialEvalError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            if value is None:
                print("research readout is missing a forecast prefix", file=sys.stderr)
                return 2
            record["rank_score"] = value
            candidates = dict(record.get("candidates") or {})
            candidates[readout] = value
            record["candidates"] = candidates
        confirmation_research = True
    else:
        confirmation_research = False

    def score_of(record: dict, name: str) -> float | None:
        if strict and name == "shipped" and not confirmation_research:
            return locked_rank_score(record.get("rank_score"))
        if name == "shipped":
            value = record.get("rank_score")
            return None if value is None else float(value)
        value = (record.get("candidates") or {}).get(name)
        return None if value is None else float(value)

    if args.mode == "locked":
        names: tuple[str, ...] = ("shipped",)
    else:
        present = [
            name
            for name in DIAGNOSTIC
            if any((record.get("candidates") or {}).get(name) is not None for record in records)
        ]
        names = (*SHIPPABLE, *present)
    try:
        table = candidate_table(
            records,
            score_of,
            names,
            resamples=args.resamples,
            require_complete=strict,
        )
    except RankScoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    summary = {
        name: {
            "spearman": row["point"]["spearman"],
            "auc": row["point"]["auc"],
        }
        for name, row in table.items()
    }
    report = None if args.mode == "locked" else selection_report(summary)
    chosen = None if report is None else report["chosen"]
    tied = [] if report is None else list(report["tied"])
    output.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "preregistered": LOCKED_CANDIDATE,
        "chosen": chosen,
        "tied": tied,
        "n": len(records),
        "metrics": table,
        "rows": records,
    }
    if confirmation_research:
        confirmation = "research"
    elif args.explore:
        confirmation = "explore"
    elif args.mode != "locked":
        confirmation = "diagnostic"
    elif fixed_meta is None:
        confirmation = "not_confirmed"
    else:
        confirmation = "pass"
    body["confirmation"] = confirmation
    if confirmation_research:
        body["readout"] = readout
    if provenance is not None and confirmation == "pass":
        body.update(provenance)
    if fixed_meta is not None:
        body.update(fixed_meta)
    body["planned"] = outcome["planned"]
    body["outcomes"] = outcome["counts"]
    body["outcomes_balanced"] = outcome["balanced"]
    body["error_count"] = outcome["error_count"]
    body["error_rate"] = outcome["error_rate"]
    primary = table.get("shipped") or (table.get(names[0]) if names else {}) or {}
    body["accuracy"] = (primary.get("point") or {}).get("spearman")
    grounded_count = sum(bool(row.get("grounded_weaknesses")) for row in records)
    if dev_confirmation and stamp and "run_id" in stamp:
        body["fixed_run_id"] = stamp["run_id"]
    if grounded_count:
        body["grounded_weaknesses_records"] = grounded_count
        body["forecast_prompt"] = "grounded-weaknesses" if grounded_count == len(records) else "mixed"
    diagnostics = tier_diagnostics_for_records(records, names, score_of)
    if diagnostics is not None:
        body["tier_diagnostics"] = diagnostics
    write_text(output, json.dumps(body, ensure_ascii=False, indent=2) + "\n")
    print(f"preregistered={LOCKED_CANDIDATE}")
    if fixed_meta is not None:
        print(
            f"fixed_set={fixed_meta['fixed_set']} status={fixed_meta['status']} "
            f"digest={fixed_meta['content_sha256']} model={fixed_meta['model_id']} "
            f"effort={fixed_meta['effort']}"
        )
    print(f"n={len(records)} mode={args.mode} confirmation={confirmation}")
    if confirmation_research:
        print(f"readout={readout}")
    if grounded_count:
        print(f"grounded_weaknesses_records={grounded_count}/{len(records)}")
    for name in names:
        intervals = table[name]["intervals"]
        print(
            f"{name}\tSpearman {format_interval(intervals['spearman'])}\t"
            f"AUC {format_interval(intervals['auc'])}"
        )
    structure = (body.get("tier_diagnostics") or {}).get("structure")
    if structure:
        auc = structure.get("tier_diagnostic_auc")
        auc_text = "undefined" if not isinstance(auc, (int, float)) else f"{float(auc):.5f}"
        print(
            f"tier_structure pairs={structure['pos_neg_pairs']} "
            f"same_tier_pairs={structure['same_tier_pairs']} "
            f"tier_diagnostic_auc={auc_text}"
        )
    if chosen:
        print(f"selected={chosen}")
        if report and report.get("rule"):
            print(f"rule={report['rule']}")
        if report and report.get("cap_adopted"):
            print("cap_adopted=yes")
        if len(tied) > 1:
            print("tied=" + ",".join(str(name) for name in tied))
    drops: dict[str, int] = {}
    for record in records:
        for key, count in (record.get("drop_counts") or {}).items():
            drops[str(key)] = drops.get(str(key), 0) + int(count)
    if drops:
        print("drops " + " ".join(f"{key}={drops[key]}" for key in sorted(drops)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
