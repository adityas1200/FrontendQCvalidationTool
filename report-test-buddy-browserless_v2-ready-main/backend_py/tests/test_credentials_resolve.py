"""Slice 2: Snowflake + MSTR credential resolution parity (fakes / lookup only)."""

from __future__ import annotations

import pytest

from rtb_backend.credentials.resolve import resolve_mstr_secret, resolve_snowflake_secret


def test_snowflake_approved_env_ok():
    lookup = lambda n: {"SNOWFLAKE_PASSWORD": "pw-from-env", "SNOWFLAKE_SECRET_REFS": ""}.get(n)
    assert resolve_snowflake_secret("SNOWFLAKE_PASSWORD", "password", lookup) == "pw-from-env"


def test_snowflake_approved_extra_ref():
    env = {
        "SNOWFLAKE_SECRET_REFS": "WH_PASS_A, WH_TOKEN_B",
        "WH_PASS_A": "secret-a",
        "WH_TOKEN_B": "tok-b",
    }
    lookup = lambda n: env.get(n)
    assert resolve_snowflake_secret("WH_PASS_A", "password", lookup) == "secret-a"
    assert resolve_snowflake_secret("WH_TOKEN_B", "token", lookup) == "tok-b"


def test_snowflake_approved_missing_env_raises():
    lookup = lambda n: {"SNOWFLAKE_SECRET_REFS": ""}.get(n)
    with pytest.raises(RuntimeError, match="unavailable"):
        resolve_snowflake_secret("SNOWFLAKE_PASSWORD", "password", lookup)


def test_snowflake_password_literal_when_not_env_name():
    lookup = lambda _n: None
    assert resolve_snowflake_secret("literal-pass!", "password", lookup) == "literal-pass!"


def test_snowflake_token_literal_rejected():
    lookup = lambda _n: None
    with pytest.raises(RuntimeError, match="not approved"):
        resolve_snowflake_secret("literal-token", "token", lookup)


def test_snowflake_unapproved_env_name_rejected():
    """ENV_NAME pattern that is not on the allowlist must not be read."""
    env = {"OTHER_SECRET": "should-not-leak"}
    lookup = lambda n: env.get(n)
    with pytest.raises(RuntimeError, match="not approved"):
        resolve_snowflake_secret("OTHER_SECRET", "password", lookup)


def test_snowflake_empty_ref():
    assert resolve_snowflake_secret(None, "password", lambda _n: None) is None
    assert resolve_snowflake_secret("", "password", lambda _n: None) is None


def test_mstr_env_name_ok():
    lookup = lambda n: {"MSTR_PASS": "mstr-from-env"}.get(n)
    assert resolve_mstr_secret("MSTR_PASS", lookup) == "mstr-from-env"


def test_mstr_env_name_missing_raises():
    """L6: env-name pattern but env var missing → unavailable (not silent literal)."""
    with pytest.raises(RuntimeError, match="unavailable"):
        resolve_mstr_secret("MSTR_PASS", lambda _n: None)


def test_mstr_literal_password():
    lookup = lambda _n: None
    assert resolve_mstr_secret("plain-password-value", lookup) == "plain-password-value"


def test_mstr_empty():
    assert resolve_mstr_secret(None, lambda _n: None) is None
    assert resolve_mstr_secret("", lambda _n: None) is None
