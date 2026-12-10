from __future__ import annotations

import pytest

from tests.conftest import assert_safe_test_database_url


def test_refuse_port_5433():
    with pytest.raises(RuntimeError, match="5433"):
        assert_safe_test_database_url("postgresql://rtb_app:x@127.0.0.1:5433/rtb")


def test_refuse_remote_host():
    with pytest.raises(RuntimeError, match="localhost"):
        assert_safe_test_database_url("postgresql://rtb_app:x@galaxy.example:5432/rtb")
