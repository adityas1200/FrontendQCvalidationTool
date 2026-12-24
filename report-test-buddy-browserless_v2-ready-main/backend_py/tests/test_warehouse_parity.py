"""Orchestrator warehouse SQL == Deno agent-orchestrate (fakes only).

Deno refs: agent-orchestrate/index.ts:952-973 (buildWhere), 2277-2321 (call),
2333-2374 (SQL → expected per KPI), 2650-2672 (null expected fails).
"""

from __future__ import annotations

import json
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import text

from rtb_backend.jobs.playwright_runtime import set_playwright_runner_override
from rtb_backend.jobs.worker import run_worker_once
from rtb_backend.orchestrate.warehouse_parity import (
    build_where,
    comparison_kpi_labels,
    comparison_kpi_selection,
    map_sql_to_expected,
    project_actual_for_comparison,
    preserve_configured_scalar,
    to_num,
)
from tests.helpers import insert_user, login
from tests.test_orchestrate_11b import CSRF, _j, _MatrixRunner, _sa, _seed_report

KEY_MAP = [
    {"fe_label": "Region", "be_column": "REGION"},
    {"fe_label": "Territory Type", "be_column": "SALE_ORG_DESC"},
    {"fe_label": "Customer", "be_column": "CUST_NAME"},
]


# --- buildWhere (index.ts:952-973) --------------------------------------------------


def test_build_where_skips_only_total_and_keeps_all():
    out = build_where({"Region": "Total", "Territory Type": "all"}, KEY_MAP)
    assert out == {
        "where": "\"SALE_ORG_DESC\" = 'all'",
        "pairs": [{"be": "SALE_ORG_DESC", "value": "all"}],
        "missing": [],
    }
    assert build_where({"Region": " TOTAL "}, KEY_MAP)["where"] == ""


def test_build_where_escapes_single_quote_like_deno():
    out = build_where({"Customer": "O'Brien's Pharmacy"}, KEY_MAP)
    assert out["where"] == "\"CUST_NAME\" = 'O''Brien''s Pharmacy'"
    # pairs carry the raw value (run-warehouse-sql escapes again when applying).
    assert out["pairs"] == [{"be": "CUST_NAME", "value": "O'Brien's Pharmacy"}]


def test_build_where_joins_with_and_and_reports_missing():
    out = build_where({"Region": "US", "Speciality": "Onc", "Customer": "X"}, KEY_MAP)
    assert out["where"] == "\"REGION\" = 'US' AND \"CUST_NAME\" = 'X'"
    assert out["missing"] == ["Speciality"]


def test_build_where_null_value_and_qualified_column():
    km = [{"fe_label": "Region", "be_column": "t.REGION"}]
    assert build_where({"Region": None}, km)["where"] == "t.REGION = ''"


# --- SQL → expected per KPI (index.ts:2333-2374) ----------------------------------------


def _map(labels, cols, rows, scalar=None, scraped=None):
    return map_sql_to_expected(
        comparison_labels=labels,
        scraped=scraped or {},
        aliases={},
        columns=cols,
        rows=rows,
        scalar=scalar,
    )


def test_single_scalar_copied_to_every_unmatched_kpi():
    labels = ["Blink TRx", "NRx Total", "Samples Dropped"]
    out = _map(labels, ["METRIC_VALUE"], [{"METRIC_VALUE": 42}], scalar=42)
    assert out == {"Blink TRx": 42, "NRx Total": 42, "Samples Dropped": 42}


def test_matching_column_exact_then_prefix():
    cols = ["SAMPLES_DROPPED", "NRX_TOTAL_WEEKLY"]
    rows = [{"SAMPLES_DROPPED": Decimal("7"), "NRX_TOTAL_WEEKLY": "10,851.6"}]
    out = _map(["Samples Dropped", "NRx Total", "Blink TRx"], cols, rows)
    assert out == {"Samples Dropped": 7, "NRx Total": 10851.6, "Blink TRx": None}


def test_null_sql_result_gives_null_expected():
    out = _map(["A", "B"], ["METRIC_VALUE"], [{"METRIC_VALUE": None}], scalar=None)
    assert out == {"A": None, "B": None}


