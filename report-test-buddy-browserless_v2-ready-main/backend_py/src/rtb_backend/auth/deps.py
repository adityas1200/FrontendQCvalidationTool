from __future__ import annotations

from typing import Annotated, Any, Iterator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from rtb_backend.auth.csrf import require_csrf
from rtb_backend.auth.sessions import touch_and_load_session
from rtb_backend.config import Settings, get_settings
from rtb_backend.db import get_session_factory
from rtb_backend.errors import ApiError

ALLOWED_WHEN_MUST_CHANGE = {
    ("GET", "/api/v1/auth/me"),
    ("POST", "/api/v1/auth/change-password"),
    ("POST", "/api/v1/auth/logout"),
}


def get_db() -> Iterator[Session]:
    """Yield a DB session. Callers/services must commit intentional writes.
    Always closes the session. Rolls back only on unexpected errors after yield.
    """
    SessionLocal = get_session_factory()
    db = SessionLocal()
    try:
        yield db
        if db.in_transaction():
            db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


DbSession = Annotated[Session, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def _path_key(request: Request) -> tuple[str, str]:
    path = request.url.path.rstrip("/") or "/"
    return (request.method.upper(), path)


def get_current_session(
    request: Request,
    db: DbSession,
    settings: SettingsDep,
) -> dict[str, Any]:
    require_csrf(request)
    token = request.cookies.get(settings.cookie_name)
    if not token:
        raise ApiError(401, "unauthorized")
    sess = touch_and_load_session(db, token, settings=settings)
    if not sess:
        raise ApiError(401, "unauthorized")

    if sess["must_change_password"] and _path_key(request) not in ALLOWED_WHEN_MUST_CHANGE:
        raise ApiError(403, "password_change_required")
    return sess


def require_user(sess: Annotated[dict[str, Any], Depends(get_current_session)]) -> dict[str, Any]:
    return sess


def require_admin(sess: Annotated[dict[str, Any], Depends(require_user)]) -> dict[str, Any]:
    if "admin" not in sess.get("roles", []):
        raise ApiError(403, "admin_required")
    return sess


def csrf_only(request: Request) -> None:
    require_csrf(request)
