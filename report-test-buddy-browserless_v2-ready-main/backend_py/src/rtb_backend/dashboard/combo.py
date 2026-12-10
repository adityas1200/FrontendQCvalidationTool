"""Parity ports of src/lib/latestTestResults.ts + combination-identity.ts helpers."""

from __future__ import annotations

import json
import re
from functools import cmp_to_key
from typing import Any


def _normal(value: Any) -> str:
    return re.sub(r"\s+", " ", str("" if value is None else value)).strip().lower()


def _filter_text(value: Any) -> str | None:
    if value is None or not isinstance(value, dict):
        if isinstance(value, list):
            return None
        return _normal(value)
    for key in ("observed", "verified", "actual", "selected", "value"):
        v = value.get(key)
        if isinstance(v, str) and v.strip():
            return _normal(v)
    return None


def filter_signature(filters: Any) -> str | None:
    # JS: empty object {} is truthy → JSON.stringify([]) === "[]"
    if filters is None or not isinstance(filters, dict) or isinstance(filters, list):
        return None
    entries: list[tuple[str, str]] = []
    for key, value in filters.items():
        text = _filter_text(value)
        if text is None:
            return None
        entries.append((_normal(key), text))
    entries.sort(key=lambda x: x[0])
    return json.dumps(entries, separators=(",", ":"))


def combination_id(row: dict[str, Any]) -> str | None:
    actual = row.get("actual") if isinstance(row.get("actual"), dict) else {}
    expected = row.get("expected") if isinstance(row.get("expected"), dict) else {}
    cid = (
        row.get("combo_id")
        or row.get("combination_id")
        or actual.get("combo_id")
        or expected.get("combo_id")
    )
    return None if cid is None else str(cid)


def row_filters(row: dict[str, Any]) -> Any:
    actual = row.get("actual") if isinstance(row.get("actual"), dict) else {}
    expected = row.get("expected") if isinstance(row.get("expected"), dict) else {}
    return (
        actual.get("requested_filters")
        or actual.get("filters_applied")
        or expected.get("requested_filters")
        or row.get("filters")
    )


def combo_key(row: dict[str, Any]) -> str:
    """Exact port of latestTestResults.ts `comboKey`."""
    cid = combination_id(row)
    signature = filter_signature(row_filters(row))
    if cid:
        return f"id:{cid}"
    if signature and signature != "[]":
        return f"filters:{signature}"
    actual = row.get("actual") if isinstance(row.get("actual"), dict) else {}
    expected = row.get("expected") if isinstance(row.get("expected"), dict) else {}
    v = actual.get("filter")
    if v is None:
        v = expected.get("filter")
    if v is None:
        v = actual.get("combo")
    if v is None:
        v = expected.get("combo")
    s = str("" if v is None else v).strip()
    return s.lower() if s else "__single__"


