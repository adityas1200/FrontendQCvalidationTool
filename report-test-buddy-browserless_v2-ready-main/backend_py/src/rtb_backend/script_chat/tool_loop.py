"""Multi-step tool loop with incremental UI streaming (max 12 steps)."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterator
from typing import Any, Callable

from rtb_backend.runs.sanitize import mask_secrets_in_text
from rtb_backend.script_chat.anthropic_stream import (
    MAX_TOOL_STEPS,
    build_messages_body,
    get_stream_llm_transport,
    iter_turn_ui_and_blocks,
)
from rtb_backend.script_chat.proposal import (
    apply_script_edits,
    get_script_helper,
    lookup_script_snippets,
)

_log = logging.getLogger("rtb.script_chat.tools")

ToolExecutor = Callable[[str, dict[str, Any]], Any]


def default_tool_executor(live_code: str) -> ToolExecutor:
    def _exec(name: str, tool_input: dict[str, Any]) -> Any:
        if name == "getHelper":
            return get_script_helper(live_code, str(tool_input.get("name") or ""), 20_000)
        if name == "lookupScript":
            return lookup_script_snippets(
                live_code, str(tool_input.get("query") or ""), 3, 1_400
            )
        if name == "proposeScript":
            edits = tool_input.get("edits") or []
            if not isinstance(edits, list):
                raise ValueError("edits must be an array")
            return apply_script_edits(
                live_code,
                [
                    {
                        "original": str(e.get("original") or ""),
                        "replacement": str(e.get("replacement") or ""),
                    }
                    for e in edits
                    if isinstance(e, dict)
                ],
                str(tool_input.get("explanation") or ""),
            )
        raise ValueError(f"unknown tool {name}")

    return _exec


def _assistant_api_content(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for b in blocks:
        if b.get("type") == "text":
            out.append({"type": "text", "text": str(b.get("text") or "")})
        elif b.get("type") == "tool_use":
            out.append(
                {
                    "type": "tool_use",
                    "id": b.get("id"),
                    "name": b.get("name"),
                    "input": b.get("input") or {},
                }
            )
    return out


def iter_script_chat_ui_stream(
    *,
    system: str,
    model_messages: list[dict[str, Any]],
    live_code: str,
    message_id: str | None = None,
    max_steps: int = MAX_TOOL_STEPS,
    tool_executor: ToolExecutor | None = None,
    abort_check: Callable[[], bool] | None = None,
    env: dict[str, str] | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield AI SDK UI message chunks while streaming Anthropic tokens + tools.

    Stops cleanly after ``max_steps`` model turns (default 12). A 13th would not start.
    """
    mid = message_id or f"msg_{uuid.uuid4().hex[:12]}"
    exec_tool = tool_executor or default_tool_executor(live_code)
    messages = list(model_messages)
    tx = get_stream_llm_transport()

    yield {"type": "start", "messageId": mid}
    steps_used = 0

    while steps_used < max_steps:
        if abort_check and abort_check():
            yield {"type": "abort", "reason": "client_disconnect"}
            return

        steps_used += 1
        text_id = f"{mid}-text-{steps_used}"
        yield {"type": "start-step"}

        url, headers, body, timeout_s = build_messages_body(
            system=system, messages=messages, env=env
        )
        # Never log body / secrets
        _log.info(
            "script_chat_stream_step step=%s messages=%s",
            steps_used,
            len(messages),
        )

        events = tx.stream_messages(url, headers=headers, body=body, timeout_s=timeout_s)
        blocks: list[dict[str, Any]] = []
        stop_reason: str | None = None

        for kind, payload in iter_turn_ui_and_blocks(
            events, message_id=mid, text_id=text_id
        ):
            if abort_check and abort_check():
                yield {"type": "abort", "reason": "client_disconnect"}
                return
            if kind == "ui":
                yield payload  # type: ignore[misc]
            else:
                blocks, stop_reason = payload  # type: ignore[misc]

        tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
        if tool_uses:
            messages.append({"role": "assistant", "content": _assistant_api_content(blocks)})
            tool_results: list[dict[str, Any]] = []
            for b in tool_uses:
                tid = str(b.get("id") or "")
                name = str(b.get("name") or "")
                tin = b.get("input") if isinstance(b.get("input"), dict) else {}
                try:
                    result = exec_tool(name, tin or {})
                    # Serialize for Anthropic tool_result (never log)
                    result_payload = result
                    is_err = False
                except Exception as e:
                    result_payload = {"error": mask_secrets_in_text(str(e))}
                    is_err = True
                    _log.info(
                        "script_chat_tool_failed tool=%s err=%s",
                        name,
                        mask_secrets_in_text(str(e)),
                    )
                yield {
                    "type": "tool-output-available",
                    "toolCallId": tid,
                    "output": result_payload,
                }
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tid,
                        "content": json.dumps(result_payload, ensure_ascii=False)[:50_000],
                        "is_error": is_err,
                    }
                )
            messages.append({"role": "user", "content": tool_results})
            yield {"type": "finish-step"}
            # Continue loop for next model turn (unless cap hit)
            continue

        yield {"type": "finish-step"}
        yield {"type": "finish", "finishReason": stop_reason or "stop"}
        return

    # Hit max_steps without a final end_turn — stop cleanly (no 13th model call)
    yield {
        "type": "text-start",
        "id": f"{mid}-cap",
    }
    yield {
        "type": "text-delta",
        "id": f"{mid}-cap",
        "delta": f"Stopped after {max_steps} tool steps.",
    }
    yield {"type": "text-end", "id": f"{mid}-cap"}
    yield {"type": "finish-step"}
    yield {"type": "finish", "finishReason": "length"}
