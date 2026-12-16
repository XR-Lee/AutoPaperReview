"""Judgment calls through a local CLI instead of an HTTP chat endpoint.

With ``command`` set on an ``execute_review`` stage, ``OpenAICompatibleAdapter``
builds the same chat requests, and this transport hands each one to a local
CLI such as Claude Code or Codex CLI:

- The system prompt goes to a temporary file when the command names
  ``{system_file}``. Otherwise it is placed ahead of the conversation.
- The conversation goes on stdin. A schema retry arrives as one prompt that
  quotes the earlier reply and the validation error. A plain error line
  (quota, rate limit, or ``Error:``) is a transport failure, not a schema retry.
- ``{model}`` in the command is replaced by the stage's ``model``.
- The process runs in an empty temporary directory with the scrubbed
  environment of the CVPR tier command backend: credential variables and
  ``APR_*`` do not pass through.
- The paper-review adapter keeps the historical contract. A zero exit returns
  stdout as written, including a fenced object, a Claude envelope, or ordinary
  stderr, and the adapter recovers the reply. Proposal and leak callers pass
  ``strict=True``: stdout must be exactly one JSON value, and any stderr text
  fails the call before a verdict is read.
- Figure-inspection sentences are replaced in the user message before this
  transport runs. This module still sends text only and still refuses a page image.

Sampling settings (``temperature``, ``response_format``) are not passed on.
APR cannot see where the CLI sends the manuscript, so the session treats a
command as remote egress.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .cvpr_handoff import cli_flags, scrubbed_environ
from .cvpr_json import JsonOutputError, parse_json_output, reject_truncated_output

# The chat request is built as usual. This URL only labels it; nothing opens it.
COMMAND_REQUEST_URL = "http://command.invalid/chat/completions"
_PLACEHOLDERS = ("{system_file}", "{model}")


# Quota is fatal. A rate limit is retried by the model session. Anything else fails once.
_QUOTA_TEXT = re.compile(
    r"(?i)(?:"
    r"\b402\b"
    r"|payment required"
    r"|insufficient[_\s-]?quota"
    r"|quota exceeded"
    r"|exceeded your (?:current )?quota"
    r"|usage balance exhausted"
    r"|credit balance"
    r"|out of credits"
    r"|insufficient credits"
    r"|billing"
    r")"
)
_RATE_TEXT = re.compile(
    r"(?i)(?:"
    r"\b429\b"
    r"|too many requests"
    r"|rate[- ]limit"
    r")"
)
_PLAIN_ERROR_TEXT = re.compile(r"(?i)\A\s*(?:error|fatal|exception)\s*:")


class CommandTransportError(RuntimeError):
    """A command failure. ``kind`` is ``quota``, ``rate_limit``, or ``fail``.

    Quota is not retried. A rate limit is retried by the model session.
    ``fail`` is a single failure, including a plain error line that is not a
    judgment and must not be sent back as a schema retry.
    """

    def __init__(self, message: str, *, kind: str = "fail") -> None:
        super().__init__(message)
        self.kind = kind if kind in {"quota", "rate_limit", "fail"} else "fail"


def transport_failure_kind(text: str) -> str:
    """Classify command output: ``quota``, ``rate_limit``, or ``fail``."""
    if _QUOTA_TEXT.search(text):
        return "quota"
    if _RATE_TEXT.search(text):
        return "rate_limit"
    return "fail"


def plain_reply_failure(text: str) -> tuple[str, str] | None:
    """A stdout body that must not be schema-retried, or None when it is a judgment attempt.

    A JSON object, including a malformed-looking object the model meant as a
    judgment, stays on the schema path. A fenced reply does too. Quota and
    rate-limit text, and a line that is only ``Error:``, ``Fatal:``, or
    ``Exception:``, are transport failures.
    """
    stripped = text.strip()
    if not stripped or stripped.startswith("```"):
        return None
    if stripped.startswith("{"):
        try:
            value = json.loads(stripped)
        except json.JSONDecodeError:
            value = None
        if isinstance(value, dict):
            return None
    kind = transport_failure_kind(stripped)
    if kind == "fail" and _PLAIN_ERROR_TEXT.match(stripped) is None:
        return None
    return kind, stripped[:500]


def command_argv(value: object) -> list[str]:
    """An argv list from a TOML list of strings or a shell-quoted string."""
    if isinstance(value, str):
        argv = shlex.split(value)
    elif isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
        argv = list(value)
    else:
        raise ValueError("command must be a list of strings or one shell-quoted string")
    if not argv or not argv[0].strip():
        raise ValueError("command must name an executable")
    return argv


def command_label(argv: list[str]) -> dict[str, Any]:
    """The executable name and flags for run metadata. Flag values are not recorded."""
    return {"argv0": Path(argv[0]).name, "flags": cli_flags(argv)}


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "text":
                raise CommandTransportError("a command transport sends text only; page images need an HTTP endpoint")
            parts.append(str(part.get("text", "")))
        return "".join(parts)
    raise CommandTransportError("chat message content must be text")


def flatten_messages(messages: list[dict[str, Any]]) -> tuple[str, str]:
    """The system prompt and one stdin prompt for a chat conversation."""
    system = "\n\n".join(_content_text(item.get("content")) for item in messages if item.get("role") == "system")
    turns = [item for item in messages if item.get("role") != "system"]
    if not turns:
        raise CommandTransportError("chat request has no user message")
    if len(turns) == 1:
        return system, _content_text(turns[0].get("content"))
    blocks = []
    for item in turns:
        label = "Your earlier reply" if item.get("role") == "assistant" else "Request"
        blocks.append(f"=== {label} ===\n{_content_text(item.get('content'))}")
    blocks.append("=== Answer the last request. ===")
    return system, "\n\n".join(blocks)


def reply_text(stdout: str) -> tuple[str, dict[str, Any]]:
    """The model reply in CLI stdout, and usage notes from a Claude Code JSON envelope."""
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        return stdout, {}
    envelope = (
        isinstance(payload, dict)
        and payload.get("type") == "result"
        and isinstance(payload.get("result"), str)
    )
    if not envelope:
        return stdout, {}
    if payload.get("is_error"):
        message = str(payload.get("result"))[:300]
        raise CommandTransportError(
            "command reported an error: " + message,
            kind=transport_failure_kind(message),
        )
    if payload.get("stop_reason") == "max_tokens":
        raise CommandTransportError("command reply stopped at max_tokens")
    notes: dict[str, Any] = {}
    usage = payload.get("usage")
    if isinstance(usage, dict):
        prompt = sum(
            int(usage.get(key) or 0)
            for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        )
        completion = int(usage.get("output_tokens") or 0)
        notes["usage"] = {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        }
    if isinstance(payload.get("total_cost_usd"), (int, float)):
        notes["cost_usd"] = float(payload["total_cost_usd"])
    return str(payload["result"]), notes


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("reply is not a JSON object")
    return value


def recover_json(text: str) -> str:
    """One JSON object from the reply, compact. The text unchanged when none can be recovered."""
    try:
        value = parse_json_output(text, _object)
    except JsonOutputError:
        return text
    return json.dumps(value, ensure_ascii=False)


def recover_restarted_object(text: str) -> str:
    """Recover a final answer when a malformed intervening copy hid its opening brace."""
    answer = text.strip()
    if not answer.startswith("{") or not answer.endswith("}"):
        return text
    decoder = json.JSONDecoder()
    try:
        first, end = decoder.raw_decode(answer)
    except json.JSONDecodeError:
        return text
    tail = answer[end:].lstrip()
    if not tail.startswith("{"):
        return text
    try:
        decoder.raw_decode(tail)
    except json.JSONDecodeError as exc:
        # A restart can land at a missing comma, or its opening quote can
        # terminate a string in the abandoned object. Try just that boundary.
        if exc.msg != "Expecting ',' delimiter" or exc.pos == len(tail):
            return text
        start = tail.rfind("{", 0, exc.pos + 1)
        if start <= 0 or tail[start + 1 : exc.pos].strip() not in ("", '"'):
            return text
    else:
        return text
    candidate = tail[start:]
    try:
        final = json.loads(candidate)
        if final.keys() != first.keys():
            return text
        reject_truncated_output(answer)
        reject_truncated_output(candidate)
    except (json.JSONDecodeError, JsonOutputError):
        return text
    return candidate


def _require_json_stdout(stdout: str) -> None:
    """Accept exactly one JSON value. Do not recover a verdict from prose."""
    text = stdout.strip().lstrip("\ufeff")
    if not text:
        raise CommandTransportError("command wrote nothing to stdout")
    try:
        decoder = json.JSONDecoder()
        _value, end = decoder.raw_decode(text)
    except json.JSONDecodeError as exc:
        raise CommandTransportError("command stdout is not JSON") from exc
    if text[end:].strip():
        raise CommandTransportError("command stdout is not JSON")


def run_command(
    argv: list[str],
    *,
    system: str,
    prompt: str,
    model: str,
    timeout: float,
    strict: bool = False,
) -> tuple[str, float]:
    """Run one call. Returns stdout and the latency in seconds.

    The paper-review adapter keeps the historical contract: a zero exit returns
    stdout as written, and the adapter unwraps an envelope or a fenced object.
    Proposal and leak callers pass ``strict`` so any stderr text, or stdout that
    is not exactly one JSON value, fails before a verdict is read.
    """
    work = Path(tempfile.mkdtemp(prefix="apr-command-"))
    holder = Path(tempfile.mkdtemp(prefix="apr-command-system-"))
    try:
        stdin_text = prompt
        values = {"{model}": model, "{system_file}": ""}
        if any("{system_file}" in arg for arg in argv):
            system_path = holder / "system.txt"
            system_path.write_text(system, encoding="utf-8")
            values["{system_file}"] = str(system_path)
        elif system:
            stdin_text = f"{system}\n\n{prompt}"
        rendered = []
        for arg in argv:
            for key in _PLACEHOLDERS:
                arg = arg.replace(key, values[key])
            rendered.append(arg)
        started = time.perf_counter()
        try:
            completed = subprocess.run(
                rendered,
                input=stdin_text.encode("utf-8"),
                capture_output=True,
                cwd=work,
                env=scrubbed_environ(work),
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CommandTransportError(f"command timed out after {timeout:g} seconds") from exc
        except OSError as exc:
            raise CommandTransportError(f"command failed to start: {exc}") from exc
        latency = round(time.perf_counter() - started, 3)
        # Paper review keeps replacement characters. Proposal calls reject bad bytes.
        if strict:
            try:
                stdout = completed.stdout.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise CommandTransportError("command stdout is not valid utf-8") from exc
        else:
            stdout = completed.stdout.decode("utf-8", errors="replace")
        stderr = completed.stderr.decode("utf-8", errors="replace")
        if completed.returncode != 0:
            detail = (stderr or stdout).strip()[:500]
            raise CommandTransportError(
                f"command exited {completed.returncode}: {detail}",
                kind=transport_failure_kind(detail),
            )
        if not stdout.strip():
            raise CommandTransportError("command wrote nothing to stdout")
        if strict:
            if stderr.strip():
                raise CommandTransportError("command wrote to stderr")
            _require_json_stdout(stdout)
        return stdout, latency
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(holder, ignore_errors=True)


def make_command_transport(argv: list[str], *, model: str) -> Callable[[urllib.request.Request, float], bytes]:
    """A ``Transport`` that answers each chat request by running ``argv``."""
    argv = command_argv(argv)

    def transport(request: urllib.request.Request, timeout: float) -> bytes:
        body = json.loads(bytes(request.data or b"").decode("utf-8"))
        system, prompt = flatten_messages(list(body.get("messages") or []))
        stdout, latency = run_command(argv, system=system, prompt=prompt, model=model, timeout=timeout)
        text, notes = reply_text(stdout)
        failure = plain_reply_failure(text)
        if failure is not None:
            kind, snippet = failure
            raise CommandTransportError(
                f"command reply is an error, not a judgment: {snippet}",
                kind=kind,
            )
        envelope: dict[str, Any] = {
            "object": "chat.completion",
            "model": body.get("model") or model,
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": recover_json(text)}, "finish_reason": "stop"}
            ],
            "apr_command": {**command_label(argv), "latency_seconds": latency},
        }
        if "usage" in notes:
            envelope["usage"] = notes["usage"]
        if "cost_usd" in notes:
            envelope["apr_command"]["cost_usd"] = notes["cost_usd"]
        return json.dumps(envelope, ensure_ascii=False).encode("utf-8")

    return transport
