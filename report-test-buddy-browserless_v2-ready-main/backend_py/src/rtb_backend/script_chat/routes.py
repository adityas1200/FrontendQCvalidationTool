"""HTTP routes for script agent chat (#7)."""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from rtb_backend.auth.deps import get_db, require_user
from rtb_backend.db import get_session_factory
from rtb_backend.errors import ApiError
from rtb_backend.runs.sanitize import mask_secrets_in_text
from rtb_backend.script_chat.limits import acquire_stream_slot, release_stream_slot
from rtb_backend.script_chat.proposal import ScriptChatTarget
from rtb_backend.script_chat.service import (
    get_thread_messages,
    iter_ui_chunks,
    load_script_row,
    persist_completed,
    prepare_chat,
)
from rtb_backend.script_chat.sse import (
    KEEPALIVE_COMMENT,
    UI_STREAM_HEADERS,
    format_sse_chunk,
    format_sse_done,
)

_log = logging.getLogger("rtb.script_chat")
router = APIRouter(tags=["script-chat"])

KEEPALIVE_S = 15.0


@router.get("/api/v1/scripts/{script_id}/agent-chat")
def get_agent_chat(
    script_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    sess: Annotated[dict[str, Any], Depends(require_user)],
    target: str = "main",
) -> dict[str, Any]:
    if target not in ("main", "reference"):
        raise ApiError(400, "invalid_input")
    if not load_script_row(db, script_id):
        raise ApiError(404, "not_found")
    messages = get_thread_messages(
        db, script_id, str(sess["user_id"]), target  # type: ignore[arg-type]
    )
    return {"messages": messages, "target": target}


@router.post("/api/v1/scripts/{script_id}/agent-chat", response_model=None)
async def post_agent_chat(
    script_id: UUID,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    sess: Annotated[dict[str, Any], Depends(require_user)],
):
    user_id = str(sess["user_id"])
    try:
        body = await request.json()
    except Exception:
        raise ApiError(400, "invalid_input") from None
    if not isinstance(body, dict):
        raise ApiError(400, "invalid_input")

    target_raw = body.get("target") or "main"
    if target_raw not in ("main", "reference"):
        raise ApiError(400, "invalid_input")
    target: ScriptChatTarget = target_raw  # type: ignore[assignment]
    code = body.get("code")
    if not isinstance(code, str):
        raise ApiError(400, "invalid_input")
    runtime_error = body.get("runtimeError")
    if runtime_error is not None and not isinstance(runtime_error, str):
        raise ApiError(400, "invalid_input")
    client_messages = body.get("messages")
    if not isinstance(client_messages, list) or not client_messages:
        raise ApiError(400, "invalid_input")
    stream_kind = body.get("_test_stream_kind")  # pytest only; ignored in prod clients

    acquire_stream_slot(user_id)
    aborted = False
    collected: list[dict[str, Any]] = []
    messages_before: list[Any] = []
    previous_raw: Any = None
    try:
        prep = prepare_chat(
            db,
            script_id=script_id,
            user_id=user_id,
            target=target,
            code=code,
            runtime_error=runtime_error,
            client_messages=client_messages,
            stream_kind=str(stream_kind) if stream_kind else None,
        )
        messages_before = prep.messages
        previous_raw = prep.previous_raw
        # Commit user-turn persist before streaming body
        db.commit()
    except ApiError:
        release_stream_slot(user_id)
        raise
    except Exception as e:
        release_stream_slot(user_id)
        _log.info("script_chat_prepare_failed err=%s", mask_secrets_in_text(str(e)))
        raise ApiError(500, "chat_failed") from None

    def _abort() -> bool:
        return aborted

    async def event_gen():
        nonlocal aborted
        last_ping = asyncio.get_event_loop().time()
        try:
            # Incremental: yield each UI chunk as the LLM/tool loop produces it
            # (true Anthropic SSE deltas in production — not a buffered final reply).
            for part in iter_ui_chunks(prep, abort_check=_abort):
                if await request.is_disconnected():
                    aborted = True
                    yield format_sse_chunk(
                        {"type": "abort", "reason": "client_disconnect"}
                    ).encode("utf-8")
                    return
                now = asyncio.get_event_loop().time()
                if now - last_ping >= KEEPALIVE_S:
                    yield KEEPALIVE_COMMENT.encode("utf-8")
                    last_ping = now
                collected.append(part)
                yield format_sse_chunk(part).encode("utf-8")
                last_ping = asyncio.get_event_loop().time()
            yield format_sse_done().encode("utf-8")
        finally:
            SessionLocal = get_session_factory()
            s = SessionLocal()
            try:
                persist_completed(
                    s,
                    script_id=script_id,
                    user_id=user_id,
                    target=target,
                    previous_raw=previous_raw,
                    messages_before_assistant=messages_before,
                    chunks=collected,
                    aborted=aborted,
                )
                s.commit()
            except Exception as e:
                _log.info(
                    "script_chat_persist_failed err=%s",
                    mask_secrets_in_text(str(e)),
                )
                s.rollback()
            finally:
                s.close()
            release_stream_slot(user_id)

    return StreamingResponse(event_gen(), media_type="text/event-stream", headers=dict(UI_STREAM_HEADERS))
