from __future__ import annotations

import logging
import os
import time
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.llm.urls import (
    ANTHROPIC_FETCH_BACKOFF_MS,
    ANTHROPIC_FETCH_MAX_ATTEMPTS,
    anthropic_fetch_timeout_ms,
    anthropic_messages_url,
    resolve_claude_model,
)
from rtb_backend.runs.sanitize import mask_secrets_in_text

_log = logging.getLogger("rtb.llm")


class LlmTransport(Protocol):
    def post_messages(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any],
        timeout_s: float,
    ) -> tuple[int, dict[str, Any] | str]:
        """Return (status_code, json_dict_or_error_text)."""


class HttpxLlmTransport:
    def post_messages(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any],
        timeout_s: float,
    ) -> tuple[int, dict[str, Any] | str]:
        import httpx

        with httpx.Client(timeout=timeout_s) as client:
            resp = client.post(url, headers=headers, json=body)
            try:
                return resp.status_code, resp.json()
            except Exception:
                return resp.status_code, (resp.text or "")[:500]


def _load_agent_config(db: Session | None, agent_key: str) -> dict[str, Any]:
    if db is None:
        return {}
    try:
        row = db.execute(
            text(
                """
                SELECT model, temperature, system_instruction
                FROM public.agent_model_config
                WHERE agent_key = :k
                LIMIT 1
                """
            ),
            {"k": agent_key},
        ).mappings().first()
        return dict(row) if row else {}
    except Exception as e:
        _log.warning(
            "call_agent config_lookup_skipped agent=%s err=%s",
            agent_key,
            mask_secrets_in_text(str(e)),
        )
        return {}


def call_agent(
    *,
    agent_key: str,
    messages: list[dict[str, str]],
    db: Session | None = None,
    json_mode: bool = False,
    max_tokens: int | None = None,
    transport: LlmTransport | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """Port of Deno callAgent. Never logs prompts or API keys."""
    lookup = env if env is not None else dict(os.environ)
    api_key = (lookup.get("ANTHROPIC_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("missing_anthropic_api_key")

    cfg = _load_agent_config(db, agent_key)
    model = resolve_claude_model(cfg.get("model"), env=lookup)
    temperature = cfg.get("temperature")
    if temperature is None:
        temperature = 0.2
    sys_override = cfg.get("system_instruction")

    system_parts: list[str] = []
    if sys_override:
        system_parts.append(str(sys_override))
    chat: list[dict[str, str]] = []
    for m in messages:
        role = m.get("role") or "user"
        content = m.get("content") or ""
        if role == "system":
            system_parts.append(content)
        else:
            chat.append({"role": role, "content": content})

    system = "\n\n".join(p for p in system_parts if p)
    if json_mode:
        system = (
            f"{system}\n\nRespond with a single valid JSON object only. "
            "Do not include any prose or markdown fences."
        ).strip()

    tokens = max_tokens
    if tokens is None:
        tokens = 16000 if agent_key == "scripts" else 8192

    body: dict[str, Any] = {
        "model": model,
        "max_tokens": tokens,
        "temperature": temperature,
        "messages": chat,
    }
    if system:
        body["system"] = system

    url = anthropic_messages_url(lookup)
    timeout_ms = anthropic_fetch_timeout_ms(lookup)
    timeout_s = timeout_ms / 1000.0
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    tx = transport or HttpxLlmTransport()
    body_bytes = len(str(body))  # size only — do not log body

    _log.info(
        "call_agent agent=%s model=%s body_bytes=%s timeout_ms=%s",
        agent_key,
        model,
        body_bytes,
        timeout_ms,
    )

    last_err: str | None = None
    t0 = time.monotonic()
    for attempt in range(1, ANTHROPIC_FETCH_MAX_ATTEMPTS + 1):
        try:
            status, payload = tx.post_messages(
                url, headers=headers, body=body, timeout_s=timeout_s
            )
            if status >= 200 and status < 300 and isinstance(payload, dict):
                parts = payload.get("content") or []
                text_out = "".join(
                    (c.get("text") or "") for c in parts if isinstance(c, dict)
                )
                _log.info(
                    "call_agent_ok agent=%s attempt=%s duration_ms=%s",
                    agent_key,
                    attempt,
                    int((time.monotonic() - t0) * 1000),
                )
                return text_out
            last_err = f"anthropic_http_{status}"
            if status < 500 and status != 429:
                break
        except Exception as e:
            last_err = "anthropic_fetch_failed"
            _log.warning(
                "call_agent_retry agent=%s attempt=%s err=%s",
                agent_key,
                attempt,
                mask_secrets_in_text(str(e)),
            )
        if attempt < ANTHROPIC_FETCH_MAX_ATTEMPTS:
            time.sleep(ANTHROPIC_FETCH_BACKOFF_MS / 1000.0)

    _log.info(
        "call_agent_failed agent=%s duration_ms=%s code=%s",
        agent_key,
        int((time.monotonic() - t0) * 1000),
        last_err,
    )
    raise RuntimeError(last_err or "anthropic_failed")
