"""Command-line interface for AutoPaperReview."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import shutil
import sys
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from . import __version__
from .artifacts import artifact_from_path
from .config import HarnessConfig, load_config
from .migration import load_review_input
from .model_exec import DEFAULT_MODEL_TIMEOUT_SECONDS
from .models import BatchCalibration, ReviewIssue, ReviewPackage, RunManifest
from .pipeline import (
    PipelineError,
    RunLockedError,
    _atomic_write,
    default_registry,
    load_manifest,
    run_lock,
    run_pipeline,
    validate_config_paths,
)
from .reporting import write_package_json

# Exit code of `run` when a stage waits for an agent drop. `calibrate-eval run` uses the same code.
EXIT_AWAITING_INPUT = 3


def _print_json(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def command_validate(args: argparse.Namespace) -> int:
    loaded = load_config(args.config)
    errors = validate_config_paths(loaded)
    result = {
        "status": "pass" if not errors else "fail",
        "config": str(loaded.path),
        "config_sha256": loaded.sha256,
        "stage_count": len(loaded.config.stages),
        "route_count": len(loaded.config.routes),
        "errors": errors,
    }
    _print_json(result)
    return 0 if not errors else 1


def run_summary(config: str | Path, *, force: bool = False, on_event=None) -> dict:
    """Run a project and describe the result. Shared by `run` and the MCP server."""
    from .handoff import run_status

    try:
        manifest = run_pipeline(config, force=force, on_event=on_event)
    except RunLockedError as exc:
        return {"status": "busy", "error": str(exc)}
    except PipelineError as exc:
        summary = {"status": "failed", "failed_stage": exc.stage_id, "error": str(exc)}
        if exc.stage_id is not None:
            status = run_status(config)
            summary["next"] = status["next"]
            summary["model_calls"] = status["model_calls"]
            summary["review_checks"] = status["review_checks"]
        return summary
    status = run_status(config)
    summary = {
        "status": "awaiting_input" if status["awaiting"] else "success",
        "run_id": manifest.run_id,
        "project_id": manifest.project_id,
        "source_sha256": manifest.source.sha256,
        "stages": [
            {"id": stage.id, "status": stage.status.value, "outputs": len(stage.outputs)}
            for stage in manifest.stages
        ],
        "awaiting": status["awaiting"],
        "notices": status["notices"],
        "outputs": status["outputs"],
        "model_calls": status["model_calls"],
        "review_checks": status["review_checks"],
        "next": status["next"],
    }
    if "score" in status:
        summary["score"] = status["score"]
    return summary


def command_run(args: argparse.Namespace) -> int:
    summary = run_summary(args.config, force=args.force)
    _print_json(summary)
    if summary["status"] in {"failed", "busy"}:
        print(f"error: {summary['error']}", file=sys.stderr)
        return 2
    return EXIT_AWAITING_INPUT if summary["status"] == "awaiting_input" else 0


def command_status(args: argparse.Namespace) -> int:
    from .handoff import run_status

    _print_json(run_status(args.config, detail=args.detail))
    return 0


def command_submit(args: argparse.Namespace) -> int:
    from .handoff import submit_drop

    drop_path = Path(args.drop).expanduser()
    if not drop_path.is_file():
        raise FileNotFoundError(f"drop file does not exist: {drop_path}")
    result = submit_drop(
        args.config,
        drop_path.read_text(encoding="utf-8"),
        stage_id=args.stage,
        kind=args.kind,
    )
    _print_json(result)
    return 0 if result["status"] == "accepted" else 1


def command_mcp(args: argparse.Namespace) -> int:
    from .mcp_server import serve_stdio

    return serve_stdio([Path(root) for root in args.root] or [Path.cwd()])


def command_inspect(args: argparse.Namespace) -> int:
    path = Path(args.path).expanduser().resolve()
    if path.is_dir():
        path = path / "run_manifest.json"
    manifest = load_manifest(path)
    _print_json(manifest.model_dump(mode="json"))
    return 0


def command_plugins(args: argparse.Namespace) -> int:
    registry = default_registry()
    _print_json({"stage_types": registry.names()})
    return 0


def command_schema(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    schemas = {
        "review-issue.schema.json": ReviewIssue.model_json_schema(),
        "review-package.schema.json": ReviewPackage.model_json_schema(),
        "run-manifest.schema.json": RunManifest.model_json_schema(),
        "harness-config.schema.json": HarnessConfig.model_json_schema(),
        "batch-calibration.schema.json": BatchCalibration.model_json_schema(),
    }
    for filename, schema in schemas.items():
        (output_dir / filename).write_text(
            json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    _print_json({"status": "success", "output_dir": str(output_dir), "schemas": sorted(schemas)})
    return 0


def command_templates(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir).expanduser().resolve()
    resources = sorted(
        [
            resource
            for resource in files("autopaperreview").joinpath("prompts").iterdir()
            if resource.name.endswith(".md")
        ],
        key=lambda resource: resource.name,
    )
    destinations = [output_dir / resource.name for resource in resources]
    conflicts = [path for path in destinations if path.exists()]
    if conflicts and not args.force:
        names = ", ".join(path.name for path in conflicts)
        raise FileExistsError(f"prompt templates already exist: {names}")

    output_dir.mkdir(parents=True, exist_ok=True)
    for resource, destination in zip(resources, destinations, strict=True):
        destination.write_text(resource.read_text(encoding="utf-8"), encoding="utf-8")
    _print_json(
        {
            "status": "success",
            "output_dir": str(output_dir),
            "templates": [resource.name for resource in resources],
        }
    )
    return 0


def command_migrate(args: argparse.Namespace) -> int:
    source_path = Path(args.source).expanduser().resolve()
    input_path = Path(args.input).expanduser().resolve()
    output_path = Path(args.output).expanduser().resolve()
    manuscript = artifact_from_path(source_path, role="manuscript.source", base=source_path.parent, base_name="workspace")
    package = load_review_input(input_path, manuscript=manuscript, project_id=args.project_id)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_package_json(package, output_path)
    _print_json(
        {
            "status": "success",
            "output": str(output_path),
            "issue_count": len(package.issues),
            "source_sha256": manuscript.sha256,
        }
    )
    return 0


def command_calibrate_eval_list(args: argparse.Namespace) -> int:
    from .public_calibration import list_venue

    rows = list_venue(args.listing, limit=args.limit)
    _print_json({"listing": args.listing, "papers": rows})
    return 0


def command_calibrate_eval_fetch(args: argparse.Namespace) -> int:
    from .public_calibration import fetch_manifest

    statuses = fetch_manifest(
        Path(args.manifest),
        Path(args.cache),
        pdf_fallback=args.pdf_fallback,
        max_pages=args.max_pages,
    )
    _print_json({"status": "success", "papers": statuses})
    return 0


def command_calibrate_eval_prepare(args: argparse.Namespace) -> int:
    from .public_calibration import prepare_cache

    rows = prepare_cache(Path(args.cache))
    _print_json({"status": "success", "papers": rows})
    return 0


def _load_only_ids(path: str | None, split: str | None) -> set[str] | None:
    if not path:
        return None
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        if not split or split not in payload:
            raise ValueError("an id file that is an object needs --split naming one of its lists")
        values = payload[split]
    elif isinstance(payload, list):
        values = payload
    else:
        raise ValueError("id file must be a list or an object of lists")
    return {str(item) for item in values}


def _git_tree() -> str | None:
    """The git tree of this checkout, when git can name it. Confirmation does not require it to equal HEAD later."""
    import re
    import subprocess

    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD^{tree}"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = completed.stdout.strip()
    if completed.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value):
        return None
    return value


def _completion_manifest(stamp: dict) -> dict:
    """One worker record. Paper ids stay in the local cache file."""
    worker = {
        "coefficient_set": stamp.get("coefficient_set"),
        "code_tree": stamp.get("code_tree"),
        "content_sha256": stamp.get("content_sha256"),
        "effort": stamp.get("effort"),
        "forum_ids": list(stamp.get("completed_ids") or []),
        "model_id": stamp.get("model_id"),
        "run_id": stamp.get("run_id"),
        "score_path": stamp.get("score_path"),
        "system_sha256": stamp.get("system_sha256"),
        "task_sha256": stamp.get("task_sha256"),
    }
    return {"workers": [worker]}


def command_calibrate_eval_run(args: argparse.Namespace) -> int:
    from .fixed_eval import assert_forecast_flags, assert_manifest, assert_model_recorded, dev_ids
    from .public_calibration import assert_local_only, run_cache

    only_ids = _load_only_ids(args.only_ids, args.split)
    fixed_stamp = None
    if args.fixed_set == "iclr-dev":
        if args.only_ids:
            raise ValueError("do not pass --only-ids with --fixed-set iclr-dev")
        manifest = assert_manifest()
        model_id, effort = assert_model_recorded(args.model_id, args.effort)
        assert_forecast_flags(
            cheap=args.cheap,
            holistic_mode=args.holistic_mode,
            holistic_samples=args.holistic_samples,
            related_work=args.related_work,
            coefficient_set=args.coefficient_set,
        )
        only_ids = set(dev_ids(manifest))
        fixed_stamp = {
            "cheap": bool(args.cheap),
            "coefficient_set": args.coefficient_set,
            "content_sha256": manifest["content_sha256"],
            "effort": effort,
            "fixed_set": "iclr-dev",
            "holistic_mode": args.holistic_mode,
            "holistic_samples": int(args.holistic_samples),
            "model_id": model_id,
            "related_work": args.related_work,
            "status": manifest["status"],
        }
        if args.grounded_weaknesses:
            fixed_stamp["grounded_weaknesses"] = True
        from .hashing import sha256_bytes
        from .model_exec import forecast_task_text, judgment_system_prompt

        task = forecast_task_text(grounded_weaknesses=bool(args.grounded_weaknesses))
        system = judgment_system_prompt("forecast")
        fixed_stamp["task_sha256"] = sha256_bytes(task.encode("utf-8"))
        fixed_stamp["system_sha256"] = sha256_bytes(system.encode("utf-8"))
        fixed_stamp["score_path"] = "rank_score"
        code_tree = _git_tree()
        if code_tree:
            fixed_stamp["code_tree"] = code_tree
    cache = assert_local_only(Path(args.cache))
    if fixed_stamp is not None:
        cache.mkdir(parents=True, exist_ok=True)
    lock = run_lock(cache) if fixed_stamp is not None else contextlib.nullcontext()
    with lock:
        if fixed_stamp is not None:
            stamp = cache / "fixed-eval-run.json"
            fixed_stamp.update(run_state="incomplete", run_id=uuid4().hex)
            _atomic_write(stamp, json.dumps(fixed_stamp, indent=2, sort_keys=True) + "\n")
        result = run_cache(
            cache,
            mode=args.mode,
            adapter=args.adapter,
            network_policy=args.network_policy,
            requires_network=args.requires_network,
            related_work=args.related_work,
            base_url=args.base_url,
            model=args.model_name,
            api_key_env=args.api_key_env,
            allow_remote=args.allow_remote,
            coefficient_set=args.coefficient_set,
            with_holistic=args.with_holistic,
            cheap=args.cheap,
            holistic_samples=args.holistic_samples,
            holistic_mode=args.holistic_mode,
            grounded_weaknesses=args.grounded_weaknesses,
            only_ids=only_ids,
        )
        if fixed_stamp is not None:
            scored_ids = {row["forum_id"] for row in result["scored"]}
            if not result["errors"] and not result["awaiting_judgment"]:
                if scored_ids == only_ids:
                    fixed_stamp["run_state"] = "complete"
                    fixed_stamp["completed_ids"] = sorted(scored_ids)
                    _atomic_write(stamp, json.dumps(fixed_stamp, indent=2, sort_keys=True) + "\n")
                    _atomic_write(
                        cache / "fixed-eval-completion.json",
                        json.dumps(_completion_manifest(fixed_stamp), indent=2, sort_keys=True) + "\n",
                    )
                else:
                    result["errors"].append({"error": "fixed run did not score every requested paper"})
            printed = {key: value for key, value in fixed_stamp.items() if key != "completed_ids"}
            result = {**result, "fixed_eval": printed}
    if result["awaiting_judgment"]:
        status = "awaiting_judgment"
        code = 3
    elif result["errors"]:
        status = "error"
        code = 2
    else:
        status = "success"
        code = 0
    _print_json({"status": status, **result})
    return code


def command_calibrate_eval_report(args: argparse.Namespace) -> int:
    from .public_calibration import write_report

    metrics = write_report(Path(args.cache), Path(args.output))
    _print_json({"status": "success", "output": str(Path(args.output).expanduser().resolve()), "metrics": metrics})
    return 0


def _cvpr_years(value: str) -> tuple[int, ...]:
    try:
        years = tuple(int(part.strip()) for part in value.split(",") if part.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError("years must be comma-separated integers") from exc
    if not years:
        raise argparse.ArgumentTypeError("years must list at least one year")
    return years


def command_cvpr_tier_list(args: argparse.Namespace) -> int:
    from .cvpr_tier import list_catalog

    catalog = list_catalog(
        Path(args.cache),
        years=args.years,
        fixture_dir=Path(args.fixture) if args.fixture else None,
    )
    _print_json({"years": [year.model_dump() for year in catalog.years]})
    return 0


def _cvpr_set_list(values: list[str] | None) -> list[str] | None:
    if not values:
        return None
    found: list[str] = []
    for item in values:
        found.extend(part.strip() for part in str(item).split(",") if part.strip())
    return found or None


def command_cvpr_tier_fetch(args: argparse.Namespace) -> int:
    from .cvpr_tier import fetch_sample

    manifest = fetch_sample(
        Path(args.cache),
        n_per_tier=args.n_per_tier,
        seed=args.seed,
        fixture_dir=Path(args.fixture) if args.fixture else None,
        set_id=args.set_id,
        exclude_sets=_cvpr_set_list(args.exclude_sets),
    )
    from .fixed_eval import assert_cvpr_stage

    note = assert_cvpr_stage(
        args.set_id,
        [paper.paper_id for paper in manifest.papers],
        stage="fetch",
    )
    body = {
        "status": "success",
        "seed": manifest.seed,
        "n_per_tier": manifest.n_per_tier,
        "draws": manifest.draws,
        "paper_count": len(manifest.papers),
    }
    if note is not None:
        body["fixed_eval"] = note
    _print_json(body)
    return 0


def command_cvpr_tier_prepare(args: argparse.Namespace) -> int:
    from .cvpr_tier import prepare_manuscripts

    rows = prepare_manuscripts(Path(args.cache), variant=args.variant, set_id=args.set_id)
    _print_json({"status": "success", "papers": rows, "variant": args.variant, "set_id": args.set_id})
    return 0


def _registered_sample_ids(cache: Path, set_id: str) -> list[str] | None:
    path = cache / "sets" / set_id / "sample_manifest.json"
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    papers = payload.get("papers") if isinstance(payload, dict) else None
    if not isinstance(papers, list):
        raise ValueError(f"{set_id} sample manifest has no papers")
    return [str(item["paper_id"]) for item in papers if isinstance(item, dict) and item.get("paper_id")]


def command_cvpr_tier_run(args: argparse.Namespace) -> int:
    from .cvpr_tier import run_model
    from .fixed_eval import SEALED_CVPR, assert_cvpr_stage
    from .public_calibration import assert_local_only

    if args.set_id in {"S24-P", "S24-D2", *SEALED_CVPR}:
        cache = assert_local_only(Path(args.cache))
        if args.set_id in SEALED_CVPR:
            assert_cvpr_stage(args.set_id, [], stage="run")
        else:
            sample_ids = _registered_sample_ids(cache, args.set_id)
            if sample_ids is not None:
                assert_cvpr_stage(args.set_id, sample_ids, stage="run")

    result = run_model(
        Path(args.cache),
        model_id=args.model_id,
        backend=args.backend,
        holistic_mode=args.holistic_mode,
        holistic_samples=args.holistic_samples,
        command_template=args.command_template,
        command_timeout=args.command_timeout,
        adapter=args.adapter,
        base_url=args.base_url,
        endpoint_model=args.model_name,
        api_key_env=args.api_key_env,
        allow_remote=args.allow_remote,
        network_policy=args.network_policy,
        temperature=args.temperature,
        set_id=args.set_id,
        variant=args.variant,
        confirm=args.confirm,
        lock_path=Path(args.lock) if args.lock else None,
        handoff_dir=Path(args.handoff_dir) if args.handoff_dir else None,
        custody=Path(args.custody) if args.custody else None,
        repeats=args.repeats,
        round_id=args.round_id,
    )
    if result["awaiting_judgment"]:
        status = "awaiting_judgment"
        code = 3
    elif result["errors"]:
        status = "error"
        code = 2
    else:
        status = "success"
        code = 0
    _print_json({"status": status, **result})
    return code


def command_cvpr_tier_report(args: argparse.Namespace) -> int:
    from .cvpr_tier import write_report

    metrics = write_report(
        Path(args.cache),
        Path(args.output),
        resamples=args.resamples,
        seed=args.bootstrap_seed,
        set_id=args.set_id,
        confirm=args.confirm,
        lock_path=Path(args.lock) if args.lock else None,
        custody=Path(args.custody) if args.custody else None,
    )
    _print_json(
        {
            "status": "success",
            "output": str(Path(args.output).expanduser().resolve()),
            "models": list(metrics["models"]),
        }
    )
    return 0


def _cvpr_templates(value: str) -> tuple[str, ...]:
    found = tuple(part.strip() for part in value.split(",") if part.strip())
    if not found:
        raise argparse.ArgumentTypeError("templates must name at least one of P-A, P-T, P-D")
    return found


def command_cvpr_tier_probe(args: argparse.Namespace) -> int:
    from .cvpr_probe import run_probe

    result = run_probe(
        Path(args.cache),
        model_id=args.model_id,
        backend=args.backend,
        command_template=args.command_template,
        command_timeout=args.command_timeout,
        templates=tuple(args.templates),
        batch_size=args.batch_size,
        seed=args.seed,
        decoy_count=args.decoys,
        controls_path=Path(args.controls) if args.controls else None,
        passages_path=Path(args.passages) if args.passages else None,
        catalog_path=Path(args.catalog) if args.catalog else None,
        set_id=args.set_id,
        variant=args.variant,
        handoff_dir=Path(args.handoff_dir) if args.handoff_dir else None,
        custody=Path(args.custody) if args.custody else None,
    )
    status = "error" if result["errors"] else "success"
    _print_json({"status": status, **result})
    return 2 if result["errors"] else 0


def command_cvpr_tier_controls(args: argparse.Namespace) -> int:
    from .cvpr_probe import fetch_negative_controls

    payload = fetch_negative_controls(since=args.since, category=args.category, limit=args.limit)
    destination = Path(args.output).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _print_json({"status": "success", "output": str(destination), "papers": len(payload["papers"])})
    return 0


def command_cvpr_tier_decoys(args: argparse.Namespace) -> int:
    from .cvpr_probe import synthetic_decoys, titles_from_catalog_payload

    titles: list[str] = []
    digests: set[str] = set()
    if args.catalog:
        catalog_payload = json.loads(Path(args.catalog).expanduser().read_text(encoding="utf-8"))
        titles, digests = titles_from_catalog_payload(catalog_payload)
    payload = {
        "papers": synthetic_decoys(args.count, seed=args.seed, catalog_titles=titles, catalog_digests=digests),
        "seed": args.seed,
        "source": "synthetic",
    }
    destination = Path(args.output).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _print_json({"status": "success", "output": str(destination), "papers": len(payload["papers"])})
    return 0


def command_cvpr_tier_round(args: argparse.Namespace) -> int:
    from .cvpr_rounds import append_round

    row = append_round(
        Path(args.cache),
        {
            "backend": args.backend,
            "model_id": args.model_id,
            "notes": args.notes,
            "repeats": args.repeats,
            "round": args.round_id,
            "set_id": args.set_id,
            "variant": args.variant,
        },
    )
    _print_json({"status": "success", "round": row["round"], "model_id": row["model_id"]})
    return 0


def command_cvpr_tier_lock(args: argparse.Namespace) -> int:
    from .cvpr_sets import build_lock, ensure_cache_registry, write_lock

    registry = ensure_cache_registry(Path(args.cache)) if args.cache else None
    lock = build_lock(
        registry,
        holistic_mode=args.holistic_mode,
        holistic_samples=args.holistic_samples,
    )
    write_lock(Path(args.output), lock)
    _print_json(
        {
            "status": "success",
            "output": str(Path(args.output).expanduser().resolve()),
            "protocol": lock["protocol"],
            "sha256": lock["sha256"],
        }
    )
    return 0


def command_annotate(args: argparse.Namespace) -> int:
    from .pdf_annotate import (
        annotate_pdf,
        discover_review_markdown,
        pymupdf_available,
        resolve_annotation_request,
    )

    if not pymupdf_available():
        raise RuntimeError(
            "annotated PDF export requires PyMuPDF; pip install 'autopaperreview[pdf]'"
        )
    request = resolve_annotation_request(
        Path(args.target),
        pdf=Path(args.pdf) if args.pdf else None,
        package=Path(args.package) if args.package else None,
        output=Path(args.output) if args.output else None,
    )
    if args.review:
        review_path = Path(args.review).expanduser()
        if not review_path.is_file():
            raise FileNotFoundError(f"review markdown does not exist: {review_path}")
        review_markdown = review_path.read_text(encoding="utf-8")
    else:
        review_markdown = discover_review_markdown(request.run_dir, request.project_dir)
    package = ReviewPackage.model_validate_json(request.package_path.read_text(encoding="utf-8"))
    placements = annotate_pdf(
        request.pdf_path,
        package,
        request.output_path,
        review_markdown=review_markdown,
    )
    project_copy = None
    if args.output is None and request.project_dir is not None:
        copy_path = request.project_dir / "annotated_manuscript.pdf"
        distinct = copy_path.resolve() not in {request.output_path.resolve(), request.pdf_path.resolve()}
        if distinct:
            copy_path.write_bytes(request.output_path.read_bytes())
            project_copy = str(copy_path)
    highlighted = sum(1 for item in placements if item.placement != "page-note")
    page_notes = sum(1 for item in placements if item.placement == "page-note")
    _print_json(
        {
            "status": "success",
            "output": str(request.output_path),
            "project_copy": project_copy,
            "source_pdf": str(request.pdf_path),
            "package": str(request.package_path),
            "placed": len(placements),
            "highlighted": highlighted,
            "page_notes": page_notes,
            "items": [item.as_dict() for item in placements],
        }
    )
    return 0


def command_doctor(args: argparse.Namespace) -> int:
    modules = ["docling", "pydantic_ai", "opentelemetry", "openreview", "paperqa", "pypdfium2", "pymupdf"]
    commands = ["docker", "pandoc", "pdftotext", "promptfoo"]
    optional_modules = {}
    for name in modules:
        importable = bool(importlib.util.find_spec(name))
        optional_modules[name] = {
            "importable": importable,
            "bundled_adapter": False,
            "status": "importable, not bundled" if importable else "not installed",
        }
    optional_commands = {}
    for name in commands:
        path = shutil.which(name)
        optional_commands[name] = {
            "path": path,
            "status": "available" if path else "missing",
        }
    _print_json(
        {
            "framework_version": __version__,
            "python": sys.version.split()[0],
            "core": {"pydantic": bool(importlib.util.find_spec("pydantic"))},
            "bundled_stage_types": default_registry().names(),
            "bundled_review_adapters": [
                "autopaperreview.adapters:DeterministicManuscriptAdapter",
                "autopaperreview.adapters:FixtureReviewAdapter",
                "autopaperreview.adapters:AgentJudgmentAdapter",
                "autopaperreview.model_exec:OpenAICompatibleAdapter",
            ],
            "bundled_visual_inspectors": [
                "autopaperreview.visual_agent:AgentFindingsInspector",
                "autopaperreview.visual_agent:HostedVisionInspector",
                "autopaperreview.model_exec:OpenAICompatibleVisionInspector",
            ],
            "optional_modules": optional_modules,
            "optional_commands": optional_commands,
            "notes": [
                "Optional modules are not adapters. A stage plugin must convert their output into AutoPaperReview records.",
                "execute_review calls a declared module:attribute adapter.",
                "OpenAICompatibleAdapter calls an OpenAI-compatible chat endpoint. Loopback is allowed by default, including a hostname that resolves only to loopback. A remote endpoint needs allow_remote, network_policy = allow, and an env-var key. The key is not part of the stage signature. bilingual = true adds a zh-Hans pass. Fixture JSON and the deterministic adapter remain equal options.",
                "With command in place of base_url, OpenAICompatibleAdapter runs a local CLI such as Claude Code once per judgment call, prompt on stdin. It needs allow_remote and network_policy = allow.",
            ],
        }
    )
    return 0


INIT_ADAPTERS = {
    "deterministic": "autopaperreview.adapters:DeterministicManuscriptAdapter",
    "agent": "autopaperreview.adapters:AgentJudgmentAdapter",
}


def _toml_basic_string(value: str) -> str:
    """Quote ``value`` as a TOML basic string, escaping quotes, backslashes, and control characters."""
    escaped: list[str] = []
    for character in value:
        code = ord(character)
        if character in '"\\':
            escaped.append("\\" + character)
        elif code < 0x20 or code == 0x7F:
            escaped.append(f"\\u{code:04X}")
        elif 0xD800 <= code <= 0xDFFF:
            raise ValueError("a TOML string cannot hold a lone surrogate")
        else:
            escaped.append(character)
    return '"' + "".join(escaped) + '"'


def command_init(args: argparse.Namespace) -> int:
    _print_json(
        write_project(
            Path(args.path),
            project_id=args.project_id,
            title=args.title,
            adapter=args.adapter,
            pdf=Path(args.pdf) if args.pdf else None,
            main_only=args.main_only,
            main_pages=args.main_pages,
        )
    )
    return 0


def _main_pdf_review_toml(project_id: str, title: str, review_params: str) -> str:
    """One closed-book route over the main paper. No artifacts check, supplement, or search."""
    return f'''schema_version = 1

[project]
id = {_toml_basic_string(project_id)}
title = {_toml_basic_string(title)}
source = "manuscript.txt"
run_root = ".runs"
default_language = "en"
network_policy = "deny"

[[routes]]
id = "M0"
name = "Structured closed-book review"
kind = "prompt"
prompt = "prompts/closed_book_v1.md"
prompt_version = "1.1"

[[stages]]
id = "ingest"
type = "ingest"

[[stages]]
id = "ledger"
type = "ledger"
depends_on = ["ingest"]

[[stages]]
id = "agenda"
type = "agenda"
depends_on = ["ledger"]

[[stages]]
id = "prompt_packets"
type = "prompt_packet"
depends_on = ["ingest"]
[stages.params]
include_source_text = true

[[stages]]
id = "review"
type = "execute_review"
depends_on = ["prompt_packets", "ledger"]
[stages.params]
{review_params}
[[stages]]
id = "consensus"
type = "consensus"
depends_on = ["review", "agenda"]

[[stages]]
id = "report"
type = "report"
depends_on = ["consensus"]
[stages.params]
min_issues = 0
require_ledger = true
require_first_read_on_major = true
require_quote_on_major = true
'''


def write_project(
    target: Path,
    *,
    project_id: str,
    title: str,
    adapter: str = "deterministic",
    pdf: Path | None = None,
    main_only: bool = False,
    main_pages: str | None = None,
) -> dict:
    """Create a minimal local-first review project. ``adapter`` is a key of ``INIT_ADAPTERS``.

    With ``pdf``, ``manuscript.txt`` is the PDF's text and the PDF is copied as
    ``manuscript.pdf``. ``main_only`` keeps the main paper (body and references)
    and writes the single-route main-PDF template. ``main_pages`` such as
    ``1-10`` sets the main paper's pages instead of detecting them and implies
    ``main_only``.
    """
    import re

    from .main_pdf import read_manuscript_pdf, write_page_range

    if adapter not in INIT_ADAPTERS:
        raise ValueError(f"adapter must be one of {sorted(INIT_ADAPTERS)}")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]*", project_id):
        raise ValueError("project id must start with a letter and use letters, digits, '.', '_', or '-'")
    if not title.strip():
        raise ValueError("title must not be empty")
    main_only = main_only or bool(main_pages)
    if main_only and pdf is None:
        raise ValueError("a main-only review reads the manuscript from a PDF; pass the PDF")
    if adapter == "agent":
        review_params = (
            f'adapter = "{INIT_ADAPTERS[adapter]}"\n'
            'fixture_path = "judgment.json"\n'
            "verify_excerpts = true\n"
        )
    else:
        review_params = f'adapter = "{INIT_ADAPTERS[adapter]}"\n'
    target = target.expanduser().resolve()
    if target.exists() and any(target.iterdir()):
        raise FileExistsError(f"target directory is not empty: {target}")
    # Read the PDF before creating anything, so a bad PDF leaves no half-made project.
    source = (
        read_manuscript_pdf(Path(pdf).expanduser(), main_only=main_only, main_pages=main_pages)
        if pdf is not None
        else None
    )
    target.mkdir(parents=True, exist_ok=True)
    source_record: dict | None = None
    if source is None:
        (target / "manuscript.txt").write_text(
            "Synthetic manuscript placeholder. Replace this file with the document to review.\n",
            encoding="utf-8",
        )
    else:
        (target / "manuscript.txt").write_text(source.text, encoding="utf-8")
        wrote_pdf = write_page_range(source.source, target / "manuscript.pdf", source.last_page)
        source_record = {**source.record(), "manuscript_pdf": "manuscript.pdf" if wrote_pdf else None}
        (target / "source_pdf.json").write_text(
            json.dumps(source_record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    if not main_only:
        artifacts_dir = target / "artifacts"
        artifacts_dir.mkdir()
        (artifacts_dir / "results.json").write_text(
            '{\n  "accuracy": null,\n  "note": "Replace with experimental outputs bound to the manuscript."\n}\n',
            encoding="utf-8",
        )
    templates_dir = target / "prompts"
    template_args = argparse.Namespace(output_dir=str(templates_dir), force=True)
    with contextlib.redirect_stdout(io.StringIO()):
        command_templates(template_args)
    if main_only:
        (target / "review.toml").write_text(
            _main_pdf_review_toml(project_id, title, review_params), encoding="utf-8"
        )
        return _project_result(target, adapter, source_record, template="main-pdf")
    (target / "review.toml").write_text(
        f'''schema_version = 1

[project]
id = {_toml_basic_string(project_id)}
title = {_toml_basic_string(title)}
source = "manuscript.txt"
run_root = ".runs"
default_language = "en"
network_policy = "deny"

[[routes]]
id = "M0"
name = "Structured closed-book review"
kind = "prompt"
prompt = "prompts/closed_book_v1.md"
prompt_version = "1.1"

[[routes]]
id = "M2"
name = "Metric and protocol review"
kind = "prompt"
prompt = "prompts/metric_protocol_v1.md"
prompt_version = "1.1"

[[routes]]
id = "M3"
name = "SAR-shaped grounded review"
kind = "literature"
prompt = "prompts/sar_grounded_review_v1.md"
prompt_version = "1.1"

[[routes]]
id = "M4"
name = "Literature audit"
kind = "literature"
prompt = "prompts/literature_audit_v1.md"
prompt_version = "1.1"

[[routes]]
id = "M5"
name = "Reproducibility audit"
kind = "prompt"
prompt = "prompts/reproducibility_v1.md"
prompt_version = "1.1"

[[routes]]
id = "M6"
name = "Figure-grounded visual review"
kind = "visual"
prompt = "prompts/figure_grounded_v1.md"
prompt_version = "1.0"

[[routes]]
id = "M7"
name = "Per-contribution evidence and retrieval audit"
kind = "prompt"
prompt = "prompts/contribution_audit_v1.md"
prompt_version = "1.0"

[[routes]]
id = "M8"
name = "First-read clarity review"
kind = "prompt"
prompt = "prompts/first_read_v1.md"
prompt_version = "1.0"

[[routes]]
id = "M9"
name = "Layout and format visual QA"
kind = "visual"
prompt = "prompts/visual_qa_v1.md"
prompt_version = "1.1"

[[stages]]
id = "ingest"
type = "ingest"

[[stages]]
id = "ledger"
type = "ledger"
depends_on = ["ingest"]

[[stages]]
id = "agenda"
type = "agenda"
depends_on = ["ledger"]

[[stages]]
id = "workspace"
type = "workspace_inspect"
depends_on = ["ingest"]
[stages.params]
paths = ["manuscript.txt", "artifacts"]

[[stages]]
id = "prompt_packets"
type = "prompt_packet"
depends_on = ["ingest"]
[stages.params]
include_source_text = true

[[stages]]
id = "review"
type = "execute_review"
depends_on = ["prompt_packets", "ledger"]
[stages.params]
{review_params}
[[stages]]
id = "integrity"
type = "integrity"
depends_on = ["workspace", "ledger"]

[[stages]]
id = "consensus"
type = "consensus"
depends_on = ["review", "integrity", "agenda"]

[[stages]]
id = "report"
type = "report"
depends_on = ["consensus"]
[stages.params]
min_issues = 0
require_ledger = true
require_integrity = true
require_first_read_on_major = true
require_quote_on_major = true
''',
        encoding="utf-8",
    )
    return _project_result(target, adapter, source_record, template="default")


def _project_result(target: Path, adapter: str, source_record: dict | None, *, template: str) -> dict:
    result = {
        "status": "success",
        "project_dir": str(target),
        "config": str(target / "review.toml"),
        "adapter": INIT_ADAPTERS[adapter],
        "template": template,
    }
    if source_record is not None:
        result["manuscript_source"] = source_record
    if adapter == "agent":
        result["drop_path"] = str(target / "judgment.json")
    return result


def command_calibrate(args: argparse.Namespace) -> int:
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        import tomli as tomllib

    from .rating import TieNote, calibrate_packages

    batch_path = Path(args.batch).expanduser().resolve()
    payload = tomllib.loads(batch_path.read_text(encoding="utf-8"))
    root = batch_path.parent
    packages = []
    for item in payload.get("packages", []):
        path = (root / str(item["path"])).resolve()
        packages.append(ReviewPackage.model_validate_json(path.read_text(encoding="utf-8")))
    ties = [
        TieNote(
            str(item["left_project_id"]),
            str(item["right_project_id"]),
            str(item.get("axis") or "unspecified"),
            str(item["same_bin_justified"]),
        )
        for item in payload.get("ties", [])
    ]
    batch = calibrate_packages(packages, ties)
    output = Path(args.output).expanduser().resolve() if args.output else root / "batch_calibration.json"
    output.write_text(
        json.dumps(batch.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    _print_json(
        {
            "status": "success",
            "output": str(output),
            "order": batch.order,
            "pairs": [
                {
                    "left": pair.left_project_id,
                    "right": pair.right_project_id,
                    "left_value": pair.left_value,
                    "right_value": pair.right_value,
                    "decision_gap": pair.decision_gap,
                    "axis": pair.axis,
                }
                for pair in batch.pairs
            ],
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autopaperreview")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    from .proposal.cli import register as register_proposal_review

    register_proposal_review(subparsers)

    validate = subparsers.add_parser("validate", help="validate a review TOML file and local paths")
    validate.add_argument("config")
    validate.set_defaults(func=command_validate)

    run = subparsers.add_parser(
        "run",
        help="run or resume a review pipeline; exit 3 when a stage awaits an agent drop",
    )
    run.add_argument("config")
    run.add_argument("--force", action="store_true", help="rerun every enabled stage")
    run.set_defaults(func=command_run)

    status = subparsers.add_parser(
        "status",
        help="print the run state, awaiting agent drops, and outputs as JSON",
    )
    status.add_argument("config")
    status.add_argument("--detail", action="store_true", help="add a fill-in template to each awaiting drop")
    status.set_defaults(func=command_status)

    submit = subparsers.add_parser(
        "submit",
        help="check an agent drop with the stage's own validation, then write it to its declared path",
    )
    submit.add_argument("config")
    submit.add_argument("drop", help="JSON file holding the drop")
    submit.add_argument("--stage", help="stage id; needed when review.toml declares several drops")
    submit.add_argument(
        "--kind",
        choices=("review_judgment", "visual_findings", "related_work_findings", "related_work_confirmation"),
        help="drop kind; needed when one stage declares two drops",
    )
    submit.set_defaults(func=command_submit)

    mcp = subparsers.add_parser(
        "mcp",
        help="serve the review tools to an MCP client (Claude Code, Codex CLI, ...) over stdio",
    )
    mcp.add_argument(
        "--root",
        action="append",
        default=[],
        help="directory the tools may read and write; repeatable; default is the working directory",
    )
    mcp.set_defaults(func=command_mcp)

    inspect = subparsers.add_parser("inspect", help="print a run manifest")
    inspect.add_argument("path")
    inspect.set_defaults(func=command_inspect)

    annotate = subparsers.add_parser(
        "annotate",
        help="add evidence highlights, margin tags, and comments to a manuscript PDF",
    )
    annotate.add_argument(
        "target",
        help="run directory, review.toml, run_manifest.json, or a review package JSON",
    )
    annotate.add_argument("--pdf", help="manuscript PDF; discovered from the run when omitted")
    annotate.add_argument("--package", help="review package JSON; defaults to the report output")
    annotate.add_argument(
        "--output",
        help="annotated PDF path; default is <run>/annotated_manuscript.pdf",
    )
    annotate.add_argument(
        "--review",
        help="review markdown; Strengths, Weaknesses, and Questions citations set the highlight colour",
    )
    annotate.set_defaults(func=command_annotate)

    plugins = subparsers.add_parser("plugins", help="list registered stage types")
    plugins.set_defaults(func=command_plugins)

    schema = subparsers.add_parser("schema", help="export canonical JSON Schemas")
    schema.add_argument("output_dir")
    schema.set_defaults(func=command_schema)

    templates = subparsers.add_parser("templates", help="export packaged review prompt templates")
    templates.add_argument("output_dir")
    templates.add_argument("--force", action="store_true", help="replace existing template files")
    templates.set_defaults(func=command_templates)

    migrate = subparsers.add_parser("migrate", help="convert legacy review JSON to the canonical package")
    migrate.add_argument("input")
    migrate.add_argument("output")
    migrate.add_argument("--source", required=True)
    migrate.add_argument("--project-id", required=True)
    migrate.set_defaults(func=command_migrate)

    calibrate = subparsers.add_parser("calibrate", help="order rated packages and require same-bin reasons")
    calibrate.add_argument("batch", help="TOML file listing package paths and tie notes")
    calibrate.add_argument("--output", help="where to write batch_calibration.json")
    calibrate.set_defaults(func=command_calibrate)

    doctor = subparsers.add_parser("doctor", help="inspect optional adapter availability")
    doctor.set_defaults(func=command_doctor)

    calibrate_eval = subparsers.add_parser(
        "calibrate-eval",
        help="compare the declared ICLR formula to public human scores without fitting",
    )
    eval_sub = calibrate_eval.add_subparsers(dest="eval_command", required=True)

    eval_list = eval_sub.add_parser("list", help="list public submissions for one ICLR venue listing")
    eval_list.add_argument("--listing", required=True)
    eval_list.add_argument("--limit", type=int, default=20)
    eval_list.set_defaults(func=command_calibrate_eval_list)

    eval_fetch = eval_sub.add_parser("fetch", help="fetch public PDFs and held-out official ratings")
    eval_fetch.add_argument("--manifest", required=True)
    eval_fetch.add_argument("--cache", required=True)
    eval_fetch.add_argument("--pdf-fallback", choices=("none", "arxiv"), default="arxiv")
    eval_fetch.add_argument("--max-pages", type=int, default=40)
    eval_fetch.set_defaults(func=command_calibrate_eval_fetch)

    eval_prepare = eval_sub.add_parser("prepare", help="write prompt packets for fetched papers")
    eval_prepare.add_argument("--cache", required=True)
    eval_prepare.set_defaults(func=command_calibrate_eval_prepare)

    eval_run = eval_sub.add_parser("run", help="run the judgment adapter and the declared rating")
    eval_run.add_argument("--cache", required=True)
    eval_run.add_argument("--mode", choices=("agent", "adapter"), default="agent")
    eval_run.add_argument("--adapter", help="module:attribute used when --mode adapter")
    eval_run.add_argument("--base-url", help="OpenAI-compatible chat base URL")
    eval_run.add_argument("--model", dest="model_name", help="model name sent to that endpoint")
    eval_run.add_argument("--api-key-env", default="APR_MODEL_API_KEY")
    eval_run.add_argument("--allow-remote", action="store_true")
    eval_run.add_argument("--related-work", choices=("off", "agent", "live"), default="off")
    eval_run.add_argument("--network-policy", choices=("deny", "metadata_only", "allow"), default="deny")
    eval_run.add_argument("--requires-network", action="store_true")
    eval_run.add_argument("--coefficient-set", default="apr-iclr-cap-v2")
    eval_run.add_argument("--with-holistic", action="store_true")
    eval_run.add_argument(
        "--grounded-weaknesses",
        action="store_true",
        help="ask forecast reviewers for actionable weaknesses and write their located comments to model/forecast-feedback.txt",
    )
    eval_run.add_argument(
        "--cheap",
        action="store_true",
        help="holistic samples only; skip contributions, ledger, dimensions, and fatal",
    )
    from .anchors import HOLISTIC_MODES
    from .model_exec import DEFAULT_HOLISTIC_MODE, DEFAULT_HOLISTIC_SAMPLES

    eval_run.add_argument(
        "--holistic-samples",
        type=int,
        default=DEFAULT_HOLISTIC_SAMPLES,
        help=(
            "holistic samples per paper: forecast panels in forecast mode, simulated discussions in "
            "rebuttal mode, simulated panels in matched and panel modes, expert reads in expert "
            "mode, audit-then-score pairs in audited mode, venue-mean calls in mean mode; the "
            "default is the locked evaluation K of 1"
        ),
    )
    eval_run.add_argument(
        "--holistic-mode",
        choices=HOLISTIC_MODES,
        default=DEFAULT_HOLISTIC_MODE,
        help=(
            "forecast: one simulated three-reviewer panel on the full manuscript in which each "
            "reviewer gives a probability over the official ratings, ranked by the mean expected "
            "rating (the locked candidate forecast-k1); rebuttal: concurrent simulated "
            "three-reviewer reviews of the full manuscript carried through the authors' response, "
            "ranked by the mean official rating held at the end of the discussion (the previous "
            "candidate rebuttal-k2); matched: concurrent simulated "
            "topic-matched four-reviewer panels reading the main text with the venue's rating "
            "norms (matched-k2); panel: concurrent simulated mixed-role "
            "panels on the full manuscript (panel-k2); expert: concurrent expert reads with the "
            "paper's field context (expert-k2); audited: one verified audit call then one scoring "
            "call (audited-k1); mean: plain venue-mean calls (mean-k3 at K=3)"
        ),
    )
    eval_run.add_argument("--only-ids", help="gitignored JSON list, or an object of lists")
    eval_run.add_argument("--split", help="key inside --only-ids when that file is an object")
    eval_run.add_argument(
        "--fixed-set",
        choices=("none", "iclr-dev"),
        default="none",
        help="iclr-dev scores the manifest dev set (192 papers, 48 per tier); none scores the cache as given",
    )
    eval_run.add_argument("--model-id", default="", help="required with --fixed-set iclr-dev")
    eval_run.add_argument("--effort", default="", help="required with --fixed-set iclr-dev")
    eval_run.set_defaults(func=command_calibrate_eval_run)

    eval_report = eval_sub.add_parser("report", help="write Spearman, MAE, bin agreement, AUC, and spread")
    eval_report.add_argument("--cache", required=True)
    eval_report.add_argument("--output", required=True)
    eval_report.set_defaults(func=command_calibrate_eval_report)

    from .cvpr_tier import (
        DEFAULT_BOOTSTRAP_RESAMPLES,
        DEFAULT_BOOTSTRAP_SEED,
        DEFAULT_N_PER_TIER,
        DEFAULT_SEED,
        DEFAULT_YEARS,
    )

    cvpr_tier = eval_sub.add_parser(
        "cvpr-tier",
        help="report whether a review mode's rank separates CVPR oral, highlight, and poster",
    )
    cvpr_sub = cvpr_tier.add_subparsers(dest="cvpr_command", required=True)

    cvpr_list = cvpr_sub.add_parser("list", help="write the tier catalog and print year counts")
    cvpr_list.add_argument("--cache", required=True)
    cvpr_list.add_argument(
        "--years",
        type=_cvpr_years,
        default=DEFAULT_YEARS,
        help="comma-separated years, default 2024,2025",
    )
    cvpr_list.add_argument("--fixture", help="directory of synthetic virtual JSON and Open Access HTML")
    cvpr_list.set_defaults(func=command_cvpr_tier_list)

    cvpr_fetch = cvpr_sub.add_parser("fetch", help="draw a stratified sample and cache PDFs or fixture text")
    cvpr_fetch.add_argument("--cache", required=True)
    cvpr_fetch.add_argument("--n-per-tier", type=int, default=DEFAULT_N_PER_TIER)
    cvpr_fetch.add_argument("--seed", type=int, default=DEFAULT_SEED)
    cvpr_fetch.add_argument("--fixture", help="directory of fixture manuscript text for fixture:// PDFs")
    cvpr_fetch.add_argument("--set", dest="set_id", help="registered set id; quotas and seed come from the registry")
    cvpr_fetch.add_argument(
        "--exclude-sets",
        action="append",
        default=None,
        help="extra set ids to exclude, repeatable or comma-separated",
    )
    cvpr_fetch.set_defaults(func=command_cvpr_tier_fetch)

    cvpr_prepare = cvpr_sub.add_parser("prepare", help="extract manuscripts without opening tier labels")
    cvpr_prepare.add_argument("--cache", required=True)
    cvpr_prepare.add_argument("--set", dest="set_id", help="prepare one registered set")
    cvpr_prepare.add_argument("--variant", choices=("A0", "A1", "A2"), help="write manuscripts/<variant>/")
    cvpr_prepare.set_defaults(func=command_cvpr_tier_prepare)

    cvpr_run = cvpr_sub.add_parser(
        "run",
        help="judge the sample with a free-form model id and a pluggable backend",
    )
    cvpr_run.add_argument("--cache", required=True)
    cvpr_run.add_argument(
        "--model-id",
        required=True,
        help="free-form label such as grok-4.7-cursor, opus-local, or astra-local",
    )
    cvpr_run.add_argument(
        "--backend",
        choices=("command", "replay", "adapter"),
        required=True,
        help="command runs the local CLI. replay is a file handoff. adapter is refused and no API key is read",
    )
    cvpr_run.add_argument("--holistic-samples", type=int, default=DEFAULT_HOLISTIC_SAMPLES)
    cvpr_run.add_argument("--holistic-mode", choices=HOLISTIC_MODES, default=DEFAULT_HOLISTIC_MODE)
    cvpr_run.add_argument("--adapter", help="module:attribute with complete(prompt, scratch) -> str")
    cvpr_run.add_argument("--base-url", help="OpenAI-compatible chat base URL")
    cvpr_run.add_argument("--model", dest="model_name", help="endpoint model name, separate from --model-id")
    cvpr_run.add_argument("--api-key-env", default="APR_MODEL_API_KEY")
    cvpr_run.add_argument("--allow-remote", action="store_true")
    cvpr_run.add_argument("--network-policy", choices=("deny", "metadata_only", "allow"), default="deny")
    cvpr_run.add_argument(
        "--command-template",
        help=(
            "argv template for this model's local CLI. The prompt is passed on stdin. "
            "Placeholders are {prompt_file} {answer_file} {model} {paper_id} {handoff_id} {mode}. "
            "{paper_id} and {handoff_id} are the opaque handoff id. {prompt_file} is optional. "
            "Values are quoted. The template is split into argv and must not contain an API key"
        ),
    )
    cvpr_run.add_argument("--command-timeout", type=float, default=DEFAULT_MODEL_TIMEOUT_SECONDS)
    cvpr_run.add_argument("--temperature", type=float, default=None)
    cvpr_run.add_argument("--set", dest="set_id", help="run one registered set")
    cvpr_run.add_argument("--variant", choices=("A0", "A1", "A2"))
    cvpr_run.add_argument("--confirm", action="store_true", help="required with --lock for a sealed set")
    cvpr_run.add_argument("--lock", help="lock.json from cvpr-tier lock")
    cvpr_run.add_argument("--handoff-dir", help="replay directory outside the cache and the checkout")
    cvpr_run.add_argument("--custody", help="directory that holds sealed labels, outside the cache")
    cvpr_run.add_argument("--repeats", type=int, default=1, help="command-backend repeats of each paper, for ICC")
    cvpr_run.add_argument("--round", dest="round_id", help="record this candidate in rounds.jsonl and key the run directory")
    cvpr_run.set_defaults(func=command_cvpr_tier_run)

    cvpr_report = cvpr_sub.add_parser("report", help="compare stored model runs on the shared sample")
    cvpr_report.add_argument("--cache", required=True)
    cvpr_report.add_argument("--output", required=True)
    cvpr_report.add_argument("--resamples", type=int, default=DEFAULT_BOOTSTRAP_RESAMPLES)
    cvpr_report.add_argument("--bootstrap-seed", type=int, default=DEFAULT_BOOTSTRAP_SEED)
    cvpr_report.add_argument("--set", dest="set_id", help="report one registered set")
    cvpr_report.add_argument("--confirm", action="store_true", help="open a sealed set once")
    cvpr_report.add_argument("--lock", help="lock.json from cvpr-tier lock")
    cvpr_report.add_argument("--custody", help="directory that holds sealed labels")
    cvpr_report.set_defaults(func=command_cvpr_tier_report)

    cvpr_lock = cvpr_sub.add_parser("lock", help="write lock.json hashes and protocol defaults")
    cvpr_lock.add_argument("--output", required=True)
    cvpr_lock.add_argument("--cache", help="use this cache's set registry; default is the committed registry")
    cvpr_lock.add_argument("--holistic-mode", choices=HOLISTIC_MODES, default=DEFAULT_HOLISTIC_MODE)
    cvpr_lock.add_argument("--holistic-samples", type=int, default=DEFAULT_HOLISTIC_SAMPLES)
    cvpr_lock.set_defaults(func=command_cvpr_tier_lock)

    cvpr_probe = cvpr_sub.add_parser(
        "probe",
        help="run P-A, P-T, and P-D contamination probes without reading tier labels",
    )
    cvpr_probe.add_argument("--cache", required=True)
    cvpr_probe.add_argument("--model-id", required=True)
    cvpr_probe.add_argument("--backend", choices=("command", "replay"), required=True)
    cvpr_probe.add_argument("--command-template")
    cvpr_probe.add_argument("--command-timeout", type=float, default=900.0)
    cvpr_probe.add_argument("--templates", type=_cvpr_templates, default=("P-A", "P-T", "P-D"))
    cvpr_probe.add_argument("--batch-size", type=int, default=10)
    cvpr_probe.add_argument("--seed", type=int, default=DEFAULT_SEED)
    cvpr_probe.add_argument("--decoys", type=int, default=3, help="synthetic decoys mixed into each batch")
    cvpr_probe.add_argument("--controls", help="JSON from cvpr-tier controls; omit to skip negative controls")
    cvpr_probe.add_argument("--passages", help="JSON of verbatim passages and three paraphrases per paper id")
    cvpr_probe.add_argument("--catalog", help="catalog JSON or title-digest file; decoys must not match it")
    cvpr_probe.add_argument("--set", dest="set_id")
    cvpr_probe.add_argument("--variant", choices=("A0", "A1", "A2"))
    cvpr_probe.add_argument("--handoff-dir")
    cvpr_probe.add_argument("--custody")
    cvpr_probe.set_defaults(func=command_cvpr_tier_probe)

    cvpr_controls = cvpr_sub.add_parser(
        "controls",
        help="fetch arXiv cs.CV metadata in a date window; not used by the unit tests",
    )
    cvpr_controls.add_argument("--output", required=True)
    cvpr_controls.add_argument("--since", default="2026-07-15")
    cvpr_controls.add_argument("--category", default="cs.CV")
    cvpr_controls.add_argument("--limit", type=int, default=20)
    cvpr_controls.set_defaults(func=command_cvpr_tier_controls)

    cvpr_decoys = cvpr_sub.add_parser("decoys", help="write synthetic decoy metadata; no network")
    cvpr_decoys.add_argument("--output", required=True)
    cvpr_decoys.add_argument("--count", type=int, default=4)
    cvpr_decoys.add_argument("--seed", type=int, default=DEFAULT_SEED)
    cvpr_decoys.add_argument("--catalog", help="catalog JSON or title-digest file; decoys must not match it")
    cvpr_decoys.set_defaults(func=command_cvpr_tier_decoys)

    cvpr_round = cvpr_sub.add_parser("round", help="append one candidate to rounds.jsonl")
    cvpr_round.add_argument("--cache", required=True)
    cvpr_round.add_argument("--round", dest="round_id", required=True)
    cvpr_round.add_argument("--model-id", required=True)
    cvpr_round.add_argument("--variant", choices=("A0", "A1", "A2"))
    cvpr_round.add_argument("--set", dest="set_id")
    cvpr_round.add_argument("--backend", choices=("command", "replay"))
    cvpr_round.add_argument("--repeats", type=int, default=None)
    cvpr_round.add_argument("--notes", default="")
    cvpr_round.set_defaults(func=command_cvpr_tier_round)

    init = subparsers.add_parser("init", help="create a minimal local-first review project")
    init.add_argument("path")
    init.add_argument("--project-id", default="new-review")
    init.add_argument("--title", default="New manuscript review")
    init.add_argument(
        "--adapter",
        choices=sorted(INIT_ADAPTERS),
        default="deterministic",
        help="agent: execute_review waits for a judgment drop written by a host agent",
    )
    init.add_argument(
        "--pdf",
        help="manuscript PDF: its text becomes manuscript.txt and the PDF is copied as manuscript.pdf",
    )
    init.add_argument(
        "--main-only",
        action="store_true",
        help="review the main paper only: drop appendix pages and write the single-route main-PDF project",
    )
    init.add_argument(
        "--main-pages",
        help="pages of the main paper, such as 1-10, instead of detecting them; implies --main-only",
    )
    init.set_defaults(func=command_init)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if getattr(args, "proposal_harness", False):
            from .proposal.file_io import require_proposal_platform

            require_proposal_platform()
        return int(args.func(args))
    except (PipelineError, RuntimeError, ValidationError, ValueError, OSError, ImportError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
