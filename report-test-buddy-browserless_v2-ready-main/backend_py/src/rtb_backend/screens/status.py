"""Screens list status — single latest test_results row per scenario (not Dashboard combo overall)."""

from __future__ import annotations

from typing import Any


def classify_single_latest_status(status: str | None) -> str:
    """Port of Reports.tsx statusMap bucketing (pass / fail / pending)."""
    st = str(status or "").lower()
    if st == "pass":
        return "pass"
    if st in (
        "fail",
        "partial_extraction",
        "auth_failure",
        "browserless_timeout",
        "cancelled",
        "empty_extraction",
        "error",
        "failed",
    ):
        return "fail"
    # pending, empty, or unknown non-terminal → pending
    return "pending"


def rollup_from_latest_map(
    scenarios: list[dict[str, Any]],
    latest_status_by_scenario: dict[str, str | None],
) -> dict[str, dict[str, int]]:
    """scenarios: {id, report_id}; latest_status_by_scenario: scenario_id -> raw status."""
    out: dict[str, dict[str, int]] = {}
    for s in scenarios:
        rid = str(s.get("report_id") or "")
        if not rid:
            continue
        cur = out.setdefault(rid, {"pass": 0, "fail": 0, "pending": 0, "total": 0})
        cur["total"] += 1
        bucket = classify_single_latest_status(
            latest_status_by_scenario.get(str(s["id"]))
        )
        cur[bucket] += 1
    return out
