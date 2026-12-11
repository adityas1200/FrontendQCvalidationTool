"""Reject secret-like keys in job payloads (ids only)."""

from __future__ import annotations

from typing import Any

from rtb_backend.errors import ApiError

FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "password_secret_ref",
        "temporary_password",
        "current_password",
        "new_password",
        "api_key",
        "api_key_secret_ref",
        "token",
        "token_secret_ref",
        "access_token",
        "refresh_token",
        "secret",
        "secret_ref",
        "private_key",
        "pem",
        "prompt",
        "messages",
        "system",
        "system_instruction",
        "authorization",
        "browserless_token",
        "screenshotb64",
        "screenshot_b64",
    }
)

_FORBIDDEN_SUBSTR = (
    "password",
    "secret",
    "token",
    "private_key",
    "pem",
    "prompt",
    "api_key",
)


def _bad_key(key: str) -> bool:
    kl = key.lower()
    if kl in FORBIDDEN_PAYLOAD_KEYS:
        return True
    return any(s in kl for s in _FORBIDDEN_SUBSTR)


def assert_payload_ids_only(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Raise ApiError if payload contains secret-like keys (recursive)."""
    data = payload or {}
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_job_payload")

    def walk(obj: Any, path: str) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                ks = str(k)
                if _bad_key(ks):
                    raise ApiError(400, "job_payload_secret_key")
                walk(v, f"{path}.{ks}" if path else ks)
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                walk(v, f"{path}[{i}]")

    walk(data, "")
    return data


def payload_has_secret_like_keys(payload: dict[str, Any] | None) -> bool:
    try:
        assert_payload_ids_only(payload)
        return False
    except ApiError:
        return True
