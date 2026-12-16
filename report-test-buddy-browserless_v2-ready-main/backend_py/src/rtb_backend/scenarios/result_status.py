"""Pure KPI/result status derivation — no service, route, or Session imports.

Leaf module so runs.service and screens.service can derive status without
pulling scenarios.results_service → scenarios.service → screens.writes
(circular import at API startup).
"""

from __future__ import annotations

import json
import re
from typing import Any

from rtb_backend.browserless.kpis import (
    configured_kpi_names,
    flatten_stored_side,
    status_from_kpi_maps,
)

_FILTER_VERIFICATION_ONLY = re.compile(
    r"^(reference )?filter verification failed$",
    re.I,
)


def _parse_jsonb(val: Any) -> Any:
    if isinstance(val, str):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return None
    return val


def _first_payload_error(side: Any) -> str:
    """Match FE kpi-values.firstPayloadError — real payload errors fail the case."""
    if not side or not isinstance(side, dict):
        return ""
    err = side.get("error")
    if isinstance(err, str) and err.strip():
        if _FILTER_VERIFICATION_ONLY.match(err.strip()):
            return ""
        return err.strip()
    message = side.get("message")
    if isinstance(message, str) and message.strip():
        values = side.get("values")
        has_values = isinstance(values, dict) and bool(values)
        if not has_values:
            return message.strip()
    return ""


def _derived_result_status(row: Any, *, assertion_spec: Any = None) -> str:
    """Recompute pass/fail from stored payloads so history matches Runs/Latest.

    When ``assertion_spec`` (or ``row['assertion_spec']``) has configured KPIs,
    only those names are compared — same as FE Run Detail deriveStoredResultStatus.

    Payload errors (login_blocked, browserless_http_*, …) count as fail, matching
    FE deriveStoredResultStatus — otherwise Runs list Checks stay pending while
    Run Detail shows fail.
    """
    stored = str(row.get("status") or "pending").lower()
    if stored in ("pass", "fail", "pending"):
        base = stored
    else:
        base = "pending"
    actual = _parse_jsonb(row.get("actual"))
    expected = _parse_jsonb(row.get("expected"))
    if not isinstance(actual, dict) and not isinstance(expected, dict):
        return base
    # FE: payloadError → fallbackStatus = "fail" before KPI compare.
    if _first_payload_error(actual) or _first_payload_error(expected):
        return "fail"
    a = flatten_stored_side(actual if isinstance(actual, dict) else {})
    e = flatten_stored_side(expected if isinstance(expected, dict) else {})
    if not a and not e:
        return base
    spec = assertion_spec if assertion_spec is not None else row.get("assertion_spec")
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError:
            spec = None
    names = configured_kpi_names(spec)
    return status_from_kpi_maps(
        a,
        e,
        scrape_failed=False,
        configured_names=names or None,
    )