def test_dates_stay_text_and_identifiers_stay_text():
    rows = [{"REFRESH_DATE": " Sep 11 - 2026 ", "ZIP_CODE": "07981"}]
    out = _map(["Refresh Date", "Zip Code"], ["REFRESH_DATE", "ZIP_CODE"], rows)
    assert out == {"Refresh Date": "Sep 11 - 2026", "Zip Code": "07981"}
    assert preserve_configured_scalar(" 07981 ", "Phone") == "07981"
    assert to_num("$1,234.50") == 1234.5 and to_num("abc") is None


def test_single_structured_kpi_gets_whole_result_set():
    scraped = {"Sales Grid": {"columns": ["A"], "rows": [[1]]}}
    out = _map(["Sales Grid"], ["A", "B"], [{"A": 1, "B": 2}, {"A": 3, "B": None}], scraped=scraped)
    assert out == {"Sales Grid": {"columns": ["A", "B"], "rows": [[1, 2], [3, None]]}}


def test_labels_fall_back_to_scraped_keys_and_tolerances_win():
    assert _map([], ["X"], [{"X": 5}], scraped={"X": 1}) == {"X": 5}
    spec = {"kpis": ["Old"], "kpi_tolerances": {"New": {"value": 1}}}
    assert comparison_kpi_labels(spec, ["Report"]) == ["New"]
    assert comparison_kpi_labels({"kpis": [{"label": "L"}, "__x"]}, []) == ["L"]
    assert comparison_kpi_labels({}, ["R1", "R1"]) == ["R1"]
    assert comparison_kpi_selection({"kpis": ["Scenario KPI"]}, ["Report KPI"]) == (
        ["Scenario KPI"],
        "scenario",
    )
    assert comparison_kpi_selection({}, ["Report KPI"]) == (["Report KPI"], "report_fallback")


def test_actual_projection_matches_deno_configured_and_empty_label_paths():
    raw = {
        "Total HCP Calls": "14,453",
        "Blink TRx": "9",
        "filter": "Total | Total | All",
        "where_clause": "Actual value was not extracted",
    }
    # Configured path: Deno loops only comparisonKpiLabels into a fresh actualMap.
    assert project_actual_for_comparison(
        comparison_labels=["Total HCP Calls"], scraped=raw, aliases={}
    ) == {"Total HCP Calls": 14453}
    # Empty-label fallback intentionally retains Deno pickComboKpis' raw key set;
    # no Python-only stripping of filter/where_clause is introduced.
    assert project_actual_for_comparison(
        comparison_labels=[], scraped=raw, aliases={}
    ) == {
        "Total HCP Calls": 14453,
        "Blink TRx": 9,
        "filter": "Total | Total | All",
        "where_clause": "Actual value was not extracted",
    }


def test_actual_projection_keeps_trend_grains_and_periods():
    """Latest result needs grains/periods; configured labels alone leave bare scores."""
    scraped = {
        "Weekly": 1,
        "Monthly": 1,
        "Quarterly": 1,
        "Trend check Weekly": 1,
        "Trend check Monthly": 1,
        "Trend check Quarterly": 1,
        "Trend check": 1,
        "consecutive": True,
        "periods": ["1/6/2026", "1/13/2026"],
        "grains": {
            "Weekly": {
                "time_grain": "Weekly",
                "periods": ["1/6/2026", "1/13/2026"],
                "consecutive": True,
            },
            "Monthly": {
                "time_grain": "Monthly",
                "periods": ["Jan 2026", "Feb 2026"],
                "consecutive": True,
            },
            "Quarterly": {
                "time_grain": "Quarterly",
                "periods": ["Q4 2025", "Q1 2026"],
                "consecutive": True,
            },
        },
    }
    out = project_actual_for_comparison(
        comparison_labels=["Weekly", "Monthly", "Quarterly"],
        scraped=scraped,
        aliases={},
    )
    assert out["Weekly"] == 1
    assert out["Monthly"] == 1
    assert out["Quarterly"] == 1
    assert out["consecutive"] is True
    assert out["periods"] == ["1/6/2026", "1/13/2026"]
    assert out["grains"]["Weekly"]["periods"] == ["1/6/2026", "1/13/2026"]
    assert out["Trend check Weekly"] == 1


