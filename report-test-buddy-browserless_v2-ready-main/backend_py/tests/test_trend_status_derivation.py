"""Trend bare grain scores + phantom expected envelope must not false-pass/pending."""

from rtb_backend.browserless.kpis import (
    flatten_stored_side,
    looks_like_combo_label,
    status_from_kpi_maps,
    status_from_trend_maps,
)


def test_filter_path_label_is_combo() -> None:
    assert looks_like_combo_label(": Total : Prostate : Xofigo : Total : YTD")
    assert not looks_like_combo_label("Weekly")


def test_flatten_drops_null_warehouse_envelope() -> None:
    side = {
        "combo_id": "x",
        "error": None,
        "filter": ": Total",
        "row": None,
        "source": "none",
        "sql": {"ok": True},
        "values": {},
        "where_clause": None,
    }
    assert flatten_stored_side(side) == {}


def test_scheduled_trend_bare_scores_are_pass() -> None:
    actual = flatten_stored_side(
        {
            "combo_id": "x",
            "values": {"Weekly": 1, "Monthly": 1, "Quarterly": 1},
        }
    )
    expected = flatten_stored_side(
        {
            "combo_id": "x",
            "row": None,
            "source": "none",
            "sql": {"ok": True},
            "values": {},
            "where_clause": None,
        }
    )
    assert actual == {"Weekly": 1, "Monthly": 1, "Quarterly": 1}
    assert expected == {}
    assert status_from_trend_maps(actual) == "pass"
    assert status_from_kpi_maps(actual, expected) == "pass"


def test_headless_trend_check_scores_are_pass() -> None:
    values = {
        ": Total : Prostate : Xofigo : Total : YTD": {
            "Weekly": 1,
            "Monthly": 1,
            "Quarterly": 1,
            "Trend check": 1,
            "Trend check Weekly": 1,
            "Trend check Monthly": 1,
            "Trend check Quarterly": 1,
            "missing_periods": "None",
        },
        "Weekly": 1,
        "Monthly": 1,
        "Quarterly": 1,
        "Trend check": 1,
        "Trend check Weekly": 1,
        "Trend check Monthly": 1,
        "Trend check Quarterly": 1,
        "logs": ["START"],
        "missing_periods": "None",
        "script": "athena-prostate-activity-trend-check",
    }
    actual = flatten_stored_side({"source": "manual_headless", "values": values})
    expected = flatten_stored_side({"source": "manual_headless", "values": {}})
    assert "logs" not in actual
    assert "script" not in actual
    assert actual["Trend check"] == 1
    assert status_from_kpi_maps(actual, expected) == "pass"


def test_non_trend_one_sided_stays_pending() -> None:
    assert status_from_kpi_maps({"NBRx Total": 1871}, {}) == "pending"


def test_trend_fail_on_zero_score() -> None:
    assert status_from_kpi_maps({"Weekly": 1, "Monthly": 0, "Quarterly": 1}, {}) == "fail"
    assert status_from_kpi_maps({"Trend check": 0}, {}) == "fail"


def test_trend_error_none_sentinel_is_not_fail() -> None:
    """Playwright/Python often stores trend_error=\"None\" — treat as no error."""
    actual = flatten_stored_side(
        {
            "values": {
                "consecutive": True,
                "trend_error": "None",
                "Weekly": 1,
                "Monthly": 1,
                "Quarterly": 1,
                "grains": {
                    "Weekly": {"consecutive": True, "trend_error": "None"},
                    "Monthly": {"consecutive": True, "trend_error": None},
                },
            }
        }
    )
    assert actual.get("trend_error") is None
    assert actual["grains"]["Weekly"].get("trend_error") is None
    assert status_from_trend_maps(actual) == "pass"
    assert status_from_kpi_maps(actual, {}) == "pass"
