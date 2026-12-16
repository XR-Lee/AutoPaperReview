"""Forecast sample reuse, command quota and rate limits, and run/status reporting.

Synthetic fixtures only. No model API is called. The stage-file hashes were
taken from a fresh forecast run on pre-release e0964ef, before this batch.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from typing import Any

from autopaperreview.cli import run_summary
from autopaperreview.command_transport import CommandTransportError, plain_reply_failure, transport_failure_kind
from autopaperreview.handoff import run_status
from autopaperreview.model_exec import (
    SCHEMA_RETRY_PREAMBLE,
    ModelExecutionError,
    ModelSession,
    OpenAICompatibleAdapter,
    _call_identity,
    _failure_kind,
    _request_stem,
    _reused_exchange_bytes,
    _transport_disposition,
    retry_kind,
)
from autopaperreview.pipeline import run_pipeline
from tests.test_model_exec import (
    MANUSCRIPT,
    ChatServer,
    _chat,
    _contribution,
    _forecast_content,
    _http_error,
    _text_request,
    _write_project,
)

# One-hot panels. Means are 3, 5, 6, 8, and 10, so the K-sample mean is not any one sample.
_ONE_HOT = {
    3: [0, 1, 0, 0, 0, 0],
    5: [0, 0, 1, 0, 0, 0],
    6: [0, 0, 0, 1, 0, 0],
    8: [0, 0, 0, 0, 1, 0],
    10: [0, 0, 0, 0, 0, 1],
}
_PANEL_RATINGS = (3, 5, 6, 8, 10)

# Stage files of a fresh K=3 forecast run with one repeated synthetic panel.
# exchanges.json is omitted: its row order follows thread completion, and it
# records the loopback port. Every other stage file is byte-stable.
_FRESH_STAGE_SHA256 = {
    "stages/consensus/consensus.json": "b6915d1398af5e18ac88dee74a8a1a5fb8070a68e93880a7521d6b399c1b4566",
    "stages/ingest/source.json": "3f185f09969290039f96d7237fb538f34647347e320c7854cbdecc2c20f0f1e9",
    "stages/prompt_packets/M7.md": "76cec802b54de2a29fb7a97a8776199d841169fefd06825c5cbc2c29f996f2b4",
    "stages/rate/package.json": "126352bc8d764b610e3e679edb6f8eea9026f4eea982bb5bc1e6391ef30d41a3",
    "stages/review/model/forecast-1.attempt-1.request.json": "c7ea375df3a243f6e400b54a0cecf68f4ff088b80e0239c28d03d9fa2d8cf215",
    "stages/review/model/forecast-1.attempt-1.response.json": "9f57d7b64454c3f5e8d5bff27192d8b9e5c156945c07abb75e36c1fe36787605",
    "stages/review/model/forecast-2.attempt-1.request.json": "c7ea375df3a243f6e400b54a0cecf68f4ff088b80e0239c28d03d9fa2d8cf215",
    "stages/review/model/forecast-2.attempt-1.response.json": "9f57d7b64454c3f5e8d5bff27192d8b9e5c156945c07abb75e36c1fe36787605",
    "stages/review/model/forecast-3.attempt-1.request.json": "c7ea375df3a243f6e400b54a0cecf68f4ff088b80e0239c28d03d9fa2d8cf215",
    "stages/review/model/forecast-3.attempt-1.response.json": "9f57d7b64454c3f5e8d5bff27192d8b9e5c156945c07abb75e36c1fe36787605",
    "stages/review/model/rejected.json": "37517e5f3dc66819f61f5a7bb8ace1921282415f10551d2defa5c3eb0985b570",
    "stages/review/package.json": "5b790b1e92f7ee88d803abb738485a41c3838f40561bb11589d8cc3195cb222c",
}
_FRESH_EXCHANGE_KEYS = {
    "attempt",
    "judgment",
    "request_path",
    "request_sha256",
    "response_path",
    "response_sha256",
    "transport_try",
}

_CLI = textwrap.dedent(
    """
    import fcntl, json, os, sys
    args = sys.argv[1:]
    def value(flag):
        return args[args.index(flag) + 1] if flag in args else None
    sys.stdin.read()
    log_path = value("--log")
    lock_path = log_path + ".lock"
    with open(lock_path, "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        calls = json.load(open(log_path, encoding="utf-8")) if os.path.exists(log_path) else []
        calls.append({"n": len(calls) + 1})
        json.dump(calls, open(log_path, "w", encoding="utf-8"))
        index = len(calls)
        fcntl.flock(lock, fcntl.LOCK_UN)
    mode = "ok"
    mode_path = value("--mode-file")
    if mode_path and os.path.exists(mode_path):
        mode = open(mode_path, encoding="utf-8").read().strip() or "ok"
    if mode == "quota" or (mode == "quota-third" and index == 3):
        sys.stderr.write("Error: 402 Payment Required: usage balance exhausted\\n")
        sys.exit(1)
    if mode == "rate":
        sys.stdout.write("Error: 429 Too Many Requests\\n")
        sys.exit(0)
    if mode == "plain":
        sys.stdout.write("Error: model overloaded\\n")
        sys.exit(0)
    replies = json.load(open(value("--replies"), encoding="utf-8"))
    sys.stdout.write(replies[(index - 1) % len(replies)])
    """
)


def _panel(rating: int, decision: float) -> str:
    weights = _ONE_HOT[rating]
    return _forecast_content(
        ratings=(rating, rating, rating),
        probabilities=(weights, weights, weights),
        predicted_mean=float(rating),
        rating=decision,
    )


def _envelope(text: str) -> bytes:
    return json.dumps(
        {"choices": [{"message": {"role": "assistant", "content": text}}]}
    ).encode("utf-8")


def _command_project(
    workspace: Path,
    command: list[str],
    *,
    judgments: list[str],
    samples: int | None = None,
    with_rate: bool = False,
) -> Path:
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "manuscript.txt").write_text(MANUSCRIPT, encoding="utf-8")
    prompts = workspace / "prompts"
    prompts.mkdir()
    (prompts / "contribution_audit_v1.md").write_text("Audit each listed contribution. This packet is synthetic.\n", encoding="utf-8")
    routes = "\n".join(f'{name} = "M7"' for name in judgments)
    judgment_list = ", ".join(f'"{item}"' for item in judgments)
    samples_line = f"holistic_samples = {samples}\n" if samples is not None else ""
    mode_line = 'holistic_mode = "forecast"\n' if "holistic" in judgments else ""
    tail = ""
    if with_rate:
        tail = """
[[stages]]
id = "consensus"
type = "consensus"
depends_on = ["review"]

[[stages]]
id = "rate"
type = "rate"
depends_on = ["consensus"]
[stages.params]
coefficient_set = "apr-fusion-v1"
"""
    config = workspace / "review.toml"
    config.write_text(
        textwrap.dedent(
            f"""
            schema_version = 1

            [project]
            id = "synthetic-forecast-integrity"
            title = "Synthetic forecast integrity"
            source = "manuscript.txt"
            run_root = ".runs"
            default_language = "en"
            network_policy = "allow"

            [[routes]]
            id = "M7"
            name = "Per-contribution evidence and retrieval audit"
            kind = "prompt"
            prompt = "prompts/contribution_audit_v1.md"
            prompt_version = "1.0"

            [[stages]]
            id = "ingest"
            type = "ingest"

            [[stages]]
            id = "prompt_packets"
            type = "prompt_packet"
            depends_on = ["ingest"]
            [stages.params]
            include_source_text = true

            [[stages]]
            id = "review"
            type = "execute_review"
            depends_on = ["prompt_packets"]
            [stages.params]
            adapter = "autopaperreview.model_exec:OpenAICompatibleAdapter"
            command = {json.dumps(command)}
            model = "synthetic-cli"
            allow_remote = true
            requires_network = true
            judgments = [{judgment_list}]
            timeout_seconds = 30
            {samples_line}{mode_line}
            [stages.params.packet_routes]
            {routes}
            """
        ).strip()
        + "\n"
        + tail,
        encoding="utf-8",
    )
    return config


class ReuseKeyTests(unittest.TestCase):
    def test_schema_retry_preamble_matches_the_historical_prompt(self) -> None:
        historical = (
            "Validation failed. Return one JSON object that matches the schema "
            "and nothing else.\n"
        )
        self.assertEqual(SCHEMA_RETRY_PREAMBLE, historical)

    def test_call_identity_splits_the_sample_index(self) -> None:
        self.assertEqual(_call_identity("forecast-2"), ("forecast", "2"))
        self.assertEqual(_call_identity("forecast-10"), ("forecast", "10"))
        self.assertEqual(_call_identity("contributions"), ("contributions", None))
        self.assertEqual(_call_identity("fatal-verify"), ("fatal-verify", None))
        self.assertEqual(_request_stem("forecast-2.attempt-1.request.json"), "forecast-2")
        self.assertEqual(
            _request_stem("forecast-2.attempt-3.transport-2.request.json"),
            "forecast-2",
        )
        self.assertIsNone(_request_stem("forecast-2.attempt-1.response.json"))

    def test_identical_requests_reuse_only_the_same_sample(self) -> None:
        root = Path(tempfile.mkdtemp())
        # The attempt directory name is what the reuse walk recognises.
        scratch = root / ".attempts" / "review-2-aaaaaaaa"
        prior = root / ".attempts" / "review-1-bbbbbbbb" / "model"
        prior.mkdir(parents=True)
        scratch.mkdir(parents=True)
        wire = b'{"model":"synthetic","messages":[]}'
        first = _envelope("sample-one")
        second = _envelope("sample-two")
        third = b"Error: 402 Payment Required"
        for name, body in (
            ("forecast-1.attempt-1", first),
            ("forecast-2.attempt-1", second),
            ("forecast-3.attempt-1", third),
        ):
            (prior / f"{name}.request.json").write_bytes(wire)
            (prior / f"{name}.response.json").write_bytes(body)
        later = prior / "forecast-1.attempt-1.transport-2.response.json"
        (prior / "forecast-1.attempt-1.transport-2.request.json").write_bytes(wire)
        later.write_bytes(_envelope("sample-one-retry"))
        os.utime(prior / "forecast-2.attempt-1.response.json", (10, 10))
        os.utime(prior / "forecast-1.attempt-1.response.json", (20, 20))
        os.utime(later, (30, 30))
        try:
            self.assertEqual(
                _reused_exchange_bytes(scratch, wire, judgment="forecast-2"),
                second,
            )
            self.assertEqual(
                _reused_exchange_bytes(scratch, wire, judgment="forecast-1"),
                _envelope("sample-one-retry"),
            )
            self.assertIsNone(_reused_exchange_bytes(scratch, wire, judgment="forecast-3"))
            self.assertIsNone(_reused_exchange_bytes(scratch, wire, judgment="forecast-4"))
            self.assertIsNone(_reused_exchange_bytes(scratch, b"other", judgment="forecast-1"))
            self.assertIsNone(_reused_exchange_bytes(scratch, wire, judgment="fatal-verify"))
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_command_text_is_quota_or_rate_limit_and_plain_errors_are_not_judgments(self) -> None:
        self.assertEqual(transport_failure_kind("Error: 402 Payment Required: usage balance exhausted"), "quota")
        self.assertEqual(transport_failure_kind("Error: 429 Too Many Requests"), "rate_limit")
        self.assertEqual(transport_failure_kind("rate limit exceeded"), "rate_limit")
        self.assertEqual(transport_failure_kind("synthetic failure"), "fail")
        self.assertEqual(plain_reply_failure("Error: 429 Too Many Requests"), ("rate_limit", "Error: 429 Too Many Requests"))
        quota = plain_reply_failure("Error: 402 Payment Required: usage balance exhausted")
        self.assertIsNotNone(quota)
        assert quota is not None
        self.assertEqual(quota[0], "quota")
        self.assertEqual(plain_reply_failure("Error: model overloaded"), ("fail", "Error: model overloaded"))
        self.assertIsNone(plain_reply_failure("not json"))
        self.assertIsNone(plain_reply_failure('{"wrong": true}'))
        self.assertIsNone(plain_reply_failure('```json\n{"items":[]}\n```'))
        self.assertEqual(
            _transport_disposition(CommandTransportError("Error: 429 Too Many Requests", kind="rate_limit")),
            "retry",
        )
        self.assertEqual(
            _transport_disposition(CommandTransportError("402", kind="quota")),
            "fail",
        )
        self.assertEqual(_transport_disposition(CommandTransportError("synthetic failure")), "fail")
        self.assertEqual(_transport_disposition(_http_error(402)), "fail")
        self.assertEqual(_transport_disposition(_http_error(429)), "retry")
        self.assertEqual(_transport_disposition(_http_error(503)), "retry")
        self.assertEqual(_transport_disposition(_http_error(400)), "fail")
        self.assertEqual(_failure_kind(_http_error(402)), "quota")
        self.assertEqual(retry_kind({"messages": [{"role": "user", "content": "manuscript"}]}, 1), "initial")
        self.assertEqual(
            retry_kind({"messages": [{"role": "user", "content": SCHEMA_RETRY_PREAMBLE + "bad"}]}, 2),
            "schema",
        )
        self.assertEqual(
            retry_kind({"messages": [{"role": "user", "content": "Unresolved contribution anchors."}]}, 2),
            "check",
        )

    def test_http_402_fails_once_and_http_429_still_retries(self) -> None:
        delays: list[float] = []
        ModelSession.sleeper = delays.append
        scratch = Path(tempfile.mkdtemp())
        try:
            calls: list[int] = []

            def transport(request: Any, timeout: float) -> bytes:
                del request, timeout
                calls.append(1)
                raise _http_error(402)

            with self.assertRaises(ModelExecutionError) as caught:
                OpenAICompatibleAdapter(transport).execute(_text_request(), scratch)
            self.assertEqual(calls, [1])
            self.assertEqual(delays, [])
            self.assertIn("quota or billing", str(caught.exception))
            self.assertIn("HTTP 402", str(caught.exception))
            self.assertNotIn("transport retries", str(caught.exception))
        finally:
            ModelSession.sleeper = time.sleep
            shutil.rmtree(scratch, ignore_errors=True)


class ForecastCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.cli = self.root / "fake_cli.py"
        self.cli.write_text(_CLI, encoding="utf-8")
        self.log = self.root / "calls.json"
        self.mode = self.root / "mode.txt"
        self.mode.write_text("ok\n", encoding="utf-8")
        self.replies = self.root / "replies.json"
        self._sleeper = ModelSession.sleeper
        self.delays: list[float] = []
        ModelSession.sleeper = self.delays.append

    def tearDown(self) -> None:
        ModelSession.sleeper = self._sleeper
        self._temporary.cleanup()

    def command(self) -> list[str]:
        return [
            sys.executable,
            str(self.cli),
            "--log",
            str(self.log),
            "--mode-file",
            str(self.mode),
            "--replies",
            str(self.replies),
        ]

    def calls(self) -> list[dict[str, Any]]:
        if not self.log.is_file():
            return []
        return json.loads(self.log.read_text(encoding="utf-8"))

    def test_raising_the_sample_count_reuses_each_sample_and_reports_the_score(self) -> None:
        panels = [_panel(rating, float(index + 1)) for index, rating in enumerate(_PANEL_RATINGS)]
        self.replies.write_text(json.dumps(panels), encoding="utf-8")
        config = _command_project(
            self.root / "project",
            self.command(),
            judgments=["holistic"],
            samples=3,
            with_rate=True,
        )
        first = run_pipeline(config)
        self.assertEqual(len(self.calls()), 3)
        stage_dir = self.root / "project" / ".runs" / first.run_id / "stages" / "review"
        first_package = json.loads((stage_dir / "package.json").read_text(encoding="utf-8"))
        first_panels = first_package["metadata"]["holistic_rating"]["forecast_panels"]
        request_hashes = {row["request_sha256"] for row in first.stage("review").metadata["model_exchanges"]}
        self.assertEqual(len(request_hashes), 1)
        self.assertEqual([item["sample"] for item in first_panels], [0, 1, 2])
        summary = run_summary(config)
        self.assertEqual(summary["model_calls"], {"fresh": 3, "reused": 0})

        # The stage cache would skip review. Changing K forces the stage to run again.
        config.write_text(config.read_text().replace("holistic_samples = 3", "holistic_samples = 5"))
        # The cache-hit summary above rewrote nothing. Run the wider sample.
        second = run_pipeline(config)
        self.assertEqual(len(self.calls()), 5)
        review = second.stage("review")
        assert review is not None
        reused = sorted(
            row["judgment"] for row in review.metadata["model_exchanges"] if row.get("reused_prior_exchange")
        )
        fresh = sorted(
            row["judgment"] for row in review.metadata["model_exchanges"] if not row.get("reused_prior_exchange")
        )
        self.assertEqual(reused, ["forecast-1", "forecast-2", "forecast-3"])
        self.assertEqual(fresh, ["forecast-4", "forecast-5"])
        package = json.loads(
            (self.root / "project" / ".runs" / second.run_id / "stages" / "review" / "package.json").read_text(
                encoding="utf-8"
            )
        )
        panels_now = package["metadata"]["holistic_rating"]["forecast_panels"]
        self.assertEqual(panels_now[:3], first_panels)
        self.assertEqual(len({item["forecast_mean"] for item in panels_now}), 5)
        status = run_status(config)
        self.assertEqual(status["model_calls"], {"fresh": 2, "reused": 3})
        reported = run_summary(config)
        self.assertEqual(reported["model_calls"], {"fresh": 2, "reused": 3})
        score = status["score"]
        means = [item["forecast_mean"] for item in score["samples"]]
        self.assertEqual(score["rank"]["candidate"], "forecast-k1")
        self.assertEqual(score["rank"]["samples_used"], ["forecast-1"])
        self.assertEqual(score["rank"]["value"], means[0])
        self.assertEqual(
            score["k_sample_mean"]["samples_used"],
            ["forecast-1", "forecast-2", "forecast-3", "forecast-4", "forecast-5"],
        )
        self.assertEqual(score["k_sample_mean"]["value"], 6.4)
        self.assertNotEqual(score["rank"]["value"], score["k_sample_mean"]["value"])
        self.assertEqual(score["decision"]["samples_used"], score["k_sample_mean"]["samples_used"])
        self.assertEqual(score["decision"]["value"], 3.0)
        self.assertEqual(score["venue_bin"]["from"], "mean decision")
        self.assertEqual(score["venue_bin"]["samples_used"], score["k_sample_mean"]["samples_used"])
        self.assertEqual(score["venue_bin"]["value"], 5)
        self.assertEqual(score["prefix_candidates"]["forecast-k1"]["samples_used"], ["forecast-1"])
        self.assertEqual(
            score["prefix_candidates"]["forecast-k3"]["samples_used"],
            ["forecast-1", "forecast-2", "forecast-3"],
        )
        self.assertNotIn("forecast-k4", score["prefix_candidates"])
        self.assertNotIn("forecast-k5", score["prefix_candidates"])
        rated = json.loads(
            (self.root / "project" / ".runs" / second.run_id / "stages" / "rate" / "package.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertNotIn("forecast-k4", rated["overall_score"]["metadata"]["candidates"])
        self.assertEqual(len(score["samples"]), 5)
        self.assertEqual([item["reused"] for item in score["samples"]], [True, True, True, False, False])
        self.assertTrue(any(item["role"] == "review.package.rated" for item in status["outputs"]))
        self.assertEqual(reported["score"]["rank"], score["rank"])

    def test_a_quota_failure_is_rerun_only_for_the_sample_that_failed(self) -> None:
        panels = [_panel(rating, float(index + 1)) for index, rating in enumerate(_PANEL_RATINGS[:4])]
        self.replies.write_text(json.dumps(panels), encoding="utf-8")
        self.mode.write_text("quota-third\n", encoding="utf-8")
        config = _command_project(
            self.root / "project",
            self.command(),
            judgments=["holistic"],
            samples=3,
            with_rate=True,
        )
        failed = run_summary(config)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(len(self.calls()), 3)
        self.assertIn("quota or billing", failed["error"])
        self.assertIn("402", failed["error"])
        self.assertNotIn("transport retries", failed["error"])
        self.assertNotIn("Fix the input", failed["next"])
        self.assertIn("quota", failed["next"])
        self.assertEqual(failed["review_checks"]["schema_retries"], 0)
        run_dir = self.root / "project" / ".runs" / "synthetic-forecast-integrity"
        manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
        review = next(stage for stage in manifest["stages"] if stage["id"] == "review")
        attempt = run_dir / review["metadata"]["attempt_dir"] / "model"
        stored = {}
        for path in attempt.glob("forecast-*.response.json"):
            try:
                payload = json.loads(path.read_bytes())
                payload["choices"][0]["message"]["content"]
            except (json.JSONDecodeError, KeyError, IndexError, TypeError):
                continue
            stored[path.name] = path.read_bytes()
        self.assertEqual(len(stored), 2)

        self.mode.write_text("ok\n", encoding="utf-8")
        manifest_ok = run_pipeline(config)
        self.assertEqual(len(self.calls()), 4)
        promoted = run_dir / "stages" / "review" / "model"
        for name, raw in stored.items():
            self.assertEqual((promoted / name).read_bytes(), raw)
        review_record = manifest_ok.stage("review")
        assert review_record is not None
        reused = [row["judgment"] for row in review_record.metadata["model_exchanges"] if row.get("reused_prior_exchange")]
        fresh = [row["judgment"] for row in review_record.metadata["model_exchanges"] if not row.get("reused_prior_exchange")]
        self.assertEqual(len(reused), 2)
        self.assertEqual(len(fresh), 1)
        self.assertEqual(run_status(config)["model_calls"], {"fresh": 1, "reused": 2})
        package = json.loads((run_dir / "stages" / "review" / "package.json").read_text(encoding="utf-8"))
        means = package["metadata"]["holistic_rating"]["forecast_samples"]
        self.assertEqual(len(means), 3)
        self.assertEqual(len(set(means)), 3)

    def test_rate_limit_retries_and_plain_error_text_is_not_a_schema_retry(self) -> None:
        self.replies.write_text(json.dumps([_contribution()]), encoding="utf-8")
        self.mode.write_text("rate\n", encoding="utf-8")
        config = _command_project(self.root / "project", self.command(), judgments=["contributions"])
        failed = run_summary(config)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(len(self.calls()), 3)
        self.assertIn("transport retries", failed["error"])
        self.assertIn("429", failed["error"])
        self.assertNotIn("Validation failed", failed["error"])
        self.assertNotIn("Fix the input", failed["next"])
        self.assertIn("rate limit", failed["next"])
        self.assertEqual(failed["review_checks"]["schema_retries"], 0)
        self.assertEqual(failed["review_checks"]["extra_calls"], 0)
        self.assertEqual(failed["model_calls"], {"fresh": 3, "reused": 0})
        self.assertEqual(self.delays, [0.5, 1.0])

        self.log.unlink()
        self.mode.write_text("plain\n", encoding="utf-8")
        plain = run_summary(config)
        self.assertEqual(plain["status"], "failed")
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.delays, [0.5, 1.0])
        self.assertIn("not a judgment", plain["error"])
        self.assertNotIn("Validation failed", plain["error"])
        self.assertNotIn("transport retries", plain["error"])
        self.assertEqual(plain["review_checks"]["schema_retries"], 0)
        self.assertIn("Fix the input", plain["next"])

    def test_quota_from_the_command_is_fatal(self) -> None:
        self.replies.write_text(json.dumps([_contribution()]), encoding="utf-8")
        self.mode.write_text("quota\n", encoding="utf-8")
        config = _command_project(self.root / "project", self.command(), judgments=["contributions"])
        failed = run_summary(config)
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("quota or billing", failed["error"])
        self.assertIn("402", failed["error"])
        self.assertNotIn("transport retries", failed["error"])
        self.assertNotIn("Validation failed", failed["error"])
        self.assertNotIn("Fix the input", failed["next"])
        self.assertIn("billing", failed["next"])
        self.assertEqual(failed["review_checks"]["schema_retries"], 0)
        self.assertEqual(self.delays, [])

    def test_schema_retries_and_rejected_items_reach_run_and_status(self) -> None:
        bad = _contribution("this sentence was not written in the manuscript")
        self.replies.write_text(json.dumps(["not json", _contribution(), bad, bad]), encoding="utf-8")
        config = _command_project(self.root / "project", self.command(), judgments=["contributions"])
        summary = run_summary(config)
        self.assertEqual(summary["status"], "success")
        self.assertEqual(summary["review_checks"]["schema_retries"], 1)
        self.assertEqual(summary["review_checks"]["check_retries"], 0)
        self.assertEqual(summary["review_checks"]["extra_calls"], 1)
        self.assertEqual(summary["model_calls"], {"fresh": 2, "reused": 0})
        notice = next(item for item in summary["notices"] if item["kind"] == "model_retries")
        self.assertEqual(notice["schema_retries"], 1)
        self.assertEqual(notice["stage_id"], "review")
        detail = run_status(config, detail=True)
        self.assertEqual(detail["review_checks"]["schema_retries"], 1)
        self.assertTrue(any(item["kind"] == "model_retries" for item in detail["notices"]))

        self.log.unlink()
        self.replies.write_text(json.dumps([bad, bad]), encoding="utf-8")
        # The replies file is outside the command argv, so wipe the run and start clean.
        shutil.rmtree(self.root / "project" / ".runs")
        summary = run_summary(config)
        self.assertEqual(summary["status"], "success")
        self.assertEqual(summary["review_checks"]["schema_retries"], 0)
        self.assertEqual(summary["review_checks"]["check_retries"], 1)
        self.assertEqual(summary["review_checks"]["extra_calls"], 1)
        self.assertEqual(summary["review_checks"]["rejected_by"], {"contribution_excerpt": 1})
        stage = summary["review_checks"]["stages"][0]
        self.assertEqual(stage["stage_id"], "review")
        self.assertEqual(stage["rejected_by"], {"contribution_excerpt": 1})


class FreshRunByteTests(unittest.TestCase):
    def test_fresh_forecast_stage_files_match_the_pristine_bytes(self) -> None:
        content = _forecast_content(
            ratings=(5, 6, 3),
            probabilities=(
                [0, 0.1, 0.5, 0.3, 0.1, 0],
                [0, 0, 0.2, 0.5, 0.3, 0],
                [0.1, 0.6, 0.3, 0, 0, 0],
            ),
            predicted_mean=5.2,
            rating=3,
        )

        def reply(payload: dict[str, Any], attempt: int) -> bytes:
            del payload, attempt
            return _chat(content)

        with ChatServer(reply) as server, tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            config = _write_project(
                workspace,
                base_url=server.base_url,
                judgments=["holistic"],
                cheap=True,
                holistic_samples=3,
                holistic_mode="forecast",
            )
            config.write_text(
                config.read_text()
                + """
[[stages]]
id = "consensus"
type = "consensus"
depends_on = ["review"]

[[stages]]
id = "rate"
type = "rate"
depends_on = ["consensus"]
[stages.params]
coefficient_set = "apr-fusion-v1"
"""
            )
            manifest = run_pipeline(config)
            run_dir = workspace / ".runs" / manifest.run_id
            found: dict[str, str] = {}
            for path in sorted((run_dir / "stages").rglob("*")):
                if not path.is_file():
                    continue
                relative = path.relative_to(run_dir).as_posix()
                if relative == "stages/review/model/exchanges.json":
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    for row in payload["model_exchanges"]:
                        self.assertEqual(set(row), _FRESH_EXCHANGE_KEYS)
                    continue
                found[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(found, _FRESH_STAGE_SHA256)
            self.assertEqual(server.counts, {"forecast": 3})
            status = run_status(config)
            self.assertEqual(status["model_calls"], {"fresh": 3, "reused": 0})
            self.assertEqual(status["review_checks"]["schema_retries"], 0)
            self.assertEqual(status["review_checks"]["rejected_by"], {})
            self.assertEqual(status["score"]["rank"]["samples_used"], ["forecast-1"])
            self.assertEqual(status["score"]["k_sample_mean"]["samples_used"], ["forecast-1", "forecast-2", "forecast-3"])
            self.assertTrue(any(item["path"].endswith("stages/rate/package.json") for item in status["outputs"]))
