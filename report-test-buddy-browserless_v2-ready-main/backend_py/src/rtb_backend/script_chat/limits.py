"""Rate / size / concurrency limits for script agent chat (W5)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Any

from rtb_backend.errors import ApiError

MAX_IMAGES_PER_MESSAGE = 4
MAX_IMAGE_BYTES = 1 * 1024 * 1024  # 1 MiB
MAX_CONVERSATION_BYTES = 2 * 1024 * 1024  # 2 MiB
RATE_LIMIT_PER_MIN = 20
MAX_CONCURRENT_STREAMS = 2

_lock = threading.Lock()
_rate: dict[str, deque[float]] = defaultdict(deque)
_inflight: dict[str, int] = defaultdict(int)


def clear_script_chat_limiters() -> None:
    with _lock:
        _rate.clear()
        _inflight.clear()


def check_rate_limit(user_id: str) -> None:
    now = time.monotonic()
    with _lock:
        q = _rate[user_id]
        while q and now - q[0] > 60.0:
            q.popleft()
        if len(q) >= RATE_LIMIT_PER_MIN:
            raise ApiError(429, "rate_limited")
        q.append(now)


def acquire_stream_slot(user_id: str) -> None:
    with _lock:
        if _inflight[user_id] >= MAX_CONCURRENT_STREAMS:
            raise ApiError(429, "rate_limited")
        _inflight[user_id] += 1


def release_stream_slot(user_id: str) -> None:
    with _lock:
        n = _inflight.get(user_id, 0)
        if n <= 1:
            _inflight.pop(user_id, None)
        else:
            _inflight[user_id] = n - 1


def estimate_data_url_bytes(url: str) -> int:
    """Approx decoded size of a data URL (base64 payload)."""
    if not url.startswith("data:"):
        return len(url.encode("utf-8", errors="ignore"))
    comma = url.find(",")
    if comma < 0:
        return len(url.encode("utf-8", errors="ignore"))
    meta, payload = url[:comma], url[comma + 1 :]
    if ";base64" in meta.lower():
        # 4 chars → 3 bytes
        pad = payload.count("=")
        return max(0, (len(payload) * 3) // 4 - pad)
    return len(payload.encode("utf-8", errors="ignore"))


def validate_user_message_parts(parts: list[Any]) -> None:
    """Reject oversized / too many images with error_code."""
    images = [
        p
        for p in parts
        if isinstance(p, dict)
        and p.get("type") == "file"
        and str(p.get("mediaType") or "").startswith("image/")
    ]
    if len(images) > MAX_IMAGES_PER_MESSAGE:
        raise ApiError(400, "too_many_images")
    for img in images:
        url = str(img.get("url") or "")
        if estimate_data_url_bytes(url) > MAX_IMAGE_BYTES:
            raise ApiError(400, "image_too_large")


def trim_thread_to_limit(messages: list[Any], *, max_bytes: int = MAX_CONVERSATION_BYTES) -> list[Any]:
    """Drop oldest turns until JSON-ish size ≤ max_bytes; leave a trim note if trimmed.

    Note: 2 MiB cap is on the stored conversation thread for this target.
    """
    import json

    def size(msgs: list[Any]) -> int:
        return len(json.dumps(msgs, ensure_ascii=False).encode("utf-8"))

    if size(messages) <= max_bytes:
        return messages
    trimmed = list(messages)
    while len(trimmed) > 1 and size(trimmed) > max_bytes:
        trimmed.pop(0)
    note = {
        "id": "trim-note",
        "role": "assistant",
        "parts": [
            {
                "type": "text",
                "text": "[Earlier turns trimmed to keep this conversation under 2 MiB.]",
            }
        ],
    }
    if not trimmed or trimmed[0].get("id") != "trim-note":
        trimmed = [note, *trimmed]
    while len(trimmed) > 1 and size(trimmed) > max_bytes:
        # Keep note; drop next oldest
        trimmed.pop(1)
    return trimmed
