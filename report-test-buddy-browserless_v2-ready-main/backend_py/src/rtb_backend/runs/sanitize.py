"""Strip secrets / unsafe URLs from runs & test_results payloads."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse, parse_qs

FORBIDDEN_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "password_secret_ref",
        "api_key",
        "api_key_secret_ref",
        "token_secret_ref",
        "ws_endpoint_secret_ref",
        "secret_ref",
        "secret",
        "screenshotb64",
        "screenshot_b64",
    }
)

# Allowlisted keys on runs.summary (document in TESTS_AND_RUNS_VIEW_POC_PLAN.md).
SUMMARY_ALLOWLIST = frozenset(
    {
        "pass",
        "fail",
        "pending",
        "total",
        "error",
        "errors",
        "failed_reports",
        "reports",
        "child_count",
        "cancelled",
        "cancelled_from",
        "in_progress",
        "source",
        "created_by",  # K3 audit — runs have no owner column; FE insert set none
        # Brand (workstream) fan-out: child report runs store parent id so Runs
        # can show one brand row instead of N separate screen runs.
        "parent_run_id",
        "concurrency",
        "schedule_id",
        "comparator",
    }
)

REPORT_SUMMARY_ALLOWLIST = frozenset({"status", "error", "pass", "fail", "pending", "name"})

ERROR_TEXT_KEYS = frozenset({"error", "errors", "message", "detail", "reason"})

_REDACT = "***"

# Ordered: more specific patterns first.
_SECRET_TEXT_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Connection URIs with credentials: scheme://user:pass@host
    re.compile(
        r"(?i)\b((?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp|https?)://)"
        r"[^\s/@:]+:[^\s/@]+@"
    ),
    # password=..., pwd=..., passwd=...
    re.compile(r"(?i)\b(password|passwd|pwd)\s*([:=])\s*([^\s,;\"']+)"),
    # api_key / token / secret / access_key assignments
    re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?key|secret[_-]?key|secret|token|auth[_-]?token)"
        r"\s*([:=])\s*([^\s,;\"']+)"
    ),
    # Bearer tokens
    re.compile(r"(?i)\b(Bearer)\s+([A-Za-z0-9\-._~+/]+=*)"),
    # AWS access key ids
    re.compile(r"\b((?:AKIA|ASIA)[A-Z0-9]{16})\b"),
    # JWT (three base64url segments)
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
)


def mask_secrets_in_text(text: str | None) -> str | None:
    """Mask credentials that may appear inside free-form error strings."""
    if text is None:
        return None
    if not isinstance(text, str):
        text = str(text)
    out = text
    # Connection strings: keep scheme, drop user:pass@
    out = _SECRET_TEXT_PATTERNS[0].sub(rf"\1{_REDACT}:{_REDACT}@", out)
    # password=... / token=... style
    out = _SECRET_TEXT_PATTERNS[1].sub(rf"\1\2{_REDACT}", out)
    out = _SECRET_TEXT_PATTERNS[2].sub(rf"\1\2{_REDACT}", out)
    # Bearer
    out = _SECRET_TEXT_PATTERNS[3].sub(rf"\1 {_REDACT}", out)
    # AWS key ids
    out = _SECRET_TEXT_PATTERNS[4].sub(_REDACT, out)
    # JWTs
    out = _SECRET_TEXT_PATTERNS[5].sub(_REDACT, out)
    return out


def _mask_error_value(value: Any) -> Any:
    """Recursively mask secret substrings in error-shaped values."""
    if isinstance(value, str):
        return mask_secrets_in_text(value)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if _is_forbidden_key(str(k)):
                continue
            out[str(k)] = _mask_error_value(v)
        return out
    if isinstance(value, list):
        return [_mask_error_value(v) for v in value]
    return value


def sanitize_payload(value: Any) -> Any:
    """Strip forbidden keys, then mask secrets in error-shaped fields."""
    return mask_error_fields(strip_forbidden(value))


def sanitize_text(value: Any) -> Any:
    """Mask secrets in a free-form string (analysis, messages). Non-strings unchanged."""
    if value is None:
        return None
    if isinstance(value, str):
        return mask_secrets_in_text(value)
    return value


def _is_forbidden_key(key: str) -> bool:
    k = str(key or "")
    if k in FORBIDDEN_KEYS:
        return True
    kl = k.lower()
    if kl.endswith("_secret_ref") or kl.endswith("secret_ref"):
        return True
    if "password" in kl and "secret" in kl:
        return True
    return False


def strip_forbidden(value: Any) -> Any:
    """Deep-copy-ish strip of forbidden keys only — do not transform KPI values.

    String leaves under error-shaped keys are masked via ``mask_error_fields``.
    Call ``mask_error_fields`` on API payloads that may carry free-form errors.
    """
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if _is_forbidden_key(str(k)):
                continue
            out[str(k)] = strip_forbidden(v)
        return out
    if isinstance(value, list):
        return [strip_forbidden(v) for v in value]
    return value


def mask_error_fields(value: Any) -> Any:
    """Walk a payload and mask secret substrings in error/errors/message fields."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            kl = str(k).lower()
            if kl in ERROR_TEXT_KEYS or kl.endswith("_error") or kl == "error" or kl == "errors":
                out[str(k)] = _mask_error_value(v)
            else:
                out[str(k)] = mask_error_fields(v)
        return out
    if isinstance(value, list):
        return [mask_error_fields(v) for v in value]
    return value


