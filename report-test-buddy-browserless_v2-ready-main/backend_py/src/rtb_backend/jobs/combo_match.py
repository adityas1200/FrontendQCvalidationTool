"""Port of supabase/functions/_shared/combination-identity.ts matchCombination (K1)."""

from __future__ import annotations

import json
import re
from typing import Any


def _normal(value: Any) -> str:
    return " ".join(str(value or "").strip().split()).lower()


_SEP_RE = re.compile(r"\s*[/|]\s*")


def normal_combo_label(value: Any) -> str:
    """``_normal`` plus separator collapse: "/", " / ", " | " (any spacing) → "/".

    "AA - East  / Total", "AA - East/Total" and "AA - East | Total" all compare equal.
    Python-only helper for the orchestrator's combo pick (not in Deno).
    """
    return _SEP_RE.sub("/", _normal(value))


def _filter_text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        return _normal(value)
    for key in ("observed", "verified", "actual", "selected", "value"):
        v = value.get(key)
        if isinstance(v, str) and v.strip():
            return _normal(v)
    return None


def filter_signature(filters: Any) -> str | None:
    if not isinstance(filters, dict):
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
    for path in (
        row.get("combo_id"),
        row.get("combination_id"),
        actual.get("combo_id"),
        expected.get("combo_id"),
    ):
        if path is not None:
            return str(path)
    return None


def row_filters(row: dict[str, Any]) -> Any:
    actual = row.get("actual") if isinstance(row.get("actual"), dict) else {}
    expected = row.get("expected") if isinstance(row.get("expected"), dict) else {}
    return (
        actual.get("requested_filters")
        or actual.get("filters_applied")
        or expected.get("requested_filters")
        or row.get("filters")
    )


def _label_of(row: dict[str, Any]) -> str:
    actual = row.get("actual") if isinstance(row.get("actual"), dict) else {}
    expected = row.get("expected") if isinstance(row.get("expected"), dict) else {}
    return _normal(actual.get("filter") or expected.get("filter") or actual.get("combo"))


def _labels_for(c: dict[str, Any]) -> list[str]:
    out = [_normal(c.get("label"))]
    filters = c.get("filters") if isinstance(c.get("filters"), dict) else {}
    if filters:
        out.append(_normal(" / ".join(str(v) for v in filters.values())))
    return [x for x in out if x]


def match_combination(
    combos: list[dict[str, Any]],
    combo: dict[str, Any],
    rows: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Return matching stored row or None (parity with TS matchCombination)."""
    signature = filter_signature(combo.get("filters"))

    def compatible(row: dict[str, Any]) -> bool:
        executed = filter_signature(row_filters(row))
        return signature is None or executed is None or signature == executed

    # created_at DESC, then id ASC (TS localeCompare)
    ordered = sorted(
        rows,
        key=lambda r: (str(r.get("created_at") or ""), str(r.get("id") or "")),
        reverse=True,
    )

    cid = combo.get("id")
    id_rows = [r for r in ordered if combination_id(r) == str(cid) and cid is not None]
    if id_rows:
        return id_rows[0] if compatible(id_rows[0]) else None

    legacy = [r for r in ordered if combination_id(r) is None]

    def is_unidentified(row: dict[str, Any]) -> bool:
        if combination_id(row) is not None or filter_signature(row_filters(row)) is not None:
            return False
        label = _label_of(row)
        if not label:
            return True
        return len([c for c in combos if label in _labels_for(c)]) != 1

    def accept(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if not row:
            return None
        for other in ordered:
            if (
                is_unidentified(other)
                and str(other.get("created_at") or "") > str(row.get("created_at") or "")
            ):
                return None
        return row

    if signature is not None and signature != "[]":
        if len([c for c in combos if filter_signature(c.get("filters")) == signature]) != 1:
            return None
        matches = [r for r in legacy if filter_signature(row_filters(r)) == signature]
        if matches:
            labels = [
                lab
                for lab in _labels_for(combo)
                if len([c for c in combos if lab in _labels_for(c)]) == 1
            ]
            latest = next(
                (r for r in legacy if r in matches or _label_of(r) in labels),
                None,
            )
            return accept(latest) if latest and compatible(latest) else None

    label = _normal(combo.get("label"))
    if not label or len([c for c in combos if _normal(c.get("label")) == label]) != 1:
        return None
    matches = [r for r in legacy if _label_of(r) == label]
    return accept(matches[0]) if matches and compatible(matches[0]) else None