def test_expected_values_only_contains_configured_kpi_not_sql_metadata():
    out = _map(
        ["Total HCP Calls"],
        ["TOTAL_HCP_CALLS", "BLINK_TRX", "where_clause", "filter"],
        [{
            "TOTAL_HCP_CALLS": "14453",
            "BLINK_TRX": "9",
            "where_clause": "Actual value was not extracted",
            "filter": "Total | Total | All",
        }],
        scalar="14453",
    )
    assert out == {"Total HCP Calls": 14453}


# --- orchestrator end-to-end (local rtb_test DB, fake runner + fake warehouse) -------


def _seed_key_map(database_url, rid, rows):
    eng = _sa(database_url)
    with eng.begin() as conn:
        for fe, be in rows:
            conn.execute(
                text(
                    "INSERT INTO public.scenario_filter_key_map (id, report_id, fe_label, be_column) "
                    "VALUES (gen_random_uuid(), CAST(:rid AS uuid), :fe, :be)"
                ),
                {"rid": rid, "fe": fe, "be": be},
            )
    eng.dispose()


def _results(database_url, run_id):
    eng = _sa(database_url)
    with eng.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT status, expected, actual, diff FROM public.test_results "
                "WHERE run_id = CAST(:r AS uuid)"
            ),
            {"r": run_id},
        ).mappings().all()
    eng.dispose()
    return [{k: _j(r[k]) if k != "status" else r[k] for k in r.keys()} for r in rows]


def _run(app_client, sid):
    r = app_client.post(
        "/api/v1/orchestrate", headers=CSRF, json={"scope_type": "scenario", "scope_id": sid}
    )
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    assert run_worker_once(worker_id="w-parity", run_housekeeping=False)
    return run_id


def test_orchestrator_sends_deno_where_and_keys_expected_by_label(
    app_client, database_url, monkeypatch
):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    cid = str(uuid4())
    insert_user(database_url, email="parity@example.com", password="UserPassword!!!!!")
    tree = _seed_report(
        database_url,
        scenarios=1,
        with_script=True,
        sql_template=True,
        combos=[{"id": cid, "label": "C1", "filters": {"Region": "Total", "Territory Type": "All", "Customer": "O'Neil"}}],
    )
    _seed_key_map(
        database_url,
        tree["rid"],
        [("Region", "REGION"), ("Territory Type", "SALE_ORG_DESC"), ("Customer", "CUST_NAME")],
    )
    assert login(app_client, "parity@example.com", "UserPassword!!!!!").status_code == 200
    set_playwright_runner_override(_MatrixRunner({cid: {"revenue": 42, "units": 42}}))
    calls = []

    def _fake_wh(db, **kwargs):
        calls.append(kwargs)
        return {"ok": True, "columns": ["METRIC_VALUE"], "rows": [{"METRIC_VALUE": 42}],
                "row_count": 1, "scalar": 42, "connector": "fake"}

    monkeypatch.setattr("rtb_backend.jobs.orchestrate_exec.run_warehouse_sql", _fake_wh)
    run_id = _run(app_client, tree["sids"][0])

    assert len(calls) == 1
    kw = calls[0]
    assert "filters" not in kw  # Deno index.ts:2315-2321 sends no `filters`
    # Order follows the jsonb key order of scenario_filter_matrix.filters (same for Deno).
    assert set(kw["where_clause"].split(" AND ")) == {
        "\"SALE_ORG_DESC\" = 'All'",
        "\"CUST_NAME\" = 'O''Neil'",
    }
    assert sorted(kw["filter_pairs"], key=lambda p: p["be"]) == [
        {"be": "CUST_NAME", "value": "O'Neil"},
        {"be": "SALE_ORG_DESC", "value": "All"},
    ]
    (res,) = _results(database_url, run_id)
    assert res["expected"]["values"] == {"revenue": 42, "units": 42}  # scalar copied
    assert res["expected"]["where_clause"] == kw["where_clause"]
    assert res["status"] == "pass"


