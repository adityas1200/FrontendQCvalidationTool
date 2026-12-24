"""Configured-KPI projection, kpi_not_found errors and orphan-sweep skip (fakes only).

No DB, no network, no Docker: pure functions plus a fake Session for the sweep.
Brand run cbc11da1: reference_match rows stayed pending because the configured
KPI "Performance Trend Grid Data" / "Segment Summary Graph" did not match the
script's "Performance Trend" / "Segment Summary" keys.
"""

from __future__ import annotations

from typing import Any

import pytest

from rtb_backend.jobs import finalize as finalize_mod
from rtb_backend.jobs.finalize import (
    TERMINAL_RUN_STATUSES,
    is_sweepable,
    sweep_orphan_running_runs,
)
from rtb_backend.jobs.orchestrate_exec import apply_kpi_not_found
from rtb_backend.orchestrate.warehouse_parity import (
    MISSING,
    kpi_not_found_error,
    kpi_returned_keys,
    lookup_configured_kpi_value,
    map_sql_to_expected,
    project_actual_for_comparison,
    project_expected_for_comparison,
    resolve_configured_kpi,
)
from rtb_backend.scenarios.result_status import _derived_result_status

TABLE = {"columns": ["Segment", "Sales"], "rows": [["A", "10"], ["B", "20"]]}
TREND = {"columns": ["Week", "Value"], "rows": [["W1", "5"], ["W2", "7"]]}


# --- projection: exact / normalized / suffix / ambiguous / missing ----------------


def test_exact_match_short_name_unchanged():
    """Scenarios already renamed to the short name resolve exactly as before."""
    scraped = {"Segment Summary": TABLE}
    missing: list[str] = []
    out = project_actual_for_comparison(
        comparison_labels=["Segment Summary"], scraped=scraped, aliases={}, missing_out=missing
    )
    assert out == {"Segment Summary": TABLE}
    assert missing == []
    # Same value the pre-change lookup returns; no suffix key involved.
    value, suffix_key = resolve_configured_kpi(scraped, "Segment Summary", {})
    assert value == lookup_configured_kpi_value(scraped, "Segment Summary", {}) == TABLE
    assert suffix_key is None
    # Reference expected side projects to the same configured key.
    assert project_expected_for_comparison(
        comparison_labels=["Segment Summary"], expected=scraped, aliases={}
    ) == scraped


def test_case_and_space_insensitive_match_is_existing_behaviour():
    value, suffix_key = resolve_configured_kpi({"segment  SUMMARY": TABLE}, "Segment Summary", {})
    assert value == TABLE
    assert suffix_key is None


@pytest.mark.parametrize(
    "label, key, val",
    [
        ("Segment Summary Graph", "Segment Summary", TABLE),
        ("Performance Trend Grid Data", "Performance Trend", TREND),
        ("Regional Sales Table", "Regional Sales", TABLE),
        ("Segment Summary graph", "segment summary", TABLE),
    ],
)
def test_single_candidate_suffix_match(label, key, val):
    scraped = {key: val, "Other KPI": 3}
    missing: list[str] = []
    out = project_actual_for_comparison(
        comparison_labels=[label], scraped=scraped, aliases={}, missing_out=missing
    )
    assert out[label] == val
    assert missing == []
    assert resolve_configured_kpi(scraped, label, {})[1] == key


def test_two_suffix_candidates_is_not_a_match():
    scraped = {"Segment Summary": TABLE, "segment_summary": TREND}
    value, suffix_key = resolve_configured_kpi(scraped, "Segment Summary Graph", {})
    assert value is MISSING and suffix_key is None
    missing: list[str] = []
    out = project_actual_for_comparison(
        comparison_labels=["Segment Summary Graph"], scraped=scraped, aliases={},
        missing_out=missing,
    )
    assert out == {"Segment Summary Graph": None}
    assert missing == ["Segment Summary Graph"]


def test_no_fuzzy_matching_beyond_suffix():
    # Prefix/substring keys must not match; only the exact stripped name may.
    for scraped in ({"Segment Summary Total": TABLE}, {"Segment": TABLE}, {"Summary": TABLE}):
        assert resolve_configured_kpi(scraped, "Segment Summary Graph", {})[0] is MISSING
    # A label without one of the suffixes never uses the fallback.
    assert resolve_configured_kpi({"Segment": TABLE}, "Segment Summary", {})[0] is MISSING


