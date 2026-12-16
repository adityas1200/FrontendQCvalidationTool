"""reference_match must ignore pipe filter-label keys (not real KPIs)."""

from rtb_backend.browserless.kpis import (
    extract_kpis_from_block,
    flatten_stored_side,
    looks_like_combo_label,
    status_from_kpi_maps,
)

PIPE_LABEL = "Total | Total | Total | All | Latest Week | Total"
KPI_MAP = {
    "Blink TRx": 341,
    "TRx Total": 35415.9,
    "NBRx Total": 2845,
}


def test_pipe_joined_filter_chips_are_combo_labels() -> None:
    assert looks_like_combo_label(PIPE_LABEL)
    assert not looks_like_combo_label("Blink TRx")
    assert not looks_like_combo_label("Paid Rate %")


def test_extract_merges_pipe_label_nested_kpis() -> None:
    out = extract_kpis_from_block({PIPE_LABEL: dict(KPI_MAP), "extra": 1})
    assert PIPE_LABEL not in out
    assert out["Blink TRx"] == 341
    assert out["TRx Total"] == 35415.9


def test_status_pass_when_only_diff_is_pipe_label_on_expected() -> None:
    actual = dict(KPI_MAP)
    expected = {**KPI_MAP, PIPE_LABEL: dict(KPI_MAP)}
    assert status_from_kpi_maps(actual, expected) == "pass"


def test_flatten_reference_expected_drops_pipe_label() -> None:
    side = {
        "source": "reference_script",
        "values": {**KPI_MAP, PIPE_LABEL: dict(KPI_MAP)},
    }
    flat = flatten_stored_side(side)
    assert PIPE_LABEL not in flat
    assert flat["Blink TRx"] == 341
    assert status_from_kpi_maps(flat, flat) == "pass"


def test_extract_keeps_trend_periods_and_grains() -> None:
    from rtb_backend.browserless.kpis import extract_kpis_from_run

    payload = {
        "extracted": {
            "result": {
                "Weekly": 1,
                "Monthly": 1,
                "Quarterly": 1,
                "Trend check": 1,
                "periods": ["2024-W01", "2024-W02"],
                "grains": {
                    "Weekly": {"periods": ["2024-W01", "2024-W02"], "consecutive": True},
                },
                "consecutive": True,
            }
        }
    }
    out = extract_kpis_from_run(payload)
    assert out is not None
    assert out["Weekly"] == 1
    assert out["periods"] == ["2024-W01", "2024-W02"]
    assert out["grains"]["Weekly"]["consecutive"] is True
    assert out["consecutive"] is True


def test_geography_reference_diagnostics_are_noise_not_fail() -> None:
    """Reference dumps subtab/metrics_check/load_after_filters; grid match = pass."""
    grid = {
        "rows": [
            {"Key": "AA - East", "NBRx Total": "1460"},
            {"Key": "AC - West", "NBRx Total": "1378"},
        ]
    }
    actual = flatten_stored_side({"values": {"Geography Details": grid}})
    expected = flatten_stored_side(
        {
            "source": "reference_script",
            "values": {
                "Geography Details": grid,
                "subtab": {"ms": 0},
                "metrics_check": {"applied": "OK", "ms": 1},
                "load_after_filters": {"ms": 2},
            },
        }
    )
    assert "subtab" not in expected
    assert "metrics_check" not in expected
    assert "load_after_filters" not in expected
    assert expected["Geography Details"] == grid
    assert status_from_kpi_maps(actual, expected) == "pass"


def test_grain_selection_diagnostic_does_not_fail_matching_table() -> None:
    """Show-Data tables match; expected-only grain_selection must not flip Checks to fail."""
    table = {
        "rows": [
            {
                "Time": "Q2-26",
                "TRx Total": "423,712.3",
                "NBRx Total": "28,352.0",
            }
        ]
    }
    actual = flatten_stored_side({"values": {"Overall Performance": table}})
    expected = flatten_stored_side(
        {
            "values": {
                "Overall Performance": table,
                "grain_selection": {"before": [], "after": [{"text": "quarterly", "on": True}]},
            }
        }
    )
    assert "grain_selection" not in expected
    assert status_from_kpi_maps(actual, expected) == "pass"
    assert status_from_kpi_maps(
        actual,
        expected,
        configured_names=["Overall Performance"],
    ) == "pass"


def test_configured_kpis_ignore_expected_only_bookkeeping() -> None:
    """assertion_spec KPI list must match FE Run Detail (ignore kpis_read / script_version)."""
    from rtb_backend.browserless.kpis import configured_kpi_names

    actual = {
        "Blink TRx": 341,
        "TRx Total": 35415.9,
        "NBRx Total": 2845,
    }
    expected = {
        **actual,
        "kpis_read": "6/14",
        "script_version": "kerendia-performance-kpi-v5.30",
    }
    # Without configured names, noise keys alone should already be ignored.
    assert status_from_kpi_maps(actual, expected) == "pass"
    spec = {
        "kpis": ["Blink TRx", "TRx Total", "NBRx Total"],
        "kpi_tolerances": {
            "Blink TRx": {"value": 0, "unit": "pct", "op": "eq"},
            "TRx Total": {"value": 0, "unit": "pct", "op": "eq"},
            "NBRx Total": {"value": 0, "unit": "pct", "op": "eq"},
        },
    }
    names = configured_kpi_names(spec)
    assert "kpis_read" not in names
    assert status_from_kpi_maps(actual, expected, configured_names=names) == "pass"


def test_configured_row_count_ignores_alias_and_grid_label() -> None:
    """Record-count cases: compare Row Count only, not grid / tab-name aliases."""
    actual = {"Row Count": 56586}
    expected = {
        "Row Count": 56586,
        "Count": 56586,
        "Record Count": 56586,
        "grid": "Which targets have I not called on?",
        "Which targets have I not called on?": 56586,
    }
    assert status_from_kpi_maps(
        actual, expected, configured_names=["Row Count"]
    ) == "pass"
