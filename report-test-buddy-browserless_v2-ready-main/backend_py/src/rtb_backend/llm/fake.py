from __future__ import annotations

from typing import Any

# Pytest injects FakeLlmTransport here — never dial out in tests.
_LLM_TRANSPORT: Any | None = None


def set_llm_transport_override(transport: Any | None) -> None:
    global _LLM_TRANSPORT
    _LLM_TRANSPORT = transport


def get_llm_transport_override() -> Any | None:
    return _LLM_TRANSPORT


class FakeLlmTransport:
    """In-memory LLM transport for pytest — zero outbound calls."""

    def __init__(
        self,
        *,
        response_text: str = '{"ok":true}',
        status: int = 200,
        fail_times: int = 0,
    ) -> None:
        self.response_text = response_text
        self.status = status
        self.fail_times = fail_times
        self.calls: list[dict[str, Any]] = []

    def post_messages(
        self,
        url: str,
        *,
        headers: dict[str, str],
        body: dict[str, Any],
        timeout_s: float,
    ) -> tuple[int, dict[str, Any] | str]:
        self.calls.append(
            {
                "url": url,
                "headers_keys": sorted(headers.keys()),
                "has_api_key": bool(headers.get("x-api-key")),
                "model": body.get("model"),
                "max_tokens": body.get("max_tokens"),
                "timeout_s": timeout_s,
                # Never store message content in call log for assertions that scan secrets
                "message_count": len(body.get("messages") or []),
            }
        )
        if self.fail_times > 0:
            self.fail_times -= 1
            raise TimeoutError("fake timeout")
        if self.status >= 400:
            return self.status, "upstream error"
        return self.status, {
            "content": [{"type": "text", "text": self.response_text}],
        }
