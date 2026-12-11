"""X1/X2: incremental stream path + multi-step tools within 12-step cap."""

from __future__ import annotations

import os

from rtb_backend.script_chat.anthropic_stream import (
    MAX_TOOL_STEPS,
    ScriptedStreamLlmTransport,
    set_stream_llm_transport,
)
from rtb_backend.script_chat.tool_loop import iter_script_chat_ui_stream


def _text_turn(text: str) -> list[dict]:
    return [
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": text},
        },
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
        {"type": "message_stop"},
    ]


def _tool_turn(tool_id: str, name: str, input_obj: dict) -> list[dict]:
    import json

    payload = json.dumps(input_obj)
    return [
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "tool_use", "id": tool_id, "name": name, "input": {}},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "input_json_delta", "partial_json": payload},
        },
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
        {"type": "message_stop"},
    ]


def test_x1_text_deltas_emitted_incrementally_not_buffered():
    """Tokens appear as separate text-delta UI chunks as the transport yields them."""
    steps = [
        [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Hel"},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "lo"},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "!"},
            },
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
            {"type": "message_stop"},
        ]
    ]
    set_stream_llm_transport(ScriptedStreamLlmTransport(steps))
    os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-real")

    seen: list[str] = []
    for chunk in iter_script_chat_ui_stream(
        system="sys",
        model_messages=[{"role": "user", "content": "hi"}],
        live_code="const selectByLabel = async () => {};\n",
        message_id="msg_inc",
    ):
        if chunk.get("type") == "text-delta":
            seen.append(str(chunk.get("delta") or ""))
            # Incremental: we observe each piece before the stream finishes
            if len(seen) == 1:
                assert seen[0] == "Hel"

    assert seen == ["Hel", "lo", "!"]


def test_x2_multistep_gethelper_lookup_propose_within_cap():
    code = (
        "async function selectByLabel(page, label) { return true; }\n"
        "const GEO_ORDER = ['Team'];\n"
        "const a = 1;\n"
    )
    steps = [
        _tool_turn("t1", "getHelper", {"name": "selectByLabel"}),
        _tool_turn("t2", "lookupScript", {"query": "GEO_ORDER"}),
        _tool_turn(
            "t3",
            "proposeScript",
            {
                "edits": [{"original": "const a = 1;", "replacement": "const a = 2;"}],
                "explanation": "bump",
            },
        ),
        _text_turn("Done."),
    ]
    tx = ScriptedStreamLlmTransport(steps)
    set_stream_llm_transport(tx)
    os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-real")

    chunks = list(
        iter_script_chat_ui_stream(
            system="sys",
            model_messages=[{"role": "user", "content": "fix picker"}],
            live_code=code,
            message_id="msg_tools",
        )
    )
    tool_names = [
        c.get("toolName")
        for c in chunks
        if c.get("type") == "tool-input-available"
    ]
    assert tool_names == ["getHelper", "lookupScript", "proposeScript"]
    outs = [c for c in chunks if c.get("type") == "tool-output-available"]
    assert len(outs) == 3
    assert outs[0]["output"].get("found") is True
    assert outs[1]["output"].get("hits")
    assert "const a = 2;" in str(outs[2]["output"].get("code") or "")
    assert any(c.get("type") == "text-delta" and "Done" in str(c.get("delta")) for c in chunks)
    # 4 model turns used (3 tools + final text)
    assert tx._i == 4


def test_x2_thirteenth_step_stopped_cleanly():
    """12 tool-use turns consume the cap; no 13th model call; finishReason length."""
    steps = [
        _tool_turn(f"t{i}", "lookupScript", {"query": "GEO"}) for i in range(MAX_TOOL_STEPS)
    ]
    # Extra steps that must NOT be consumed
    steps.append(_text_turn("should not run"))
    tx = ScriptedStreamLlmTransport(steps)
    set_stream_llm_transport(tx)
    os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-real")

    chunks = list(
        iter_script_chat_ui_stream(
            system="sys",
            model_messages=[{"role": "user", "content": "loop"}],
            live_code="const GEO_ORDER = ['Team'];\n",
            message_id="msg_cap",
            max_steps=MAX_TOOL_STEPS,
        )
    )
    assert tx._i == MAX_TOOL_STEPS  # 13th scripted step unused
    assert any(
        c.get("type") == "text-delta" and "Stopped after" in str(c.get("delta") or "")
        for c in chunks
    )
    assert any(c.get("type") == "finish" and c.get("finishReason") == "length" for c in chunks)
