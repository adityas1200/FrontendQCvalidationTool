from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        error: str,
        *,
        extra: dict[str, Any] | None = None,
    ):
        self.status_code = status_code
        self.error = error
        self.extra = extra or {}
        super().__init__(error)


async def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    body: dict[str, Any] = {"error": exc.error, **exc.extra}
    return JSONResponse(status_code=exc.status_code, content=body)
