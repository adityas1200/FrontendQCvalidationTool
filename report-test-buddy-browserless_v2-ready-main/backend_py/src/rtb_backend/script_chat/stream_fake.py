"""Fake stream producer for pytest — never calls outbound LLM."""

from __future__ import annotations

from typing import Any, Callable

from rtb_backend.script_chat.sse import (
    error_stream,
    propose_script_stream,
    reasoning_stream,
    text_only_stream,
)

_StreamOverride = Callable[..., list[dict[str, Any]]] | None
_stream_override: _StreamOverride = None


def set_script_chat_stream_override(fn: _StreamOverride) -> None:
    global _stream_override
    _stream_override = fn


def clear_script_chat_stream_override() -> None:
    set_script_chat_stream_override(None)


def default_fake_chunks(
    *,
    kind: str = "text",
    message_id: str = "msg_fake",
    text: str = "Hello from script agent.",
    code: str | None = None,
    base_code: str | None = None,
    explanation: str = "Test picker",
) -> list[dict[str, Any]]:
    if kind == "error":
        return error_stream(text or "Anthropic AI returned 502.")
    if kind == "reasoning":
        return reasoning_stream(message_id, "Checking selectByLabel…", text)
    if kind == "propose":
        out = {
            "code": code or "export default async ({ page }) => {};",
            "baseCode": base_code or "OLD",
            "explanation": explanation,
        }
        return propose_script_stream(
            message_id,
            tool_call_id="call_propose_fake",
            input_obj={"edits": [{"original": "a", "replacement": "b"}], "explanation": explanation},
            output_obj=out,
        )
    return text_only_stream(message_id, text)


def produce_chat_chunks(**kwargs: Any) -> list[dict[str, Any]]:
    if _stream_override is not None:
        return _stream_override(**kwargs)
    return default_fake_chunks(
        kind=str(kwargs.get("kind") or "text"),
        message_id=str(kwargs.get("message_id") or "msg_fake"),
        text=str(kwargs.get("text") or "Hello from script agent."),
        code=kwargs.get("code"),
        base_code=kwargs.get("base_code"),
        explanation=str(kwargs.get("explanation") or "Test picker"),
    )
