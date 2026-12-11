"""Slice 1: LLM client + fake transport + secret masker (zero outbound)."""

from __future__ import annotations

import logging

import pytest

from rtb_backend.llm.client import call_agent
from rtb_backend.llm.fake import FakeLlmTransport
from rtb_backend.llm.urls import (
    DEFAULT_ANTHROPIC_FETCH_TIMEOUT_MS,
    DEFAULT_MODEL,
    anthropic_messages_url,
    resolve_claude_model,
)
from rtb_backend.runs.sanitize import mask_secrets_in_text


def test_anthropic_messages_url_shapes():
    assert anthropic_messages_url({"ANTHROPIC_BASE_URL": "https://chat.example/anthropic"}) == (
        "https://chat.example/anthropic/v1/messages"
    )
    assert anthropic_messages_url({"ANTHROPIC_BASE_URL": "https://x/v1"}) == "https://x/v1/messages"
    assert (
        anthropic_messages_url({"ANTHROPIC_BASE_URL": "https://x/v1/messages"})
        == "https://x/v1/messages"
    )


def test_resolve_claude_model_parity():
    assert resolve_claude_model(None, env={}) == DEFAULT_MODEL
    assert resolve_claude_model("claude-opus-4", env={}) == "claude-opus-4"
    assert resolve_claude_model("gpt-x", env={}) == DEFAULT_MODEL
    assert resolve_claude_model("claude-opus-4", env={"CLAUDE_MODEL": "claude-from-env"}) == (
        "claude-from-env"
    )


def test_call_agent_uses_fake_transport_no_prompt_in_call_log(caplog):
    fake = FakeLlmTransport(response_text="ok-reply")
    env = {
        "ANTHROPIC_API_KEY": "sk-test-not-real",
        "ANTHROPIC_BASE_URL": "https://llm.test.invalid/anthropic",
        "ANTHROPIC_FETCH_TIMEOUT_MS": str(DEFAULT_ANTHROPIC_FETCH_TIMEOUT_MS),
    }
    with caplog.at_level(logging.INFO, logger="rtb.llm"):
        out = call_agent(
            agent_key="heal",
            messages=[
                {"role": "system", "content": "SECRET_PROMPT_SYSTEM"},
                {"role": "user", "content": "SECRET_PROMPT_USER"},
            ],
            transport=fake,
            env=env,
            max_tokens=1,
        )
    assert out == "ok-reply"
    assert len(fake.calls) == 1
    assert fake.calls[0]["has_api_key"] is True
    assert fake.calls[0]["max_tokens"] == 1
    joined = " ".join(r.getMessage() for r in caplog.records)
    assert "SECRET_PROMPT" not in joined
    assert "sk-test-not-real" not in joined


def test_call_agent_retries_then_succeeds(monkeypatch):
    fake = FakeLlmTransport(response_text="after-retry", fail_times=2)
    monkeypatch.setattr("rtb_backend.llm.client.time.sleep", lambda _s: None)
    out = call_agent(
        agent_key="analyze",
        messages=[{"role": "user", "content": "hi"}],
        transport=fake,
        env={"ANTHROPIC_API_KEY": "k", "ANTHROPIC_BASE_URL": "https://x.invalid/anthropic"},
        max_tokens=8,
    )
    assert out == "after-retry"
    assert len(fake.calls) == 3


def test_call_agent_missing_key():
    with pytest.raises(RuntimeError, match="missing_anthropic_api_key"):
        call_agent(
            agent_key="heal",
            messages=[{"role": "user", "content": "x"}],
            transport=FakeLlmTransport(),
            env={},
        )


def test_mask_secrets_in_text_common_shapes():
    assert "sk-live" not in (mask_secrets_in_text("api_key=sk-live-abc") or "")
    assert "Bearer ***" in (mask_secrets_in_text("Authorization: Bearer abc.def.ghi") or "")
    masked = mask_secrets_in_text("postgres://u:p@host/db") or ""
    assert "u:p@" not in masked
