"""Digests of the text a model is shown. Counts and hashes only.

A same-input claim compares the visible manuscript body. Task text, the
system prompt, and the text before and after preprocessing are recorded
separately so a prompt change is not mistaken for a body change. This module
does not read a manuscript file and does not return manuscript text.
"""

from __future__ import annotations

from typing import Any, Sequence

from .hashing import sha256_bytes

VIEW_FIELDS = (
    "before_preprocess",
    "after_preprocess",
    "visible_body",
    "task_text",
    "system_prompt",
)


def text_record(text: str) -> dict[str, Any]:
    """SHA-256 and character count of one string. The string is not stored."""
    return {"sha256": sha256_bytes(text.encode("utf-8")), "chars": len(text)}


def _field_sha(record: dict[str, Any] | None, field: str) -> str | None:
    if not isinstance(record, dict):
        return None
    body = record.get(field)
    if not isinstance(body, dict):
        return None
    digest = body.get("sha256")
    chars = body.get("chars")
    if not isinstance(digest, str) or not isinstance(chars, int) or isinstance(chars, bool):
        return None
    if len(digest) != 64:
        return None
    return digest


def same_input_comparison(
    pairs: Sequence[tuple[dict[str, Any] | None, dict[str, Any] | None]],
) -> dict[str, Any]:
    """Aggregate match rates for already paired views.

    ``same_input_pass`` is true only when every pair has a visible-body digest
    and those digests are identical. A missing view or a one-character body
    change fails the claim. Other fields are reported on their own so a task
    or prompt difference stays separate from the body.
    """
    missing = 0
    matched = 0
    mismatched = 0
    field_matched = {name: 0 for name in VIEW_FIELDS}
    field_compared = {name: 0 for name in VIEW_FIELDS}
    for left, right in pairs:
        left_body = _field_sha(left, "visible_body")
        right_body = _field_sha(right, "visible_body")
        if left_body is None or right_body is None:
            missing += 1
            continue
        if left_body == right_body:
            matched += 1
        else:
            mismatched += 1
        for name in VIEW_FIELDS:
            left_sha = _field_sha(left, name)
            right_sha = _field_sha(right, name)
            if left_sha is None or right_sha is None:
                continue
            field_compared[name] += 1
            if left_sha == right_sha:
                field_matched[name] += 1
    compared = matched + mismatched
    rate = (matched / compared) if compared else None
    return {
        "compared": compared,
        "matched": matched,
        "mismatched": mismatched,
        "missing": missing,
        "match_rate": rate,
        "same_input_pass": missing == 0 and mismatched == 0 and compared > 0,
        "field_match_rates": {
            name: (field_matched[name] / field_compared[name]) if field_compared[name] else None
            for name in VIEW_FIELDS
        },
    }


def compare_views(
    left: Sequence[dict[str, Any]],
    right: Sequence[dict[str, Any]],
    *,
    key: str = "key",
) -> dict[str, Any]:
    """Pair views by ``key`` and return aggregate counts.

    The key is used only to align rows. It is not copied into the result.
    """
    def index(rows: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, dict) or key not in row:
                continue
            found[str(row[key])] = row
        return found

    left_rows = index(left)
    right_rows = index(right)
    names = sorted(set(left_rows) | set(right_rows))
    unpaired = (len(left) - len(left_rows)) + (len(right) - len(right_rows))
    report = same_input_comparison([(left_rows.get(name), right_rows.get(name)) for name in names])
    if unpaired:
        report["missing"] += unpaired
        report["same_input_pass"] = False
    return report