def allowlist_summary(summary: Any) -> dict[str, Any] | None:
    if summary is None:
        return None
    if not isinstance(summary, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in summary.items():
        if k not in SUMMARY_ALLOWLIST:
            continue
        if k == "reports" and isinstance(v, dict):
            reports: dict[str, Any] = {}
            for rid, meta in v.items():
                if isinstance(meta, dict):
                    cleaned: dict[str, Any] = {}
                    for mk, mv in meta.items():
                        if mk not in REPORT_SUMMARY_ALLOWLIST or _is_forbidden_key(mk):
                            continue
                        if mk == "error":
                            cleaned[mk] = _mask_error_value(mv)
                        else:
                            cleaned[mk] = strip_forbidden(mv)
                    reports[str(rid)] = cleaned
                else:
                    reports[str(rid)] = meta
            out["reports"] = reports
        elif k in ("error", "errors"):
            out[k] = _mask_error_value(strip_forbidden(v))
        else:
            out[k] = strip_forbidden(v)
    return out


def is_supabase_or_signed_url(url: str | None) -> bool:
    if not url:
        return False
    s = str(url).strip()
    low = s.lower()
    if "supabase.co" in low or "/storage/v1/" in low:
        return True
    try:
        parsed = urlparse(s)
        qs = parse_qs(parsed.query)
        signed_markers = (
            "token",
            "signature",
            "x-amz-signature",
            "x-amz-credential",
            "x-amz-security-token",
        )
        for key in qs:
            if key.lower() in signed_markers or key.lower().startswith("x-amz-"):
                return True
        if "sig=" in low or "x-amz-" in low:
            return True
    except Exception:
        if "sig=" in low or "x-amz-" in low:
            return True
    return False


def screenshot_view(url: str | None) -> dict[str, Any]:
    """K6: never return signed/Supabase URLs. Object keys → status only (bytes via result endpoint)."""
    if not url or not str(url).strip():
        return {
            "has_screenshot": False,
            "screenshot_available": False,
            "screenshot_url": None,
            "screenshot_status": None,
        }
    raw = str(url).strip()
    if is_supabase_or_signed_url(raw):
        return {
            "has_screenshot": True,
            "screenshot_available": False,
            "screenshot_url": None,
            "screenshot_status": "screenshot_expired",
        }
    # Object key (runs/.../x.png) — check store if available
    if raw.startswith("runs/") or raw.startswith("job-code/"):
        try:
            from rtb_backend.artifacts.store import get_artifact_store

            if not get_artifact_store().exists(raw):
                return {
                    "has_screenshot": True,
                    "screenshot_available": False,
                    "screenshot_url": None,
                    "screenshot_status": "screenshot_expired",
                }
        except Exception:
            return {
                "has_screenshot": True,
                "screenshot_available": False,
                "screenshot_url": None,
                "screenshot_status": "screenshot_expired",
            }
        return {
            "has_screenshot": True,
            "screenshot_available": True,
            "screenshot_url": None,  # never hand key/URL; use GET /test-results/{id}/screenshot
            "screenshot_status": "available",
        }
    # Legacy non-key paths (cannot stream) → expired
    return {
        "has_screenshot": True,
        "screenshot_available": False,
        "screenshot_url": None,
        "screenshot_status": "screenshot_expired",
    }
