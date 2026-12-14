"""Paired, local-model pilot. Point PYTHONPATH at each checkout's src to compare."""

import argparse
import json
import os
import random
import urllib.request
from importlib.resources import files
from pathlib import Path

from autopaperreview.model_exec import endpoint_kind
from autopaperreview.pipeline import run_pipeline


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def review(folder, manuscript, url, model):
    (folder / "manuscript.txt").write_text(manuscript, encoding="utf-8")
    prompt = (
        files("autopaperreview").joinpath("prompts", "contribution_audit_v1.md").read_text(encoding="utf-8")
    )
    (folder / "prompt.md").write_text(prompt, encoding="utf-8")
    config = folder / "review.toml"
    config.write_text(
        f"""schema_version = 1
[project]
id = "synthetic-feedback"
title = "Synthetic feedback experiment"
source = "manuscript.txt"
run_root = ".runs"
default_language = "en"
network_policy = "deny"
[[routes]]
id = "M7"
name = "Contribution audit"
kind = "prompt"
prompt = "prompt.md"
prompt_version = "1"
[[stages]]
id = "ingest"
type = "ingest"
[[stages]]
id = "packets"
type = "prompt_packet"
depends_on = ["ingest"]
[stages.params]
include_source_text = true
[[stages]]
id = "review"
type = "execute_review"
depends_on = ["packets"]
[stages.params]
adapter = "autopaperreview.model_exec:OpenAICompatibleAdapter"
base_url = {json.dumps(url)}
model = {json.dumps(model)}
judgments = ["contributions"]
[[stages]]
id = "consensus"
type = "consensus"
depends_on = ["review"]
[[stages]]
id = "report"
type = "report"
depends_on = ["consensus"]
""",
        encoding="utf-8",
    )
    manifest = run_pipeline(config)
    stage = folder / ".runs" / manifest.run_id / "stages" / "report"
    return stage


def edit(manuscript, feedback, options, url, model):
    inputs = {"manuscript": manuscript, "review_issues": feedback}
    if options:
        instruction = "Choose the smallest offered edit that makes the claim accurate. Return JSON with only an integer choice (the zero-based option index)."
        inputs["options"] = list(enumerate(options))
    else:
        instruction = "Return JSON with only revision, the complete replacement sentence. Use only facts in the record. If the claim is already accurate, copy it verbatim."
    messages = [
        {
            "role": "system",
            "content": "You edit a single contribution sentence. Use the supplied experiment record and reviewer feedback. Preserve a correct claim. "
            + instruction,
        },
        {"role": "user", "content": json.dumps(inputs)},
    ]
    body = {
        "model": model,
        "temperature": 0,
        "messages": messages,
        "response_format": {"type": "json_object"},
    }
    headers = {"Content-Type": "application/json"}
    if os.environ.get("APR_MODEL_API_KEY"):
        headers["Authorization"] = "Bearer " + os.environ["APR_MODEL_API_KEY"]
    req = urllib.request.Request(
        url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(), headers=headers
    )
    with urllib.request.urlopen(req, timeout=180) as response:
        content = json.load(response)["choices"][0]["message"]["content"]
    if not options:
        revision = json.loads(content)["revision"]
        if not isinstance(revision, str) or not revision.strip():
            raise ValueError("editor returned an empty revision")
        return revision
    choice = json.loads(content)["choice"]
    if type(choice) is not int or choice not in range(len(options)):
        raise ValueError(f"invalid edit choice {choice!r}")
    return options[choice]


def record_failure(row: dict, *, choice: bool) -> None:
    """An evaluation error is not a wrong answer and leaves the accuracy denominator."""
    row["counts_in_denominator"] = False
    row["eval_error"] = True
    row["terminal"] = "eval_error"
    if choice:
        row.pop("correct", None)
    else:
        row.pop("grade", None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000/v1")
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", required=True, type=Path, help="new directory for this arm")
    parser.add_argument(
        "--dispatch",
        action="store_true",
        help="read APR's revision packet; skip editing explicitly supported claims",
    )
    parser.add_argument("--no-review", action="store_true", help="paper-only editor control")
    parser.add_argument(
        "--validation", action="store_true", help="use unseen scientific cases with free-text edits"
    )
    args = parser.parse_args()
    if args.dispatch and args.no_review:
        parser.error("--dispatch requires a reviewer")
    if endpoint_kind(args.url) != "loopback":
        parser.error("this protocol uses a loopback model")
    args.output.mkdir(parents=True, exist_ok=False)
    cases = read_json(Path(__file__).with_name("validation.json" if args.validation else "cases.json"))
    trials = [(case, version) for case in cases for version in ("original", "corrected")]
    random.Random(2718).shuffle(trials)
    write_json(args.output / "protocol.json", vars(args) | {"output": str(args.output), "order_seed": 2718})
    rows = []
    for case, version in trials:
        sentence = case[version]
        manuscript = f"Synthetic note\n\nContribution\n{sentence}\n\nExperimental record\n{case['record']}\n"
        options = []
        if not args.validation:
            alternative = case["corrected" if version == "original" else "original"]
            options = ["Keep the sentence unchanged.", alternative, *case["distractors"]]
            random.Random(case["id"] + version).shuffle(options)
        folder = args.output / (case["id"] + "-" + version)
        folder.mkdir()
        row = {"case": case["id"], "version": version}
        try:
            stage = None if args.no_review else review(folder, manuscript, args.url, args.model)
            issues = read_json(stage / "review_package.json")["issues"] if stage else []
            feedback = [
                {
                    k: issue[k]["primary"]
                    for k in ("title", "evidence", "impact", "required_action", "completion_check")
                    if issue.get(k)
                }
                for issue in issues
            ]
            row.update(issue_count=len(issues), feedback=feedback)
            skip_edit = False
            if args.dispatch:
                packet = read_json(stage / "revision_feedback.json")
                # Every trial declares exactly one contribution. An empty or incomplete review cannot clear it.
                statuses = [c["status"] for c in packet["contributions"]]
                skip_edit = statuses == ["no_revision_requested"] and not packet["tasks"]
                if not packet["tasks"] and not skip_edit:
                    raise ValueError("review abstained or did not cover the target")
                feedback = packet["tasks"]
            row["editor_called"] = not skip_edit
            reply = (
                "Keep the sentence unchanged."
                if skip_edit
                else edit(manuscript, feedback, options, args.url, args.model)
            )
            revision = sentence if reply == "Keep the sentence unchanged." else reply
            row.update(revision=revision, changed=revision != sentence)
            if options:
                row.update(
                    options=options, choice=options.index(reply), correct=revision == case["corrected"]
                )
        except (OSError, ValueError, RuntimeError, LookupError) as exc:
            row["error"] = str(exc)
            record_failure(row, choice=bool(options))
        rows.append(row)
        write_json(args.output / "trials.json", rows)
        print(
            case["id"], version, row.get("issue_count"), row.get("correct"), row.get("error", ""), flush=True
        )

    if any("error" in row for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
