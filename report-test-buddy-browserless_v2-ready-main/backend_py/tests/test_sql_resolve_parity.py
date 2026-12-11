from __future__ import annotations

import json
from pathlib import Path

import pytest

from rtb_backend.errors import ApiError
from rtb_backend.warehouse.sql_resolve import resolve_warehouse_sql


FIXTURE_PATH = Path(__file__).parent / "fixtures" / "sql_resolve_parity.json"


@pytest.fixture(autouse=True)
def clean_auth_tables() -> None:
    """Keep this pure resolver test out of the shared DB/app autouse fixture."""


def _load_cases() -> list[dict]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", _load_cases(), ids=lambda c: c["name"])
def test_resolve_warehouse_sql_matches_deno_fixtures(case: dict) -> None:
    result = resolve_warehouse_sql(
        case["sql"],
        filters=case["filters"],
        filter_pairs=case["filter_pairs"],
        where_clause=case["where_clause"],
    )

    assert result["resolved_sql"] == case["expected_resolved_sql"]
    assert result["filter_table_alias"] == case["expected_alias"]


@pytest.mark.parametrize("value", ["x;y", "x--y", "x/*y"])
def test_rejects_dangerous_filter_pair_values(value: str) -> None:
    with pytest.raises(ApiError) as err:
        resolve_warehouse_sql(
            "SELECT * FROM t",
            filters=None,
            filter_pairs=[{"be": "REGION", "value": value}],
            where_clause="",
        )

    assert err.value.status_code == 400
    assert err.value.error == "sql_rejected"


@pytest.mark.parametrize("where_clause", ["REGION = 'x;y'", "REGION = 'x--y'", "REGION = 'x/*y'"])
def test_rejects_dangerous_where_clause(where_clause: str) -> None:
    with pytest.raises(ApiError) as err:
        resolve_warehouse_sql(
            "SELECT * FROM t",
            filters=None,
            filter_pairs=[],
            where_clause=where_clause,
        )

    assert err.value.status_code == 400
    assert err.value.error == "sql_rejected"


def test_obrien_filter_value_still_escapes_like_deno() -> None:
    result = resolve_warehouse_sql(
        "SELECT * FROM t",
        filters=None,
        filter_pairs=[{"be": "nm", "value": "O'Brien"}],
        where_clause="",
    )

    assert result["resolved_sql"] == "SELECT * FROM t WHERE \"t\".\"nm\" = 'O''Brien' "


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM t WHERE id = 1",
        "SELECT 1; DROP TABLE t",
        "INSERT INTO t VALUES (1)",
    ],
)
def test_rejects_non_readonly_sql_before_db(sql: str) -> None:
    with pytest.raises(ApiError) as err:
        resolve_warehouse_sql(
            sql,
            filters=None,
            filter_pairs=[],
            where_clause="",
        )

    assert err.value.status_code == 400
    assert err.value.error == "sql_rejected"
