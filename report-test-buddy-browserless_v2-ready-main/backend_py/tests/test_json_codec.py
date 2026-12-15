"""Warehouse connector JSON normalization and HTTP transport log safety (fakes only)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import logging

import pytest

from rtb_backend.json_codec import json_dumps, normalize_warehouse_result, snowflake_scalar
from rtb_backend.logging_config import configure_api_logging, configure_worker_logging


@pytest.mark.parametrize(
    ("raw", "stored", "deno_number"),
    [
        (Decimal("1.2E+5"), "120000", 120000.0),
        (Decimal("10.250"), "10.250", 10.25),
        (Decimal("-0.5"), "-0.5", -0.5),
    ],
)
def test_decimal_is_fixed_point_rest_text_and_deno_tonum_compatible(raw, stored, deno_number):
    assert snowflake_scalar(raw) == stored
    # Exact Deno `toNum`: parseFloat(String(v).replace(/[^0-9.\-]/g, ""))
    assert float("".join(ch for ch in stored if ch in "0123456789.-")) == deno_number


def test_warehouse_native_date_time_become_iso_text_recursively():
    value = {
        "d": date(2026, 12, 14),
        "ntz": datetime(2026, 12, 14, 9, 8, 7, 123456),
        "tz": datetime(2026, 12, 14, 9, 8, 7, tzinfo=timezone.utc),
        "nested": [Decimal("10.250")],
    }
    assert normalize_warehouse_result(value) == {
        "d": "2026-12-14",
        "ntz": "2026-12-14T09:08:07.123456",
        "tz": "2026-12-14T09:08:07+00:00",
        "nested": ["10.250"],
    }
    assert json_dumps(value) == (
        '{"d": "2026-12-14", "ntz": "2026-12-14T09:08:07.123456", '
        '"tz": "2026-12-14T09:08:07+00:00", "nested": ["10.250"]}'
    )


def test_json_codec_rejects_unknown_object_instead_of_default_str():
    with pytest.raises(TypeError, match="object"):
        json_dumps({"x": object()})


@pytest.mark.parametrize("setup", [configure_api_logging, configure_worker_logging])
def test_http_transport_info_url_with_token_is_not_emitted(caplog, setup):
    token = "fake-browserless-token-must-not-log"
    setup()
    caplog.set_level(logging.INFO)
    logging.getLogger("httpx").info("HTTP Request: GET http://browserless/function?token=%s", token)
    logging.getLogger("httpcore").info("GET /function?token=%s", token)
    logging.getLogger("rtb.test").info("application info remains visible")
    assert token not in caplog.text
    assert "application info remains visible" in caplog.text