def distinct_latest_per_combo(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """
    DISTINCT ON (scenario_id, combo_key) … ORDER BY created_at DESC, id ASC
    using the exact comboKey from latestTestResults.ts (applied in Python so
    filterSignature parity is preserved; SQL cannot express that helper safely).
    Input rows must be newest-first (created_at DESC, id ASC).
    """
    by_scenario: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        sid = str(r.get("scenario_id") or "")
        if not sid:
            continue
        by_scenario.setdefault(sid, []).append(r)

    out: dict[str, list[dict[str, Any]]] = {}
    for sid, list_rows in by_scenario.items():
        newest: dict[str, dict[str, Any]] = {}
        for r in list_rows:
            key = combo_key(r)
            if key not in newest:
                newest[key] = r
        out[sid] = list(newest.values())
    return out


def derive_stored_result_status(
    *,
    actual: Any,
    expected: Any,
    diff: Any = None,
    fallback_status: str | None = None,
) -> str:
    def first_payload_error(side: Any) -> str:
        if not side or not isinstance(side, dict):
            return ""
        e = side.get("error")
        if isinstance(e, str) and e.strip():
            if re.match(r"^filter verification failed$", e.strip(), re.I):
                return ""
            if re.match(r"^reference filter verification failed$", e.strip(), re.I):
                return ""
            return e.strip()
        return ""

    if first_payload_error(actual) or first_payload_error(expected):
        return "fail"
    fb = (fallback_status or "pending").lower()
    if fb in ("pass", "fail", "pending"):
        return fb
    return "pending"


def _sort_newest_first(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def cmp(a: dict[str, Any], b: dict[str, Any]) -> int:
        ca, cb = str(a.get("created_at") or ""), str(b.get("created_at") or "")
        if ca != cb:
            return 1 if ca < cb else -1
        ia, ib = str(a.get("id") or ""), str(b.get("id") or "")
        if ia < ib:
            return -1
        if ia > ib:
            return 1
        return 0

    return sorted(list(rows), key=cmp_to_key(cmp))


def pair_combos_with_results(
    combos: list[dict[str, Any]], results: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if not combos:
        return [{"label": None, "result": r} for r in (results or [])]
    out = []
    for idx, combo in enumerate(combos):
        result = match_combination(combos, combo, results or [])
        out.append(
            {
                "label": combo.get("label") or f"Filter #{idx + 1}",
                "comboId": combo.get("id"),
                "result": result,
            }
        )
    return out


def match_combination(
    combos: list[dict[str, Any]], combo: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any] | None:
    signature = filter_signature(combo.get("filters"))

    def compatible(row: dict[str, Any]) -> bool:
        executed = filter_signature(row_filters(row))
        return signature is None or executed is None or signature == executed

    ordered = _sort_newest_first(rows)
    combo_id = combo.get("id")
    id_rows = [
        row
        for row in ordered
        if combination_id(row) == str(combo_id) and combo_id is not None
    ]
    if id_rows:
        return id_rows[0] if compatible(id_rows[0]) else None

    legacy = [row for row in ordered if combination_id(row) is None]

    def label_of(row: dict[str, Any]) -> str:
        actual = row.get("actual") if isinstance(row.get("actual"), dict) else {}
        expected = row.get("expected") if isinstance(row.get("expected"), dict) else {}
        return _normal(actual.get("filter") or expected.get("filter") or actual.get("combo"))

    if signature is not None and signature != "[]":
        if sum(1 for c in combos if filter_signature(c.get("filters")) == signature) != 1:
            return None
        matches = [row for row in legacy if filter_signature(row_filters(row)) == signature]
        if matches:
            return matches[0] if compatible(matches[0]) else None

    label = _normal(combo.get("label"))
    if not label or sum(1 for c in combos if _normal(c.get("label")) == label) != 1:
        return None
    matches = [row for row in legacy if label_of(row) == label]
    return matches[0] if matches and compatible(matches[0]) else None


def overall_status_from_combo_pairs(
    pairs: list[dict[str, Any]] | None,
    fallback: str = "pending",
) -> str:
    statuses: list[str] = []
    for pair in pairs or []:
        result = pair.get("result") if pair else None
        if result:
            statuses.append(
                derive_stored_result_status(
                    actual=result.get("actual"),
                    expected=result.get("expected"),
                    diff=result.get("diff"),
                    fallback_status=result.get("status"),
                )
            )
        else:
            statuses.append("pending")
    if any(s == "fail" for s in statuses):
        return "fail"
    if any(s == "pending" for s in statuses):
        return "pending"
    if statuses and all(s == "pass" for s in statuses):
        return "pass"
    return fallback if fallback in ("pass", "fail") else "pending"


def scenario_overall_status(
    results: list[dict[str, Any]],
    combos: list[dict[str, Any]],
) -> str:
    pairs = pair_combos_with_results(combos, results)
    fallback = (results[0].get("status") if results else None) or "pending"
    return overall_status_from_combo_pairs(pairs, str(fallback))
