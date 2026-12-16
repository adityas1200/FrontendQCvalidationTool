"""Screens list status — single latest test_results row per scenario (not Dashboard combo overall)."""

from __future__ import annotations

import json
from typing import Any

from rtb_backend.browserless.kpis import (
    configured_kpi_names,
    flatten_stored_side,
    status_from_kpi_maps,
)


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


def _parse_jsonb(val: Any) -> Any:
    if isinstance(val, str):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return None
    return val


def _kpi_derived_status(
    row: dict[str, Any], *, assertion_spec: Any = None
) -> str | None:
    """Same KPI recompute as runs/scenario latest — returns None when no evidence."""
    stored = str(row.get("status") or "pending").lower()
    if stored in ("pass", "fail", "pending"):
        base = stored
    else:
        base = "pending"
    actual = _parse_jsonb(row.get("actual"))
    expected = _parse_jsonb(row.get("expected"))
    if not isinstance(actual, dict) and not isinstance(expected, dict):
        return None
    a = flatten_stored_side(actual if isinstance(actual, dict) else {})
    e = flatten_stored_side(expected if isinstance(expected, dict) else {})
    if not a and not e:
        return None
    spec = assertion_spec if assertion_spec is not None else row.get("assertion_spec")
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError:
            spec = None
    names = configured_kpi_names(spec)
    derived = status_from_kpi_maps(
        a, e, scrape_failed=False, configured_names=names or None
    )
    if derived in ("pass", "fail", "pending"):
        return derived
    return base


def bucket_latest_result(
    row: dict[str, Any] | None, *, assertion_spec: Any = None
) -> str:
    """Pass/fail/pending for Screens ✓/✗ — same KPI derive as brand Run Detail.

    When actual/expected have comparable KPI evidence, prefer derived status so a
    stored ``pending`` (or stale infra code) does not hide a completed match.
    Without KPI evidence, fall back to raw-status classify (empty_extraction → fail).
    """
    if not row:
        return "pending"
    derived = _kpi_derived_status(row, assertion_spec=assertion_spec)
    if derived is not None:
        return derived
    return classify_single_latest_status(row.get("status"))


def rollup_from_latest_map(
    scenarios: list[dict[str, Any]],
    latest_status_by_scenario: dict[str, str | None],
) -> dict[str, dict[str, int]]:
    """scenarios: {id, report_id}; latest_status_by_scenario: scenario_id -> bucketed status."""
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
