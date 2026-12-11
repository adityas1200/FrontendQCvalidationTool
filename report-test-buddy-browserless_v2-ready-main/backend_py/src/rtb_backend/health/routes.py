"""GET /api/v1/health/db — unauthenticated ECS DB smoke (N3).

No auth, no CSRF, no rate limit. Body is only {"status":"ok"|"unavailable"}.
Never returns error details, DB version, or host.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from rtb_backend.db import get_session_factory

router = APIRouter(prefix="/api/v1/health", tags=["health"])

# Short statement timeout so a wedged DB fails the probe quickly.
_DB_TIMEOUT_MS = 2000


@router.get("/db")
def health_db() -> JSONResponse:
    db = get_session_factory()()
    try:
        db.execute(text(f"SET LOCAL statement_timeout = {_DB_TIMEOUT_MS}"))
        db.execute(text("SELECT 1"))
        db.commit()
        return JSONResponse(status_code=200, content={"status": "ok"})
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    finally:
        db.close()
