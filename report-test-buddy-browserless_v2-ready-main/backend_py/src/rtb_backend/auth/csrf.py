from __future__ import annotations

from fastapi import Request

from rtb_backend.errors import ApiError

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_HEADER = "x-rtb-request"
CSRF_VALUE = "1"


def require_csrf(request: Request) -> None:
    if request.method.upper() not in MUTATING:
        return
    if request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise ApiError(403, "csrf_required")
