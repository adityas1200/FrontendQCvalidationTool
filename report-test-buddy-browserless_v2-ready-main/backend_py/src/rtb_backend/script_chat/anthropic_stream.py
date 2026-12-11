"""True Anthropic Messages API streaming (SSE) — tokens as they arrive.

Not buffered: each ``content_block_delta`` / ``text_delta`` is yielded immediately.
Uses ``ANTHROPIC_BASE_URL`` (Magentic or Anthropic). No Lovable headers.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import AsyncIterator, Iterator
from typing import Any, Protocol

from rtb_backend.llm.urls import (
    anthropic_fetch_timeout_ms,
    anthropic_messages_url,
    resolve_claude_model,
)
from rtb_backend.runs.sanitize import mask_secrets_in_text

_log = logging.getLogger("rtb.script_chat.stream")

MAX_TOOL_STEPS = 12

SCRIPT_CHAT_TOOLS: list[dict[str, Any]] = [
    {
        "name": "getHelper",
        "description": (
            "Return the FULL exact source of one helper from the live editor script "
            "(e.g. selectByLabel, scrapeOnce)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "lookupScript",
        "description": (
            "Search the FULL live editor script for a short query and return exact "
            "source snippets to copy into proposeScript.original."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "proposeScript",
        "description": (
            "Propose exact search-and-replace edits to the live editor script. "
            "Does not save or run code."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "edits": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "original": {"type": "string"},
                            "replacement": {"type": "string"},
                        },
                        "required": ["original", "replacement"],
                        "additionalProperties": False,
                    },
                },
                "explanation": {"type": "string"},
            },
            "required": ["edits", "explanation"],
            "additionalProperties": False,
        },
    },
]


class StreamLlmTransport(Protocol):
    """Yields raw Anthropic SSE event dicts (parsed ``data:`` JSON)."""

    def stream_messages(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any],
        timeout_s: float,
    ) -> Iterator[dict[str, Any]]:
        ...


class HttpxStreamLlmTransport:
    """POST ``stream: true`` and yield Anthropic SSE JSON events as they arrive."""

    def stream_messages(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any],
        timeout_s: float,
    ) -> Iterator[dict[str, Any]]:
        import httpx

        stream_body = {**body, "stream": True}
        with httpx.Client(timeout=timeout_s) as client:
            with client.stream("POST", url, headers=headers, json=stream_body) as resp:
                if resp.status_code >= 400:
                    err_text = ""
                    try:
                        err_text = resp.read().decode("utf-8", errors="replace")[:500]
                    except Exception:
                        pass
                    yield {
                        "type": "error",
                        "status": resp.status_code,
                        "error": err_text or f"anthropic_http_{resp.status_code}",
                    }
                    return
                event_type = ""
                data_lines: list[str] = []
                for line in resp.iter_lines():
                    if line is None:
                        continue
                    if line.startswith("event:"):
                        event_type = line[6:].strip()
                        continue
                    if line.startswith("data:"):
                        data_lines.append(line[5:].lstrip())
                        continue
                    if line == "" and data_lines:
                        raw = "\n".join(data_lines)
                        data_lines = []
                        if raw.strip() == "[DONE]":
                            return
                        try:
                            payload = json.loads(raw)
                        except json.JSONDecodeError:
                            event_type = ""
                            continue
                        if isinstance(payload, dict):
                            if event_type and "type" not in payload:
                                payload = {**payload, "type": event_type}
                            yield payload
                        event_type = ""


class ScriptedStreamLlmTransport:
    """Pytest fake: each ``stream_messages`` call consumes the next scripted step.

    A step is a list of Anthropic-shaped SSE event dicts. Used for multi-step tool tests.
    """

    def __init__(self, steps: list[list[dict[str, Any]]]) -> None:
        self.steps = list(steps)
        self.calls: list[dict[str, Any]] = []
        self._i = 0

    def stream_messages(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any],
        timeout_s: float,
    ) -> Iterator[dict[str, Any]]:
        self.calls.append(
            {
                "url": url,
                "message_count": len(body.get("messages") or []),
                "has_tools": bool(body.get("tools")),
                "step_index": self._i,
            }
        )
        if self._i >= len(self.steps):
            yield {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn"},
            }
            yield {"type": "message_stop"}
            return
        step = self.steps[self._i]
        self._i += 1
        yield from step


_stream_transport_override: StreamLlmTransport | None = None


def set_stream_llm_transport(transport: StreamLlmTransport | None) -> None:
    global _stream_transport_override
    _stream_transport_override = transport


def clear_stream_llm_transport() -> None:
    set_stream_llm_transport(None)


def get_stream_llm_transport() -> StreamLlmTransport:
    return _stream_transport_override or HttpxStreamLlmTransport()


def build_messages_body(
    *,
    system: str,
    messages: list[dict[str, Any]],
    model: str | None = None,
    max_tokens: int = 8192,
    env: dict[str, str] | None = None,
) -> tuple[str, dict[str, str], dict[str, Any], float]:
    lookup = env if env is not None else dict(os.environ)
    api_key = (lookup.get("ANTHROPIC_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("missing_anthropic_api_key")
    url = anthropic_messages_url(lookup)
    timeout_s = anthropic_fetch_timeout_ms(lookup) / 1000.0
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    body: dict[str, Any] = {
        "model": model or resolve_claude_model(env=lookup),
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "system": system,
        "messages": messages,
        "tools": SCRIPT_CHAT_TOOLS,
    }
    return url, headers, body, timeout_s


def parse_streamed_assistant_turn(
    events: Iterator[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str | None, list[dict[str, Any]]]:
    """Consume one Anthropic stream turn.

    Returns (content_blocks, stop_reason, ui_delta_events_emitted_inline).
    Callers that need true incremental UI should use ``iter_turn_with_ui`` instead.
    """
    blocks: dict[int, dict[str, Any]] = {}
    stop_reason: str | None = None
    for ev in events:
        t = ev.get("type")
        if t == "error":
            raise RuntimeError(mask_secrets_in_text(str(ev.get("error") or "stream_error")))
        if t == "content_block_start":
            idx = int(ev.get("index") or 0)
            block = ev.get("content_block") or {}
            blocks[idx] = dict(block)
            if blocks[idx].get("type") == "tool_use":
                blocks[idx]["input_json"] = ""
            continue
        if t == "content_block_delta":
            idx = int(ev.get("index") or 0)
            delta = ev.get("delta") or {}
            b = blocks.setdefault(idx, {"type": "text", "text": ""})
            if delta.get("type") == "text_delta":
                b["type"] = "text"
                b["text"] = str(b.get("text") or "") + str(delta.get("text") or "")
            elif delta.get("type") == "input_json_delta":
                b["type"] = "tool_use"
                b["input_json"] = str(b.get("input_json") or "") + str(
                    delta.get("partial_json") or ""
                )
            continue
        if t == "content_block_stop":
            idx = int(ev.get("index") or 0)
            b = blocks.get(idx)
            if b and b.get("type") == "tool_use" and "input_json" in b:
                raw = b.pop("input_json") or "{}"
                try:
                    b["input"] = json.loads(raw) if raw.strip() else {}
                except json.JSONDecodeError:
                    b["input"] = {}
            continue
        if t == "message_delta":
            stop_reason = (ev.get("delta") or {}).get("stop_reason") or stop_reason
            continue
        if t == "message_stop":
            break
    ordered = [blocks[i] for i in sorted(blocks)]
    return ordered, stop_reason, []


def iter_turn_ui_and_blocks(
    events: Iterator[dict[str, Any]],
    *,
    message_id: str,
    text_id: str,
) -> Iterator[tuple[str, Any]]:
    """Yield ``(\"ui\", chunk)`` incrementally and finally ``(\"done\", (blocks, stop_reason))``.

    Text tokens are emitted as UI ``text-delta`` as soon as Anthropic sends them.
    """
    blocks: dict[int, dict[str, Any]] = {}
    stop_reason: str | None = None
    text_started = False
    tool_ui_started: set[str] = set()

    for ev in events:
        t = ev.get("type")
        if t == "error":
            yield (
                "ui",
                {
                    "type": "error",
                    "errorText": mask_secrets_in_text(str(ev.get("error") or "stream_error")),
                },
            )
            yield ("done", ([], "error"))
            return
        if t == "content_block_start":
            idx = int(ev.get("index") or 0)
            block = dict(ev.get("content_block") or {})
            blocks[idx] = block
            if block.get("type") == "tool_use":
                blocks[idx]["input_json"] = ""
                tid = str(block.get("id") or f"tool_{idx}")
                name = str(block.get("name") or "tool")
                if tid not in tool_ui_started:
                    tool_ui_started.add(tid)
                    yield (
                        "ui",
                        {
                            "type": "tool-input-start",
                            "toolCallId": tid,
                            "toolName": name,
                            "title": name,
                        },
                    )
            elif block.get("type") == "text" and not text_started:
                text_started = True
                yield ("ui", {"type": "text-start", "id": text_id})
            continue
        if t == "content_block_delta":
            idx = int(ev.get("index") or 0)
            delta = ev.get("delta") or {}
            b = blocks.setdefault(idx, {"type": "text", "text": ""})
            if delta.get("type") == "text_delta":
                piece = str(delta.get("text") or "")
                b["type"] = "text"
                b["text"] = str(b.get("text") or "") + piece
                if not text_started:
                    text_started = True
                    yield ("ui", {"type": "text-start", "id": text_id})
                if piece:
                    yield ("ui", {"type": "text-delta", "id": text_id, "delta": piece})
            elif delta.get("type") == "input_json_delta":
                b["type"] = "tool_use"
                b["input_json"] = str(b.get("input_json") or "") + str(
                    delta.get("partial_json") or ""
                )
            continue
        if t == "content_block_stop":
            idx = int(ev.get("index") or 0)
            b = blocks.get(idx)
            if b and b.get("type") == "text" and text_started:
                yield ("ui", {"type": "text-end", "id": text_id})
            if b and b.get("type") == "tool_use":
                raw = b.pop("input_json", None) or "{}"
                try:
                    b["input"] = json.loads(raw) if str(raw).strip() else {}
                except json.JSONDecodeError:
                    b["input"] = {}
                tid = str(b.get("id") or f"tool_{idx}")
                name = str(b.get("name") or "tool")
                yield (
                    "ui",
                    {
                        "type": "tool-input-available",
                        "toolCallId": tid,
                        "toolName": name,
                        "input": b.get("input") or {},
                        "title": name,
                    },
                )
            continue
        if t == "message_delta":
            stop_reason = (ev.get("delta") or {}).get("stop_reason") or stop_reason
            continue
        if t == "message_stop":
            break

    ordered = [blocks[i] for i in sorted(blocks)]
    yield ("done", (ordered, stop_reason))
