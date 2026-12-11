"""AI SDK UI message stream v1 SSE emitter (parity with toUIMessageStreamResponse)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterable, Iterator
from typing import Any

UI_STREAM_HEADERS = {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "x-vercel-ai-ui-message-stream": "v1",
    "x-accel-buffering": "no",
}

KEEPALIVE_COMMENT = ": keepalive\n\n"


def format_sse_chunk(part: dict[str, Any]) -> str:
    return f"data: {json.dumps(part, separators=(',', ':'), ensure_ascii=False)}\n\n"


def format_sse_done() -> str:
    return "data: [DONE]\n\n"


def iter_ui_message_sse(
    chunks: Iterable[dict[str, Any]],
    *,
    include_done: bool = True,
) -> Iterator[str]:
    for part in chunks:
        yield format_sse_chunk(part)
    if include_done:
        yield format_sse_done()


def text_only_stream(message_id: str, text: str) -> list[dict[str, Any]]:
    tid = f"{message_id}-text"
    return [
        {"type": "start", "messageId": message_id},
        {"type": "start-step"},
        {"type": "text-start", "id": tid},
        {"type": "text-delta", "id": tid, "delta": text},
        {"type": "text-end", "id": tid},
        {"type": "finish-step"},
        {"type": "finish", "finishReason": "stop"},
    ]


def reasoning_stream(message_id: str, reasoning: str, text: str) -> list[dict[str, Any]]:
    rid = f"{message_id}-reason"
    tid = f"{message_id}-text"
    return [
        {"type": "start", "messageId": message_id},
        {"type": "start-step"},
        {"type": "reasoning-start", "id": rid},
        {"type": "reasoning-delta", "id": rid, "delta": reasoning},
        {"type": "reasoning-end", "id": rid},
        {"type": "text-start", "id": tid},
        {"type": "text-delta", "id": tid, "delta": text},
        {"type": "text-end", "id": tid},
        {"type": "finish-step"},
        {"type": "finish", "finishReason": "stop"},
    ]


def propose_script_stream(
    message_id: str,
    *,
    tool_call_id: str,
    input_obj: dict[str, Any],
    output_obj: dict[str, Any],
    text: str = "Proposed a script correction.",
) -> list[dict[str, Any]]:
    tid = f"{message_id}-text"
    return [
        {"type": "start", "messageId": message_id},
        {"type": "start-step"},
        {
            "type": "tool-input-start",
            "toolCallId": tool_call_id,
            "toolName": "proposeScript",
            "title": "Script correction",
        },
        {
            "type": "tool-input-available",
            "toolCallId": tool_call_id,
            "toolName": "proposeScript",
            "input": input_obj,
            "title": "Script correction",
        },
        {
            "type": "tool-output-available",
            "toolCallId": tool_call_id,
            "output": output_obj,
        },
        {"type": "text-start", "id": tid},
        {"type": "text-delta", "id": tid, "delta": text},
        {"type": "text-end", "id": tid},
        {"type": "finish-step"},
        {"type": "finish", "finishReason": "stop"},
    ]


def error_stream(error_text: str) -> list[dict[str, Any]]:
    return [
        {"type": "start"},
        {"type": "error", "errorText": error_text},
        {"type": "finish", "finishReason": "error"},
    ]


async def async_sse_with_keepalive(
    chunks: Iterable[dict[str, Any]],
    *,
    keepalive_s: float = 15.0,
    abort_check=None,
) -> AsyncIterator[bytes]:
    """Yield SSE bytes; insert keepalive comments every keepalive_s between chunks if slow.

    For tests/fakes, chunks are emitted immediately; keepalive is still yielded
    between batches when the producer awaits. abort_check() → True stops early.
    """
    import asyncio

    last = asyncio.get_event_loop().time()
    for part in chunks:
        if abort_check and abort_check():
            yield format_sse_chunk({"type": "abort", "reason": "client_disconnect"}).encode("utf-8")
            return
        now = asyncio.get_event_loop().time()
        if now - last >= keepalive_s:
            yield KEEPALIVE_COMMENT.encode("utf-8")
            last = now
        yield format_sse_chunk(part).encode("utf-8")
        last = asyncio.get_event_loop().time()
    yield format_sse_done().encode("utf-8")