def test_orchestrator_projects_d143123b_shape_to_one_configured_kpi(app_client, database_url, monkeypatch):
    """Configured warehouse cases persist Deno's fresh one-KPI maps, not raw scrape noise."""
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    cid = str(uuid4())
    insert_user(database_url, email="configured-kpi@example.com", password="UserPassword!!!!!")
    tree = _seed_report(
        database_url,
        scenarios=1,
        with_script=True,
        sql_template=True,
        combos=[{"id": cid, "label": "Total | Total | Total | All | Latest Week | Total", "filters": {}}],
    )
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text("UPDATE public.scripts SET assertion_spec = CAST(:spec AS jsonb) WHERE scenario_id = CAST(:sid AS uuid)"),
            {
                "sid": tree["sids"][0],
                "spec": json.dumps({"kpi_tolerances": {"Total HCP Calls": {"value": 0, "unit": "pct", "op": "eq"}}}),
            },
        )
    eng.dispose()
    assert login(app_client, "configured-kpi@example.com", "UserPassword!!!!!").status_code == 200
    set_playwright_runner_override(_MatrixRunner({cid: {
        "Total HCP Calls": 14453,
        "Blink TRx": 9,
        "NRx Total": 8,
        "filter": "Total | Total | Total | All | Latest Week | Total",
        "where_clause": "Actual value was not extracted",
    }}))
    monkeypatch.setattr(
        "rtb_backend.jobs.orchestrate_exec.run_warehouse_sql",
        lambda _db, **_kw: {
            "ok": True,
            "columns": ["TOTAL_HCP_CALLS", "BLINK_TRX", "where_clause", "filter"],
            "rows": [{
                "TOTAL_HCP_CALLS": "14453", "BLINK_TRX": "9",
                "where_clause": "Actual value was not extracted",
                "filter": "Total | Total | Total | All | Latest Week | Total",
            }],
            "row_count": 1,
            "scalar": "14453",
            "connector": "fake",
        },
    )
    run_id = _run(app_client, tree["sids"][0])
    (res,) = _results(database_url, run_id)
    assert res["status"] == "pass"
    assert res["actual"]["values"] == {"Total HCP Calls": 14453}
    assert res["expected"]["values"] == {"Total HCP Calls": 14453}
    assert res["expected"]["where_clause"] is None
    assert res["expected"]["row"]["where_clause"] == "Actual value was not extracted"
    assert "filter" not in res["expected"]["values"]
    assert "where_clause" not in res["actual"]["values"]


def test_orchestrator_missing_mapping_fails_without_sql(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    cid = str(uuid4())
    insert_user(database_url, email="parity2@example.com", password="UserPassword!!!!!")
    tree = _seed_report(
        database_url, scenarios=1, with_script=True, sql_template=True,
        combos=[{"id": cid, "label": "C1", "filters": {"Speciality": "Onc"}}],
    )
    assert login(app_client, "parity2@example.com", "UserPassword!!!!!").status_code == 200
    set_playwright_runner_override(_MatrixRunner({cid: {"revenue": 1}}))
    calls = []
    monkeypatch.setattr(
        "rtb_backend.jobs.orchestrate_exec.run_warehouse_sql",
        lambda db, **kw: calls.append(kw) or {"ok": True},
    )
    run_id = _run(app_client, tree["sids"][0])
    assert calls == []
    (res,) = _results(database_url, run_id)
    assert res["status"] == "fail"
    assert res["diff"] == {"error": "missing_filter_mapping", "missing_keys": ["Speciality"]}
    assert res["actual"]["error"] == "Missing FE-to-BE filter mapping for: Speciality"


def test_orchestrator_null_sql_value_fails_like_deno(app_client, database_url, monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "tok")
    cid = str(uuid4())
    insert_user(database_url, email="parity3@example.com", password="UserPassword!!!!!")
    tree = _seed_report(
        database_url, scenarios=1, with_script=True, sql_template=True,
        combos=[{"id": cid, "label": "C1", "filters": {"Region": "US"}}],
    )
    _seed_key_map(database_url, tree["rid"], [("Region", "REGION")])
    assert login(app_client, "parity3@example.com", "UserPassword!!!!!").status_code == 200
    set_playwright_runner_override(_MatrixRunner({cid: {"revenue": 5}}))
    monkeypatch.setattr(
        "rtb_backend.jobs.orchestrate_exec.run_warehouse_sql",
        lambda db, **kw: {"ok": True, "columns": ["METRIC_VALUE"],
                          "rows": [{"METRIC_VALUE": None}], "row_count": 1, "scalar": None},
    )
    run_id = _run(app_client, tree["sids"][0])
    (res,) = _results(database_url, run_id)
    assert res["status"] == "fail"
    assert res["diff"]["revenue"]["error"] == "no_expected_value"