def test_missing_out_only_for_configured_labels():
    missing: list[str] = []
    # No configured labels → falls back to the scraped keys; nothing is "missing".
    project_actual_for_comparison(
        comparison_labels=[], scraped={"A": 1}, aliases={}, missing_out=missing
    )
    assert missing == []


# --- kpi_not_found ------------------------------------------------------------------


def test_no_match_produces_kpi_not_found_on_actual():
    scraped = {"Segment Summary": TABLE, "Other": 1}
    missing: list[str] = []
    project_actual_for_comparison(
        comparison_labels=["Net Sales"], scraped=scraped, aliases={}, missing_out=missing
    )
    status, diff, a_err, e_err = apply_kpi_not_found(
        scen_type="reference_match",
        source="reference_script",
        status="pending",
        diff={},
        actual_error=None,
        expected_error=None,
        actual_missing=missing,
        actual_keys=kpi_returned_keys(scraped),
        expected_missing=[],
        expected_keys=[],
    )
    assert status == "fail"
    assert a_err == "kpi_not_found: configured 'Net Sales'; script returned keys [Segment Summary, Other]"
    assert e_err is None
    assert diff["failure_category"] == "kpi_not_found"
    # Key names only — never values.
    assert "10" not in a_err and "rows" not in a_err


def test_expected_side_kpi_not_found_reference_and_warehouse():
    for source, side in (("reference_script", "reference"), ("warehouse", "warehouse")):
        status, _, a_err, e_err = apply_kpi_not_found(
            scen_type="reference_match" if side == "reference" else "warehouse_match",
            source=source,
            status="pending",
            diff=None,
            actual_error=None,
            expected_error=None,
            actual_missing=[],
            actual_keys=[],
            expected_missing=["Net Sales"],
            expected_keys=["Gross Sales"],
        )
        assert status == "fail"
        assert a_err is None
        assert e_err == f"kpi_not_found: configured 'Net Sales'; {side} returned keys [Gross Sales]"


def test_kpi_not_found_keeps_existing_errors_and_other_types():
    status, diff, a_err, e_err = apply_kpi_not_found(
        scen_type="reference_match",
        source="reference_script",
        status="fail",
        diff={"error": "reference_code_missing"},
        actual_error="Missing FE-to-BE filter mapping for: Region",
        expected_error="reference_code_missing",
        actual_missing=["X"],
        actual_keys=[],
        expected_missing=["X"],
        expected_keys=[],
    )
    assert a_err == "Missing FE-to-BE filter mapping for: Region"
    assert e_err == "reference_code_missing"
    assert "failure_category" not in diff
    # Trend / other scenario types are untouched.
    status, diff, a_err, e_err = apply_kpi_not_found(
        scen_type="trend",
        source="none",
        status="pending",
        diff={},
        actual_error=None,
        expected_error=None,
        actual_missing=["Weekly"],
        actual_keys=[],
        expected_missing=[],
        expected_keys=[],
    )
    assert (status, a_err, e_err) == ("pending", None, None)


def test_kpi_not_found_error_caps_keys():
    msg = kpi_not_found_error(["X"], [f"k{i}" for i in range(50)], side="script")
    assert msg.count(", k") == 19  # 20 names shown


def test_kpi_not_found_rows_derive_fail_not_pending():
    """result_status._first_payload_error treats either side's error as fail."""
    spec = {"kpis": ["Net Sales"]}
    for actual, expected in (
        ({"values": {"Net Sales": None}, "error": "kpi_not_found: configured 'Net Sales'; script returned keys []"},
         {"values": {"Net Sales": 5}}),
        ({"values": {"Net Sales": 5}},
         {"values": {}, "error": "kpi_not_found: configured 'Net Sales'; reference returned keys []"}),
    ):
        row = {"status": "fail", "actual": actual, "expected": expected}
        assert _derived_result_status(row, assertion_spec=spec) == "fail"


# --- reference expected alignment + end-to-end derived status ----------------------


def test_reference_expected_projects_to_configured_key_only():
    """Expected side is projected like actual: only configured labels are stored."""
    raw = {"Performance Trend": TREND, "Refresh Date": "2026-12-01"}
    missing: list[str] = []
    out = project_expected_for_comparison(
        comparison_labels=["Performance Trend Grid Data"], expected=raw, aliases={},
        missing_out=missing,
    )
    assert out == {"Performance Trend Grid Data": TREND}
    assert missing == []
    assert raw == {"Performance Trend": TREND, "Refresh Date": "2026-12-01"}  # not mutated


