import pytest

from tests.conftest import assert_safe_test_database_url


def test_refuse_truncate_guard_on_demo_db_name():
    with pytest.raises(RuntimeError, match="rtb_test"):
        assert_safe_test_database_url(
            "postgresql://rtb_app:rtb@127.0.0.1:55432/rtb",
            require_test_db=True,
        )


def test_allow_rtb_test_db_name():
    assert_safe_test_database_url(
        "postgresql://rtb_app:rtb@127.0.0.1:55432/rtb_test",
        require_test_db=True,
    )


def test_still_refuse_5433():
    with pytest.raises(RuntimeError, match="5433"):
        assert_safe_test_database_url(
            "postgresql://rtb_app:rtb@127.0.0.1:5433/rtb_test",
            require_test_db=True,
        )
