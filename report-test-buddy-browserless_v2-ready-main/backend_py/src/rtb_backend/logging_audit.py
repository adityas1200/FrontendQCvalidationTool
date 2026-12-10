from __future__ import annotations

import logging
from datetime import datetime, timezone

_log = logging.getLogger("rtb.audit")


def audit(event: str, *, email: str | None = None, ip: str | None = None, **extra: object) -> None:
    """Structured audit line — never include passwords, hashes, or tokens."""
    parts = [
        f"event={event}",
        f"ts={datetime.now(timezone.utc).isoformat()}",
    ]
    if email is not None:
        parts.append(f"email={email}")
    if ip is not None:
        parts.append(f"ip={ip}")
    for k, v in extra.items():
        if k.lower() in {"password", "token", "hash", "secret"}:
            continue
        parts.append(f"{k}={v}")
    _log.info(" ".join(parts))