def test_reference_expected_missing_label_reported():
    missing: list[str] = []
    out = project_expected_for_comparison(
        comparison_labels=["Net Sales"], expected={"Gross Sales": 1}, aliases={},
        missing_out=missing,
    )
    assert missing == ["Net Sales"]
    assert out == {"Net Sales": None}


def test_cbc11da1_shape_now_derives_pass():
    label = "Performance Trend Grid Data"
    spec = {"kpis": [label]}
    # Before: actual projected to null under the long name; expected raw short key.
    before = {
        "status": "pending",
        "actual": {"values": {label: None}},
        "expected": {"values": {"Performance Trend": TREND}},
    }
    assert _derived_result_status(before, assertion_spec=spec) == "pending"
    # After: both sides resolve the configured name.
    scraped_main = {"Performance Trend": TREND}
    actual_vals = project_actual_for_comparison(
        comparison_labels=[label], scraped=scraped_main, aliases={}
    )
    expected_vals = project_expected_for_comparison(
        comparison_labels=[label], expected={"Performance Trend": TREND}, aliases={}
    )
    after = {
        "status": "pass",
        "actual": {"values": actual_vals},
        "expected": {"values": expected_vals},
    }
    assert _derived_result_status(after, assertion_spec=spec) == "pass"


# --- warehouse expected missing labels ---------------------------------------------


def test_warehouse_missing_column_vs_zero_rows():
    missing: list[str] = []
    out = map_sql_to_expected(
        comparison_labels=["Net Sales"], scraped={"Net Sales": 5}, aliases={},
        columns=["GROSS_SALES"], rows=[{"GROSS_SALES": 7}], scalar=None, missing_out=missing,
    )
    assert out == {"Net Sales": None}
    assert missing == ["Net Sales"]
    # Column exists but SQL returned zero rows → not a kpi_not_found case.
    missing = []
    map_sql_to_expected(
        comparison_labels=["Net Sales"], scraped={"Net Sales": 5}, aliases={},
        columns=["NET_SALES"], rows=[], scalar=None, missing_out=missing,
    )
    assert missing == []
    # SQL failed (no columns) → existing warehouse error applies, not kpi_not_found.
    missing = []
    map_sql_to_expected(
        comparison_labels=["Net Sales"], scraped={"Net Sales": 5}, aliases={},
        columns=[], rows=[], scalar=None, missing_out=missing,
    )
    assert missing == []


# --- orphan sweep --------------------------------------------------------------------


class _Result:
    def __init__(self, rows: list[dict[str, Any]]):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    def __init__(self, rows: list[dict[str, Any]]):
        self.rows = rows
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), dict(params or {})))
        return _Result(self.rows)


def test_is_sweepable():
    assert is_sweepable({"scope_type": "workstream", "active_children": 2}) is False
    assert is_sweepable({"scope_type": "workstream", "active_children": 0}) is True
    assert is_sweepable({"scope_type": "report", "active_children": 0}) is True
    assert is_sweepable({"scope_type": "scenario", "active_children": None}) is True


def test_sweep_skips_parent_with_active_children(monkeypatch):
    finalized: list[str] = []
    monkeypatch.setattr(finalize_mod, "finalize_run", lambda db, rid: finalized.append(rid))
    db = _FakeSession(
        [
            {"id": "parent-busy", "scope_type": "workstream", "active_children": 1},
            {"id": "parent-idle", "scope_type": "workstream", "active_children": 0},
            {"id": "report-orphan", "scope_type": "report", "active_children": 0},
        ]
    )
    n = sweep_orphan_running_runs(db)
    assert finalized == ["parent-idle", "report-orphan"]
    assert n == 2
    sql, params = db.calls[0]
    # Children count as active unless terminal (queued / pending / running all count).
    assert params["term"] == list(TERMINAL_RUN_STATUSES)
    assert set(TERMINAL_RUN_STATUSES) == {"completed", "failed", "cancelled", "canceled"}
    for s in ("queued", "pending", "running"):
        assert s not in TERMINAL_RUN_STATUSES
    assert "parent_run_id" in sql and "active_children" in sql
