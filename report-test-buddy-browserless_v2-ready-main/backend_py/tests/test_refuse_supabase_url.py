from __future__ import annotations

import pytest

from rtb_backend.db import assert_not_supabase_database_url


def test_refuse_supabase_host():
    with pytest.raises(RuntimeError, match="Supabase"):
        assert_not_supabase_database_url(
            "postgresql://postgres:x@db.abcdefghijklmnop.supabase.co:5432/postgres"
        )


def test_allow_local():
    assert_not_supabase_database_url("postgresql://rtb_app:rtb@127.0.0.1:55432/rtb")
