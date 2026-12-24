"""Orchestrator combo pick, label filtering, expected projection and the
kpi_empty_or_not_found safety net (fakes only: no DB, no network, no Browserless).

Evidence: brand run "Kerendia Athena Prod" (upper). Scenarios passed individually but
stayed pending in the brand run: actual {"Blink TRx": null} with no error, expected
holding only "next_combo_start", and combo-label keys such as
"Total/Total/Total/QTD/All/Total" leaking into expected.values. Root cause:
``_pick_combo_kpis`` did not recognise template rows (KPIs directly on the row) and
flattened the WHOLE multi-combo payload instead.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from rtb_backend.browserless.kpis import (
    extract_kpis_from_block,
    extract_kpis_from_run,
    is_combo_row,
    looks_like_combo_label,
)
from rtb_backend.jobs.combo_match import normal_combo_label
from rtb_backend.jobs.orchestrate_exec import (
    COMBO_NOT_FOUND,
    _build_expected_for_combo,
    attach_payload_shape_diagnostic,
    _compare_with_op,
    apply_kpi_not_found,
    pick_combo_result,
    report_fallback_kpi_scope,
)
from rtb_backend.orchestrate.warehouse_parity import (
    kpi_suffix_candidate,
    project_actual_for_comparison,
    project_expected_for_comparison,
)
from rtb_backend.scenarios.result_status import _derived_result_status

LABEL_A = "Total/Total/Total/QTD/All/Total"
LABEL_B = "AA - East /Total/Total/QTD/All/Total"


def wrapped(result: dict[str, Any]) -> dict[str, Any]:
    """Shape ``_run_browserless`` returns for a successful wrapper run."""
    raw = {"ok": True, "error": None, "result": result, "url": "u", "screenshot": None}
    return {"extracted": raw, **raw}


def row(cid: str | None, filters: dict[str, Any] | None = None, **kpis: Any) -> dict[str, Any]:
    """Template combo row (mstr-overview-template.ts): KPIs directly on the row."""
    f = filters or {"Area": "Total"}
    return {
        "combo_id": cid,
        "requested_filters": f,
        "filters_applied": f,
        "filter_verification": {"ok": True, "evidence": []},
        **kpis,
    }


def two_combo_payload(a: float | None, b: float | None, kpi: str = "Blink TRx") -> dict[str, Any]:
    ra, rb = row("c1", **{kpi: a}), row("c2", {"Area": "AA - East"}, **{kpi: b})
    return wrapped(
        {
            "navigation": [],
            "results": {LABEL_A: ra, LABEL_B: rb},
            "results_by_id": {"c1": ra, "c2": rb},
        }
    )


COMBOS = [
    {"id": "c1", "label": LABEL_A, "filters": {"Area": "Total"}},
    {"id": "c2", "label": LABEL_B, "filters": {"Area": "AA - East"}},
]


# --- 1. template rows are read directly; no whole-payload flattening -------------


def test_pick_row_level_kpis_two_combos():
    payload = two_combo_payload(10, 20)
    assert pick_combo_result(payload, COMBOS[0], n_combos=2).values == {"Blink TRx": 10}
    assert pick_combo_result(payload, COMBOS[1], n_combos=2).values == {"Blink TRx": 20}


def test_row_bookkeeping_never_becomes_a_kpi():
    payload = two_combo_payload(10, 20)
    row_data = payload["extracted"]["result"]["results_by_id"]["c1"]
    row_data["filters_confirmed"] = True
    vals = pick_combo_result(payload, COMBOS[0], n_combos=2).values
    for k in ("combo_id", "requested_filters", "filters_applied", "filters_confirmed", "filter_verification"):
        assert k not in vals


def test_multi_combo_not_found_never_flattens():
    payload = two_combo_payload(10, 20)
    pick = pick_combo_result(payload, {"id": "c9", "label": "Nope"}, n_combos=2)
    assert pick.values == {}
    assert pick.error == COMBO_NOT_FOUND


def test_multi_combo_flat_script_output_is_combo_not_found():
    """A script that ignores __filterCombinations never supplies values to every combo."""
    payload = wrapped({"Blink TRx": 10})
    pick = pick_combo_result(payload, COMBOS[0], n_combos=2)
    assert pick.error == COMBO_NOT_FOUND


def test_single_placeholder_uses_exactly_one_nested_result_block():
    payload = wrapped(
        {
            "next_combo_start": 1,
            "results": {
                "Refresh & Data Dates": row(
                    None,
                    {},
                    **{
                        "Sales (NBRx)": "10",
                        "Call Activity WE": "12/20/2026",
                        "Sales (TRx & NRx)": "20",
                    },
                )
            },
        }
    )
    pick = pick_combo_result(
        payload,
        {"id": None, "label": None, "filters": {}},
        n_combos=1,
        configured_labels=["Sales (NBRx)", "Call Activity WE", "Sales (TRx & NRx)"],
    )
    assert pick.error is None
    assert pick.values == {
        "Sales (NBRx)": "10",
        "Call Activity WE": "12/20/2026",
        "Sales (TRx & NRx)": "20",
    }
    assert "next_combo_start" not in pick.values


def test_individual_and_brand_picker_return_identical_scenario_kpis():
    configured = ["Sales (NBRx)", "Call Activity WE", "Sales (TRx & NRx)"]
    values = {
        "Sales (NBRx)": "10",
        "Call Activity WE": "12/20/2026",
        "Sales (TRx & NRx)": "20",
    }
    combo = {"id": None, "label": None, "filters": {}}
    individual = pick_combo_result(wrapped(values), combo, n_combos=1, configured_labels=configured)
    brand = pick_combo_result(
        wrapped({"next_combo_start": 1, "results": {"Refresh": row(None, {}, **values)}}),
        combo,
        n_combos=1,
        configured_labels=configured,
    )
    assert individual.error is None and brand.error is None
    assert individual.values == brand.values == values


def test_exact_combo_id_rejects_contradictory_applied_filters():
    tool = {"id": "c1", "label": "Total", "filters": {"Region": "East"}}
    payload = wrapped(
        {
            "results_by_id": {
                "c1": row("c1", {"Region": "West"}, **{"Blink TRx": 5})
            }
        }
    )
    pick = pick_combo_result(payload, tool, n_combos=2, configured_labels=["Blink TRx"])
    assert pick.error == COMBO_NOT_FOUND


def test_singleton_with_configured_filters_rejects_contradictory_row():
    tool = {"id": None, "label": "East", "filters": {"Region": "East"}}
    payload = wrapped({"results": {"only": row(None, {"Region": "West"}, **{"Blink TRx": 5})}})
    pick = pick_combo_result(payload, tool, n_combos=1, configured_labels=["Blink TRx"])
    assert pick.error == COMBO_NOT_FOUND


def test_filter_maps_match_order_swapped_combo_labels():
    tool = {
        "id": "tool-id",
        "label": "Total | Total | Total | All | QTD | Total",
        "filters": {"Area": "Total", "Region": "Total", "Type": "All", "Period": "QTD"},
    }
    payload = wrapped(
        {
            "results": {
                "Total/Total/Total/QTD/All/Total": row(
                    None,
                    {"Period": "QTD", "Type": "All", "Region": "Total", "Area": "Total"},
                    **{"Blink TRx": 5},
                )
            }
        }
    )
    pick = pick_combo_result(payload, tool, n_combos=2, configured_labels=["Blink TRx"])
    assert pick.error is None
    assert pick.values == {"Blink TRx": 5}


def test_named_filter_contradiction_blocks_token_multiset_match():
    tool = {"id": None, "label": "Total | All | QTD", "filters": {"Region": "All", "Period": "QTD"}}
    payload = wrapped(
        {
            "results": {
                "Total/QTD/All": row(
                    None,
                    {"Region": "QTD", "Period": "All"},
                    **{"Blink TRx": 5},
                )
            }
        }
    )
    pick = pick_combo_result(payload, tool, n_combos=2, configured_labels=["Blink TRx"])
    assert pick.error == COMBO_NOT_FOUND


def test_token_multiset_match_requires_exactly_one_row():
    tool = {"id": None, "label": "Total | All | QTD", "filters": {}}
    payload = wrapped(
        {
            "results": {
                "Total/QTD/All": row(None, {}, **{"Blink TRx": 5}),
                "All/Total/QTD": row(None, {}, **{"Blink TRx": 6}),
            }
        }
    )
    pick = pick_combo_result(payload, tool, n_combos=2, configured_labels=["Blink TRx"])
    assert pick.error == COMBO_NOT_FOUND
    assert set(pick.candidates or []) == {"row[0]", "row[1]"}


def test_single_ambiguous_payload_is_combo_not_found_with_labels_only():
    payload = wrapped(
        {
            "results": {
                "other-a": row(None, {}, **{"Secret KPI": "SECRET-VALUE"}),
                "other-b": row(None, {}, **{"Secret KPI": "SECOND-SECRET"}),
            }
        }
    )
    pick = pick_combo_result(
        payload,
        {"id": None, "label": None, "filters": {}},
        n_combos=1,
        configured_labels=["Wanted KPI"],
    )
    assert pick.error == COMBO_NOT_FOUND
    assert pick.values == {}
    assert set(pick.candidates or []) == {"row[0]", "row[1]"}
    assert "SECRET-VALUE" not in str(pick.candidates)


def test_payload_shape_and_kpi_states_never_expose_values_or_dynamic_keys(caplog):
    payload = {
        "token": "super-secret",
        "results": {"Dr Jane Smith <jane@example.test>": {"Blink TRx": 17, "nested": ["hidden", 2]}},
        "screenshot_b64": "very-secret-image",
    }
    with caplog.at_level("INFO", logger="rtb.jobs.orchestrate_exec"):
        diff = attach_payload_shape_diagnostic(
            {"failure_category": COMBO_NOT_FOUND},
            main_payload=payload,
            reference_payload=None,
            main_kpi_states=[{"index": 0, "state": "missing"}],
            reference_kpi_states=None,
            run_id="run-1",
            scenario_id="scenario-1",
        )
    shape = diff["payload_shape"]
    assert shape == {"main": {"results": {"row[0]": {}}}, "reference": None}
    assert diff["configured_kpi_states"] == {"main": [{"index": 0, "state": "missing"}], "reference": None}
    leaked = str(diff)
    for secret in ("17", "hidden", "super-secret", "Jane", "jane@example.test", "very-secret-image"):
        assert secret not in leaked
    assert "payload_shape run_id=run-1 scenario_id=scenario-1" in caplog.text


# --- 2. matching: exact id, then normalised label, single match only ---------------


@pytest.mark.parametrize(
    "combo_label, payload_key",
    [
        ("AA - East / Total", "AA - East  / Total"),  # double space
        ("AA - East / Total", "AA - East/Total"),  # no spaces
        ("AA - East / Total", "AA - East | Total"),  # pipe separator
        ("aa - east / total", "AA - East / Total"),  # case
    ],
)
def test_normalised_label_match(combo_label, payload_key):
    target = row(None, Blink=1)
    other = row(None, Blink=2)
    payload = wrapped({"results": {payload_key: target, "Total / Total": other}})
    pick = pick_combo_result(payload, {"id": "not-in-payload", "label": combo_label}, n_combos=2)
    assert pick.error is None
    assert pick.values == {"Blink": 1}


def test_id_match_wins_over_label():
    payload = two_combo_payload(10, 20)
    # Label points at combo B, id at combo A: id wins.
    pick = pick_combo_result(payload, {"id": "c1", "label": LABEL_B}, n_combos=2)
    assert pick.values == {"Blink TRx": 10}


def test_id_found_via_row_combo_id_in_results():
    r1, r2 = row("c1", Blink=1), row("c2", Blink=2)
    payload = wrapped({"results": {"x": r1, "y": r2}})
    assert pick_combo_result(payload, {"id": "c2", "label": "zzz"}, n_combos=2).values == {
        "Blink": 2
    }


def test_ambiguous_label_is_not_a_match():
    payload = wrapped(
        {"results": {"AA - East / Total": row(None, Blink=1), "AA - East  /  Total": row(None, Blink=2)}}
    )
    pick = pick_combo_result(payload, {"id": None, "label": "AA - East / Total"}, n_combos=2)
    assert pick.error == COMBO_NOT_FOUND


def test_normal_combo_label():
    assert normal_combo_label("AA - East  / Total") == normal_combo_label("aa - east|total")
    assert normal_combo_label("Total / Total") != normal_combo_label("Total / East")


# --- single combo / null placeholder keeps the flat fallback ----------------------


def test_null_combo_placeholder_flat_output():
    placeholder = {"id": None, "label": None, "filters": {}}
    flat = wrapped({"navigation": [], "Refresh Date": "12/20/2026"})
    assert pick_combo_result(flat, placeholder, n_combos=1).values == {"Refresh Date": "12/20/2026"}


def test_null_combo_placeholder_null_keyed_row():
    """Orchestrator sends [{"id": None}] → template loop stores results["null"]."""
    placeholder = {"id": None, "label": None, "filters": {}}
    payload = wrapped({"results": {"null": row(None, {}, **{"Refresh Date": "12/20/2026"})}, "results_by_id": {}})
    assert pick_combo_result(payload, placeholder, n_combos=1).values == {"Refresh Date": "12/20/2026"}


# --- 3. flattener drops label keys and dict-valued combo rows --------------------


def test_slash_label_does_not_leak_in_flattener():
    flat = extract_kpis_from_block(two_combo_payload(10, 20)["extracted"]["result"])
    assert LABEL_A not in flat and LABEL_B not in flat
    assert all(not isinstance(v, dict) for v in flat.values())


def test_combo_row_under_unrecognised_key_is_merged_not_kept_as_dict():
    block = {"0": row("c1", Blink=5)}  # template default label = String(i)
    assert extract_kpis_from_block(block) == {"Blink": 5}
    assert is_combo_row(block["0"])


def _shared_cases() -> dict[str, list[str]] | None:
    p = Path(__file__).resolve().parents[2] / "src" / "lib" / "combo-label-cases.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


@pytest.mark.skipif(_shared_cases() is None, reason="frontend fixture not present (backend-only checkout)")
def test_combo_label_parity_cases_with_frontend():
    cases = _shared_cases()
    assert cases is not None
    for k in cases["label"]:
        assert looks_like_combo_label(k), k
    for k in cases["kpi"]:
        assert not looks_like_combo_label(k), k


# --- 4. row-level ok:false / error → fail with the error -------------------------


def test_row_error_surfaces_on_pick():
    bad = row("c1", Blink=None)
    bad.update(ok=False, error="FILTER_DRIFT")
    payload = wrapped({"results_by_id": {"c1": bad, "c2": row("c2", Blink=2)}})
    pick = pick_combo_result(payload, COMBOS[0], n_combos=2)
    assert pick.row_error == "FILTER_DRIFT"


def test_reference_row_error_becomes_expected_error_scrape_failed():
    bad = row("c1", Blink=None)
    bad.update(ok=False, error="FILTER_DRIFT")
    ref = wrapped({"results_by_id": {"c1": bad, "c2": row("c2", Blink=2)}})
    exp, meta, _ = _build_expected_for_combo(
        scenario_id="s", combo=COMBOS[0], scen_type="reference_match", sql_tpl=None,
        ref_payload=ref, comparison_labels=["Blink"], aliases={}, n_combos=2,
    )
    assert meta["ok"] is False
    assert meta["error"] == "FILTER_DRIFT"
    assert meta["failure_category"] == "scrape_failed"


def test_row_error_row_derives_fail():
    stored = {
        "status": "fail",
        "actual": {"values": {"Blink TRx": None}, "error": "FILTER_DRIFT"},
        "expected": {"values": {"Blink TRx": 5}},
        "diff": {"failure_category": "scrape_failed"},
    }
    assert _derived_result_status(stored, assertion_spec={"kpis": ["Blink TRx"]}) == "fail"


# --- old false pass from merged values --------------------------------------------


def test_two_combo_mixed_values_no_longer_false_pass():
    """Main c1=10, c2=20; reference c1=20, c2=20. The old whole-payload flatten gave
    every combo the merged (last-wins) value 20 on BOTH sides → c1 passed falsely."""
    main = two_combo_payload(10, 20)
    ref = two_combo_payload(20, 20)
    # Old behaviour, reproduced: flatten merges combos, last one wins.
    assert extract_kpis_from_run(main)["Blink TRx"] == 20
    assert extract_kpis_from_run(ref)["Blink TRx"] == 20

    labels = ["Blink TRx"]
    statuses = {}
    for c in COMBOS:
        actual = project_actual_for_comparison(
            comparison_labels=labels,
            scraped=pick_combo_result(main, c, n_combos=2).values,
            aliases={},
        )
        expected, _, _ = _build_expected_for_combo(
            scenario_id="s", combo=c, scen_type="reference_match", sql_tpl=None,
            ref_payload=ref, comparison_labels=labels, aliases={}, n_combos=2,
        )
        statuses[c["id"]], _ = _compare_with_op(actual, expected, comparator=None)
    assert statuses == {"c1": "fail", "c2": "pass"}


# --- 6. expected projected to configured labels -----------------------------------


def test_expected_projection_drops_bookkeeping():
    ref = wrapped(
        {
            "next_combo_start": 1735000000,
            "browser": "chromium",
            "timings": {"login": 1, "extract": 2},
            "Refresh Date": "12/20/2026",
        }
    )
    exp, _, _ = _build_expected_for_combo(
        scenario_id="s", combo={"id": None, "label": None, "filters": {}},
        scen_type="reference_match", sql_tpl=None, ref_payload=ref,
        comparison_labels=["Refresh Date"], aliases={}, n_combos=1,
    )
    assert exp == {"Refresh Date": "12/20/2026"}


def test_hcp_refresh_dates_expected_only_next_combo_start_case():
    """Evidence: expected.values held only next_combo_start; the real date sat in a
    combo row under a non-recognised label key."""
    ref = wrapped(
        {
            "next_combo_start": 1735000000,
            "results": {"Total/Total": row(None, {}, **{"Data Date": "12/19/2026"})},
        }
    )
    missing: list[str] = []
    exp, _, _ = _build_expected_for_combo(
        scenario_id="s", combo={"id": None, "label": None, "filters": {}},
        scen_type="reference_match", sql_tpl=None, ref_payload=ref,
        comparison_labels=["Data Date"], aliases={}, expected_missing_out=missing, n_combos=1,
    )
    assert exp == {"Data Date": "12/19/2026"}
    assert missing == []


def test_expected_projection_without_labels_is_raw_deno_parity():
    raw = {"A": 1, "next_combo_start": 2}
    assert project_expected_for_comparison(comparison_labels=[], expected=raw, aliases={}) == raw


# --- safety net: configured KPI null with no error → fail, never pending ----------


def _net(**kw: Any):
    base = dict(
        scen_type="warehouse_match", source="warehouse", status="pending", diff={},
        actual_error=None, expected_error=None, actual_missing=[], actual_keys=["Blink TRx"],
        expected_missing=[], expected_keys=["BLINK_TRX"], comparison_labels=["Blink TRx"],
        actual_vals={"Blink TRx": 5}, expected_vals={"Blink TRx": 5},
    )
    base.update(kw)
    return apply_kpi_not_found(**base)


def test_blink_trx_null_actual_no_error_is_fail():
    status, diff, a_err, e_err = _net(actual_vals={"Blink TRx": None})
    assert status == "fail"
    assert diff["failure_category"] == "kpi_empty_or_not_found"
    assert a_err.startswith("kpi_empty_or_not_found: configured 'Blink TRx'; script returned keys [")
    assert e_err is None


def test_samples_dropped_blank_expected_is_fail():
    status, _, a_err, e_err = _net(
        comparison_labels=["Samples Dropped"],
        actual_vals={"Samples Dropped": 3},
        expected_vals={"Samples Dropped": " "},
    )
    assert status == "fail" and a_err is None
    assert e_err.startswith("kpi_empty_or_not_found: configured 'Samples Dropped'; warehouse")


def test_safety_net_keeps_existing_errors_and_categories():
    status, diff, a_err, _ = _net(
        actual_error="FILTER_DRIFT",
        diff={"failure_category": "scrape_failed"},
        actual_vals={"Blink TRx": None},
    )
    assert a_err == "FILTER_DRIFT"
    assert diff["failure_category"] == "scrape_failed"


def test_safety_net_not_applied_without_configured_labels_or_other_types():
    assert _net(comparison_labels=[], actual_vals={"Blink TRx": None})[0] == "pending"
    assert _net(scen_type="trend_check", actual_vals={"Blink TRx": None})[0] == "pending"


def test_safety_net_row_derives_fail_not_pending():
    _, _, a_err, _ = _net(actual_vals={"Blink TRx": None})
    stored = {
        "status": "fail",
        "actual": {"values": {"Blink TRx": None}, "error": a_err},
        "expected": {"values": {"Blink TRx": 5}},
    }
    assert _derived_result_status(stored, assertion_spec={"kpis": ["Blink TRx"]}) == "fail"


# --- suffix rule now includes plain "Grid" -----------------------------------------


def test_suffix_rule_includes_grid():
    assert kpi_suffix_candidate({"Segment Summary": 1}, "Segment Summary Grid") == "Segment Summary"
    assert kpi_suffix_candidate({"Segment Summary": 1}, "Segment Summary Grid Data") == "Segment Summary"
