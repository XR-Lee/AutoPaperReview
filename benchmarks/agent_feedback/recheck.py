"""Blind re-review of actual free-text edits and cosmetic rewrites preserving each defect."""

import argparse
import random
from pathlib import Path

from run import endpoint_kind, read_json, record_failure, review, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edited", required=True, type=Path, help="validation arm directory")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:8000/v1")
    args = parser.parse_args()
    if endpoint_kind(args.url) != "loopback":
        parser.error("this protocol uses a loopback model")
    edits = {
        row["case"]: row["revision"]
        for row in read_json(args.edited / "trials.json")
        if row["version"] == "original" and "revision" in row
    }
    cases = read_json(Path(__file__).with_name("validation.json"))
    trials = [(case, version) for case in cases for version in ("edited", "placebo")]
    random.Random(31415).shuffle(trials)
    args.output.mkdir(parents=True, exist_ok=False)
    results = []
    for case, version in trials:
        row = {"case": case["id"], "version": version}
        try:
            sentence = edits[case["id"]] if version == "edited" else case["placebo"]
            manuscript = (
                f"Synthetic note\n\nContribution\n{sentence}\n\nExperimental record\n{case['record']}\n"
            )
            folder = args.output / f"{case['id']}-{version}"
            folder.mkdir()
            stage = review(folder, manuscript, args.url, args.model)
            feedback = read_json(stage / "revision_feedback.json")
            row.update(
                revision=sentence,
                tasks=len(feedback["tasks"]),
                statuses=[c["status"] for c in feedback["contributions"]],
            )
        except (OSError, ValueError, RuntimeError, LookupError) as exc:
            row["error"] = str(exc)
            record_failure(row, choice=False)
            row["incomplete"] = True
        results.append(row)
        write_json(args.output / "trials.json", results)
        print(row["case"], version, row.get("statuses"), row.get("error", ""), flush=True)
    if any("error" in row for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
