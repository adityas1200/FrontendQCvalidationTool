"""Fakes-only report-fallback KPI scope rules for multi-combination payloads."""

from __future__ import annotations

from rtb_backend.jobs.orchestrate_exec import ComboPick, report_fallback_kpi_scope
from rtb_backend.orchestrate.warehouse_parity import comparison_kpi_selection, project_actual_for_comparison

REPORT_KPIS = [
    "Total HCP Calls",
    "Frequency",
    "Reach (%)",
    "Samples Dropped",
    "Calls/Day (HCP)",
]


def _scope(picks: list[ComboPick]):
    return report_fallback_kpi_scope(REPORT_KPIS, picks, aliases={})


def test_report_fallback_calls_day_absent_from_every_successful_combo_is_out_of_scope():
    picks = [
        ComboPick({"Total HCP Calls": 10, "Frequency": 2, "Reach (%)": 3, "Samples Dropped": 4}),
        ComboPick({"Total HCP Calls": 11, "Frequency": 3, "Reach (%)": 4, "Samples Dropped": 5}),
    ]
    in_scope, out_of_scope, has_evidence = _scope(picks)
    assert has_evidence
    assert in_scope == REPORT_KPIS[:4]
    assert out_of_scope == ["Calls/Day (HCP)"]
    assert project_actual_for_comparison(
        comparison_labels=in_scope, scraped=picks[0].values, aliases={}
    ) == {"Total HCP Calls": 10, "Frequency": 2, "Reach (%)": 3, "Samples Dropped": 4}


def test_kpi_seen_in_another_successful_combo_remains_required_when_missing_here():
    picks = [
        ComboPick({"Total HCP Calls": 10, "Frequency": 2, "Reach (%)": 3, "Samples Dropped": 4, "Calls/Day (HCP)": 1}),
        ComboPick({"Total HCP Calls": 11, "Frequency": 3, "Reach (%)": 4, "Samples Dropped": 5}),
    ]
    in_scope, out_of_scope, has_evidence = _scope(picks)
    assert has_evidence and out_of_scope == []
    missing: list[str] = []
    second = project_actual_for_comparison(
        comparison_labels=in_scope, scraped=picks[1].values, aliases={}, missing_out=missing
    )
    assert second["Calls/Day (HCP)"] is None
    assert missing == ["Calls/Day (HCP)"]


def test_scenario_owned_kpis_do_not_use_report_scope_exclusion():
    labels, source = comparison_kpi_selection({"kpis": ["Calls/Day (HCP)"]}, REPORT_KPIS)
    assert source == "scenario"
    assert labels == ["Calls/Day (HCP)"]
    missing: list[str] = []
    actual = project_actual_for_comparison(
        comparison_labels=labels, scraped={"Frequency": 2}, aliases={}, missing_out=missing
    )
    assert actual == {"Calls/Day (HCP)": None}
    assert missing == ["Calls/Day (HCP)"]


def test_all_report_fallback_kpis_absent_with_successful_row_has_no_scope():
    in_scope, out_of_scope, has_evidence = _scope([ComboPick({"Other": 1})])
    assert has_evidence
    assert in_scope == []
    assert out_of_scope == REPORT_KPIS


def test_failed_combo_is_excluded_from_scope_but_keeps_its_row_error():
    failed = ComboPick({}, row_error="FILTER_DRIFT")
    ok = ComboPick({"Total HCP Calls": 10, "Frequency": 2, "Reach (%)": 3, "Samples Dropped": 4})
    in_scope, out_of_scope, has_evidence = _scope([failed, ok])
    assert has_evidence
    assert in_scope == REPORT_KPIS[:4]
    assert out_of_scope == ["Calls/Day (HCP)"]
    assert failed.row_error == "FILTER_DRIFT"


def test_all_failed_combos_have_no_scope_evidence_and_preserve_errors():
    picks = [ComboPick({}, row_error="FILTER_DRIFT"), ComboPick({}, row_error="FILTER_NOT_FOUND")]
    in_scope, out_of_scope, has_evidence = _scope(picks)
    assert not has_evidence
    assert in_scope == []
    assert out_of_scope == []
    assert [p.row_error for p in picks] == ["FILTER_DRIFT", "FILTER_NOT_FOUND"]


def test_null_value_still_proves_report_kpi_is_in_scope():
    in_scope, out_of_scope, has_evidence = _scope([ComboPick({"Calls/Day (HCP)": None})])
    assert has_evidence
    assert in_scope == ["Calls/Day (HCP)"]
    assert out_of_scope == REPORT_KPIS[:4]
