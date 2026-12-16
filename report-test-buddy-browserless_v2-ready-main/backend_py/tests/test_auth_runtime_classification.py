"""Deno extraction-outcome parity for report-login classification (fakes only)."""

from __future__ import annotations

from rtb_backend.jobs.persist_manual_run import looks_like_login_failure
from rtb_backend.jobs.playwright_runtime import _looks_like_login_failure as job_looks_like_login_failure
from rtb_backend.script_gen.extraction_outcome import classify_runtime_payload


def test_kpi_values_title_and_non_login_url_do_not_trigger_auth_failure():
    payload = {
        "ok": True,
        "url": "https://report.example/dossier/login-performance",
        "extracted": {
            "ok": True,
            "result": {"kpis": {"Login Conversion": 12, "Title": "Login overview"}},
            "values": {"Login-related KPI": "sign-in complete"},
        },
    }
    out = classify_runtime_payload(payload)
    assert out["category"] == "pass"
    assert out["auth_failure"] is False
    assert looks_like_login_failure(payload) is False


def test_login_failed_error_is_structured_auth_failure():
    out = classify_runtime_payload({"ok": False, "error": "LOGIN_FAILED: credentials rejected"})
    assert out["category"] == "auth_failure"
    assert out["auth_failure"] is True
    assert looks_like_login_failure({"ok": False, "error": "LOGIN_FAILED: credentials rejected"})


def test_final_auth_login_path_is_structured_auth_failure():
    out = classify_runtime_payload({"ok": True, "url": "https://report.example/auth/ui/loginPage"})
    assert out["category"] == "auth_failure"
    assert out["auth_failure"] is True


def test_timeout_wins_over_login_words_inside_values():
    payload = {
        "ok": False,
        "error": "BROWSERLESS_TIMEOUT",
        "extracted": {"values": {"Login KPI": "login"}},
    }
    out = classify_runtime_payload(payload)
    assert out["category"] == "browserless_timeout"
    assert out["auth_failure"] is False


def test_date_template_timings_login_is_not_job_login_failure():
    """Refresh-date scripts always emit timings.login; that must not abort the job."""
    payload = {
        "ok": True,
        "error": None,
        "url": "https://mstr-qa.example/MicroStrategyLibrarySTD/app/ABC/123/K53--K46",
        "result": {
            "Claims ME": "01/15/2026",
            "Sales (NBRx)": "01/14/2026",
            "timings": {"login": 8120, "load": 4100, "filters": 0, "data_ready": 900, "extract": 600},
        },
        "screenshot": "aaa",
    }
    assert job_looks_like_login_failure(payload) is False
    assert looks_like_login_failure(payload) is False


def test_nested_login_failed_result_is_job_login_failure():
    payload = {
        "ok": True,
        "error": None,
        "url": "https://mstr-qa.example/MicroStrategyLibrarySTD/auth/ui/loginPage",
        "result": {"ok": False, "error": "LOGIN_FAILED", "message": "Still on login page after submitting credentials"},
    }
    assert job_looks_like_login_failure(payload) is True
