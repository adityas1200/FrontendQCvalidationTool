"""JSON-safe values for persistence of warehouse and run-result payloads.

Deno receives Snowflake REST rowset values as JSON. Python's connector instead yields
native Decimal/date/datetime instances.  Convert those at the boundary so JSONB stores a
Deno-like JSON value and never uses ``default=str`` (which would store e.g.
``Decimal('10.250')`` rather than ``"10.250"``).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
import json


def snowflake_scalar(value: Any) -> Any:
    """Adapt a Snowflake connector scalar to JSON-compatible, REST-like text.

    Decimal retains fixed-point scale and never switches to scientific notation.  Deno
    does not configure DATE/TIMESTAMP output formats or decode row type metadata, so ISO
    text is the documented fallback for native Python date/datetime values.
    """
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def json_value(value: Any) -> Any:
    """Recursively make a result/run/job value JSON-compatible.

    Warehouse scalar normalization is applied recursively as a defensive last boundary:
    connector output should already be normalized, but no Decimal/date/datetime can reach
    a JSONB write if an override or future connector path bypasses it.
    """
    value = snowflake_scalar(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value]
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def json_dumps(value: Any, **kwargs: Any) -> str:
    """Serialize a result/run/job value after strict recursive normalization."""
    return json.dumps(json_value(value), **kwargs)


def normalize_warehouse_result(value: Any) -> Any:
    """Public connector-boundary normalization for Snowflake rows/scalars."""
    return json_value(value)
