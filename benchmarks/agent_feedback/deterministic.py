"""Exercise the default init/run workflow on synthetic method and reporting statements."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from autopaperreview.cli import write_project
from autopaperreview.pipeline import run_pipeline

# Expected issue IDs concern only the two supported screening rules.
CASES = [
    ("grouped", "Frames from one sample were randomly divided at image level.", ["I001"]),
    ("split", "We used a random image-level split for frames of the same specimen.", ["I001"]),
    ("explicit-uncertainty", "Observed accuracy was 87%. No confidence interval was reported.", ["I002"]),
    (
        "two-findings",
        "Images from one specimen were randomly divided at image level. Accuracy was 95%. We did not report confidence intervals.",
        ["I001", "I002"],
    ),
    (
        "unit-of-analysis",
        "We computed image-level accuracy after assigning whole specimens to disjoint partitions.",
        [],
    ),
    (
        "negation",
        "We did not use a random image-level split for frames from one specimen. Whole specimens were held out.",
        [],
    ),
    ("future", "A future comparison could use a random image-level split for frames from one specimen.", []),
    ("unrelated-percent", "A blue dye covered 95% of the stencil by construction.", []),
    (
        "interval-given",
        "Accuracy was estimated on disjoint groups. The 95% confidence interval was 0.81 to 0.89.",
        [],
    ),
    ("theorem", "The proof enumerates every path on a graph with four edges.", []),
]


def comparison_failed(rows) -> bool:
    """True when a case's issues or its literal quotes do not match the fixture."""
    return any(
        row["expected"] != row["actual"] or row["literal_quotes"] != len(row["actual"])
        for row in rows
    )


def main():
    rows = []
    with TemporaryDirectory() as tmp:
        for key, body, expected in CASES:
            project = Path(tmp) / key
            write_project(project, project_id=key, title="Synthetic method note")
            manuscript = f"Synthetic method note\n\nMethods\n{body}\n"
            (project / "manuscript.txt").write_text(manuscript, encoding="utf-8")
            manifest = run_pipeline(project / "review.toml")
            path = project / ".runs" / manifest.run_id / "stages/report/review_package.json"
            issues = json.loads(path.read_text(encoding="utf-8"))["issues"]
            rows.append(
                {
                    "id": key,
                    "expected": expected,
                    "actual": [issue["id"] for issue in issues],
                    "literal_quotes": sum(issue["first_read"]["quote"] in manuscript for issue in issues),
                }
            )
    print(json.dumps(rows, indent=2))
    if comparison_failed(rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
