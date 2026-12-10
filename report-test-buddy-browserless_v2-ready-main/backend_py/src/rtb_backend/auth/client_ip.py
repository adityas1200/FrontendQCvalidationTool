from __future__ import annotations

from fastapi import Request

from rtb_backend.config import Settings


def client_ip(request: Request, settings: Settings) -> str:
    """
    Resolve client IP using TRUSTED_PROXY_COUNT hops from the right of X-Forwarded-For.
    Default 1 = trust the last proxy (e.g. ALB) and take the address immediately before it.
    """
    xff = request.headers.get("x-forwarded-for") or ""
    parts = [p.strip() for p in xff.split(",") if p.strip()]
    n = max(0, int(settings.trusted_proxy_count))
    if parts:
        # hops from the right: with count=1, take second-to-last if present else last
        idx = len(parts) - n - 1
        if idx < 0:
            idx = 0
        return parts[idx]
    if request.client and request.client.host:
        return request.client.host
    return "0.0.0.0"
