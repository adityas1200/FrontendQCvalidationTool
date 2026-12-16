"""FE Run Detail parity: payload errors must derive as fail for Runs Checks."""

from rtb_backend.scenarios.result_status import _derived_result_status, _first_payload_error


def test_first_payload_error_ignores_filter_verification():
    assert _first_payload_error({"error": "filter verification failed"}) == ""
    assert _first_payload_error({"error": "reference filter verification failed"}) == ""
    assert _first_payload_error({"error": "login_blocked"}) == "login_blocked"
    assert _first_payload_error({"error": "browserless_http_408"}) == "browserless_http_408"


def test_derived_status_payload_error_is_fail_not_pending():
    # Stored pending + login_blocked (Run Detail shows fail; Checks must match).
    assert (
        _derived_result_status(
            {
                "status": "pending",
                "actual": {"error": "login_blocked", "values": {}},
                "expected": {"values": {}},
            }
        )
        == "fail"
    )
    # Expected-side browserless timeout with partial actual values.
    assert (
        _derived_result_status(
            {
                "status": "pending",
                "actual": {"values": {"TRx Total": 1}},
                "expected": {"error": "browserless_http_408", "values": {}},
            }
        )
        == "fail"
    )


def test_filter_verification_alone_does_not_force_fail():
    # Matching KPIs + filter verification noise stays pass (FE parity).
    assert (
        _derived_result_status(
            {
                "status": "pending",
                "actual": {
                    "error": "filter verification failed",
                    "values": {"TRx Total": 10},
                },
                "expected": {"values": {"TRx Total": 10}},
            }
        )
        == "pass"
    )
