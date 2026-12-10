from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.client_ip import client_ip
from rtb_backend.auth.deps import SettingsDep, csrf_only, get_db, require_user
from rtb_backend.auth.passwords import PasswordPolicyError, hash_password, verify_password
from rtb_backend.auth.provider import get_auth_provider
from rtb_backend.auth.rate_limit import SlidingWindowRateLimiter
from rtb_backend.auth.schemas import ChangePasswordRequest, LoginRequest, MeResponse
from rtb_backend.auth.sessions import (
    create_session,
    delete_all_sessions_for_user,
    delete_session_by_token,
)
from rtb_backend.config import get_settings
from rtb_backend.errors import ApiError

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_settings = get_settings()
_login_limiter = SlidingWindowRateLimiter(
    _settings.login_rate_limit_max,
    _settings.login_rate_limit_window_seconds,
)
_change_password_limiter = SlidingWindowRateLimiter(
    _settings.login_rate_limit_max,
    _settings.login_rate_limit_window_seconds,
)

GENERIC_401 = "Invalid email or password"


def _set_session_cookie(response: Response, token: str, settings: SettingsDep) -> None:
    response.set_cookie(
        key=settings.cookie_name,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path=settings.cookie_path,
        max_age=settings.session_absolute_hours * 3600,
    )


def _clear_session_cookie(response: Response, settings: SettingsDep) -> None:
    response.delete_cookie(
        key=settings.cookie_name,
        path=settings.cookie_path,
        secure=settings.cookie_secure,
        httponly=True,
        samesite=settings.cookie_samesite,
    )


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    _: Annotated[None, Depends(csrf_only)],
) -> dict[str, str]:
    ip = client_ip(request, settings)
    if not _login_limiter.allow(f"login:{ip}"):
        raise ApiError(401, GENERIC_401)

    provider = get_auth_provider()
    user = provider.authenticate_password(
        db, email=body.email, password=body.password, ip=ip, settings=settings
    )
    if not user:
        raise ApiError(401, GENERIC_401)

    token = create_session(
        db,
        user_id=user.id,
        settings=settings,
        ip=ip,
        user_agent=request.headers.get("user-agent"),
    )
    db.commit()
    _set_session_cookie(response, token, settings)
    return {"status": "ok"}


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, str]:
    token = request.cookies.get(settings.cookie_name)
    if token:
        delete_session_by_token(db, token)
        db.commit()
    _clear_session_cookie(response, settings)
    return {"status": "ok"}


@router.get("/me", response_model=MeResponse)
def me(sess: Annotated[dict[str, Any], Depends(require_user)]) -> MeResponse:
    return MeResponse(
        id=sess["user_id"],
        email=sess["email"],
        roles=sess["roles"],
        must_change_password=sess["must_change_password"],
    )


@router.post("/change-password")
def change_password(
    body: ChangePasswordRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    settings: SettingsDep,
    sess: Annotated[dict[str, Any], Depends(require_user)],
) -> dict[str, str]:
    ip = client_ip(request, settings)
    if not _change_password_limiter.allow(f"change-password:{ip}"):
        raise ApiError(401, GENERIC_401)

    row = db.execute(
        text("SELECT password_hash FROM public.users WHERE id = :id"),
        {"id": str(sess["user_id"])},
    ).mappings().first()
    if not row or not verify_password(body.current_password, row["password_hash"]):
        raise ApiError(401, GENERIC_401)
    try:
        new_hash = hash_password(body.new_password)
    except PasswordPolicyError as e:
        raise ApiError(400, str(e)) from e

    db.execute(
        text(
            """
            UPDATE public.users
            SET password_hash = :ph, must_change_password = false,
                failed_attempts = 0, locked_until = NULL, updated_at = now()
            WHERE id = :id
            """
        ),
        {"ph": new_hash, "id": str(sess["user_id"])},
    )
    # Keep the current session; revoke every other session for this user.
    current = request.cookies.get(settings.cookie_name)
    delete_all_sessions_for_user(db, sess["user_id"], except_token=current)
    db.commit()
    # Cookie unchanged — current session remains valid.
    _ = response
    return {"status": "ok"}
