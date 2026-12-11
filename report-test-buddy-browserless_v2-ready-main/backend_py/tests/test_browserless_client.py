"""Browserless token parity with playwright-runtime (query ?token=); mask in logs."""

from __future__ import annotations

import pytest

from rtb_backend.browserless.client import (
    FakeBrowserlessTransport,
    build_browserless_function_url,
    mask_browserless_url,
    post_function,
)


def test_mask_browserless_url_strips_query_token(monkeypatch):
    monkeypatch.setenv("BROWSERLESS_TOKEN", "super-secret-token")
    url = "https://browserless.example/function?token=super-secret-token&timeout=600000"
    masked = mask_browserless_url(url)
    assert "super-secret-token" not in masked
    assert "token=***" in masked


def test_build_url_matches_playwright_runtime_token_query():
    """Parity: playwright-runtime/index.ts buildBrowserlessFunctionUrl L138–149."""
    url = build_browserless_function_url(
        token="bl-token-xyz",
        env={
            "BROWSERLESS_HOST": "http://127.0.0.1:3000",
            "BROWSERLESS_OSS": "true",
            "BROWSERLESS_TIMEOUT_MS": "600000",
        },
    )
    assert url.startswith("http://127.0.0.1:3000/chromium/function?")
    assert "token=bl-token-xyz" in url
    assert "timeout=600000" in url
    assert "launch=" in url
    assert "super-secret" not in mask_browserless_url(url, token="bl-token-xyz")


def test_post_function_token_query_and_bearer_parity():
    """Parity with playwright-runtime: query token (L138–149) + Bearer (L165–177)."""
    fake = FakeBrowserlessTransport(payload={"data": "ok"})
    env = {
        "BROWSERLESS_HOST": "http://127.0.0.1:3000",
        "BROWSERLESS_TOKEN": "bl-token-xyz",
        "BROWSERLESS_OSS": "true",
    }
    out = post_function(
        code="module.exports=async()=>({ok:1})",
        context={"username": "u"},  # MSTR-style context — not Browserless token
        transport=fake,
        env=env,
    )
    assert out == {"data": "ok"}
    assert len(fake.calls) == 1
    call = fake.calls[0]
    # Query param (buildBrowserlessFunctionUrl)
    assert call["has_token_in_url"] is True
    assert "token=bl-token-xyz" in call["url"]
    # Bearer header kept — postBrowserless sends Authorization: Bearer (index.ts:169–171)
    assert call["has_auth_bearer"] is True
    assert "token" not in call["body_keys"]
    assert call["body_keys"] == ["code", "context"]
    assert "bl-token-xyz" not in call["url_masked"]


def test_post_function_masks_token_in_fetch_errors():
    class Boom(FakeBrowserlessTransport):
        def post_json(self, url, *, headers, body, timeout_s):
            raise ConnectionError(f"failed connecting to {url}")

    with pytest.raises(RuntimeError) as ei:
        post_function(
            code="x",
            transport=Boom(),
            env={
                "BROWSERLESS_HOST": "http://127.0.0.1:3000",
                "BROWSERLESS_TOKEN": "bl-secret-abc",
                "BROWSERLESS_OSS": "true",
            },
        )
    msg = str(ei.value)
    assert "bl-secret-abc" not in msg
    assert "token=***" in msg or "***" in msg
