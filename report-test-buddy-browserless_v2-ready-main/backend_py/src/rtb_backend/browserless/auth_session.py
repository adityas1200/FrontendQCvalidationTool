"""Auth-session (Y2/Z1/Z2): Fernet cookie cache + short cold-login lease.

- Cookies: Fernet (AES-CBC + HMAC) ciphertext only. Key from ``AUTH_SESSION_KEY``
  (required — refuse to cache if missing). Memory first, then ``.enc`` under AUTH_SESSION_DIR.
- Cold login: dedicated ``credential_login_locks`` lease row (short claim tx + lock_timeout).
  Never ``FOR UPDATE`` on ``credential_profiles`` (Settings PATCH must stay unblocked).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text

_log = logging.getLogger("rtb.browserless.auth")

DEFAULT_TTL_HOURS = 12
DEFAULT_LOCK_MAX_WAIT_S = 90.0
DEFAULT_LOCK_LEASE_S = 120.0
DEFAULT_LOCK_TIMEOUT_MS = 2000
_POLL_S = 0.15

_mem_lock = threading.Lock()
_mem: dict[str, tuple[datetime, bytes]] = {}

T = TypeVar("T")


class AuthSessionError(Exception):
    def __init__(self, error_code: str, message: str = "") -> None:
        self.error_code = error_code
        super().__init__(message or error_code)


class AuthSessionKeyMissing(AuthSessionError):
    def __init__(self) -> None:
        super().__init__(
            "auth_session_key_missing",
            "AUTH_SESSION_KEY is required to cache cookies",
        )


class LoginLockTimeout(AuthSessionError):
    def __init__(self) -> None:
        super().__init__("login_lock_timeout", "cold login lock wait exceeded")


def _session_dir() -> Path:
    raw = (os.environ.get("AUTH_SESSION_DIR") or "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[3] / ".data" / "auth-sessions"


def _require_auth_session_key() -> str:
    raw = (os.environ.get("AUTH_SESSION_KEY") or "").strip()
    if not raw:
        raise AuthSessionKeyMissing()
    return raw


def _fernet() -> Fernet:
    """Authenticated encryption; AUTH_SESSION_KEY required (Fernet key or any secret)."""
    raw = _require_auth_session_key()
    try:
        return Fernet(raw.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError):
        digest = hashlib.sha256(raw.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_storage_state(state: dict[str, Any]) -> bytes:
    """Encrypt JSON storageState (cookies are secrets). Requires AUTH_SESSION_KEY."""
    plaintext = json.dumps(state, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return _fernet().encrypt(plaintext)


def decrypt_storage_state(blob: bytes) -> dict[str, Any]:
    try:
        plain = _fernet().decrypt(blob)
    except InvalidToken as e:
        raise ValueError("auth_session_decrypt_failed") from e
    data = json.loads(plain.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("invalid_storage_state")
    return data


def save_storage_state(profile_id: str | UUID, state: dict[str, Any]) -> None:
    """Persist sealed cookies (memory then file). Refuses if AUTH_SESSION_KEY missing."""
    pid = str(profile_id)
    blob = encrypt_storage_state(state)  # raises AuthSessionKeyMissing
    expires = datetime.now(timezone.utc) + timedelta(hours=DEFAULT_TTL_HOURS)
    with _mem_lock:
        _mem[pid] = (expires, blob)
    try:
        d = _session_dir()
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{pid}.enc"
        # W4: unique temp per writer — a shared "{pid}.enc.tmp" lets two worker
        # threads interleave and publish a truncated blob.
        tmp = d / f"{pid}.enc.{uuid.uuid4().hex}.tmp"
        try:
            tmp.write_bytes(blob)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    except Exception:
        _log.info("auth_session_disk_save_skipped profile=%s", pid)
    _log.info("auth_session_saved profile=%s bytes=%s", pid, len(blob))


def load_storage_state(profile_id: str | UUID) -> dict[str, Any] | None:
    if not (os.environ.get("AUTH_SESSION_KEY") or "").strip():
        return None
    pid = str(profile_id)
    now = datetime.now(timezone.utc)
    with _mem_lock:
        hit = _mem.get(pid)
        if hit and hit[0] > now:
            try:
                return decrypt_storage_state(hit[1])
            except Exception:
                _mem.pop(pid, None)
    try:
        path = _session_dir() / f"{pid}.enc"
        if not path.is_file():
            return None
        blob = path.read_bytes()
        state = decrypt_storage_state(blob)
        with _mem_lock:
            _mem[pid] = (now + timedelta(hours=DEFAULT_TTL_HOURS), blob)
        return state
    except Exception:
        _log.info("auth_session_load_failed profile=%s", pid)
        return None


def clear_auth_session_cache() -> None:
    with _mem_lock:
        _mem.clear()


def _lock_max_wait_s() -> float:
    raw = (os.environ.get("LOGIN_LOCK_MAX_WAIT_S") or "").strip()
    if raw:
        return float(raw)
    return DEFAULT_LOCK_MAX_WAIT_S


def _try_acquire_login_lock(profile_id: str, locked_by: str, lease_s: float) -> bool:
    """Short transaction: claim lease row. Does not lock credential_profiles."""
    from rtb_backend.db import session_scope

    db = session_scope()
    try:
        db.execute(text(f"SET LOCAL lock_timeout = '{int(DEFAULT_LOCK_TIMEOUT_MS)}ms'"))
        exists = db.execute(
            text("SELECT 1 FROM public.credential_profiles WHERE id = CAST(:id AS uuid)"),
            {"id": profile_id},
        ).first()
        if not exists:
            raise RuntimeError("credential_profile_not_found")
        row = db.execute(
            text(
                """
                INSERT INTO public.credential_login_locks (profile_id, locked_by, locked_until)
                VALUES (
                  CAST(:pid AS uuid),
                  :by,
                  now() + make_interval(secs => :lease)
                )
                ON CONFLICT (profile_id) DO UPDATE
                SET locked_by = EXCLUDED.locked_by,
                    locked_until = EXCLUDED.locked_until,
                    updated_at = now()
                WHERE public.credential_login_locks.locked_until < now()
                   OR public.credential_login_locks.locked_by = EXCLUDED.locked_by
                RETURNING profile_id
                """
            ),
            {"pid": profile_id, "by": locked_by, "lease": float(lease_s)},
        ).first()
        db.commit()
        return row is not None
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _release_login_lock(profile_id: str, locked_by: str) -> None:
    from rtb_backend.db import session_scope

    db = session_scope()
    try:
        db.execute(
            text(
                """
                DELETE FROM public.credential_login_locks
                WHERE profile_id = CAST(:pid AS uuid) AND locked_by = :by
                """
            ),
            {"pid": profile_id, "by": locked_by},
        )
        db.commit()
    except Exception:
        db.rollback()
        _log.info("auth_cold_login_lock_release_failed profile=%s", profile_id)
    finally:
        db.close()


def with_cold_login_lock(
    profile_id: str | UUID,
    fn: Callable[[], T],
    *,
    locked_by: str | None = None,
    max_wait_s: float | None = None,
    lease_s: float = DEFAULT_LOCK_LEASE_S,
) -> T:
    """Serialize cold login per profile via lease table (Settings PATCH stays free)."""
    pid = str(profile_id)
    owner = (locked_by or "").strip() or f"login-{uuid.uuid4().hex[:12]}"
    wait = _lock_max_wait_s() if max_wait_s is None else float(max_wait_s)
    deadline = time.monotonic() + wait
    acquired = False
    while True:
        try:
            if _try_acquire_login_lock(pid, owner, lease_s):
                acquired = True
                break
        except RuntimeError:
            raise
        except Exception as e:
            # lock_timeout / transient — keep polling until max wait
            _log.info("auth_cold_login_lock_retry profile=%s err=%s", pid, type(e).__name__)
        if time.monotonic() >= deadline:
            raise LoginLockTimeout()
        time.sleep(_POLL_S)

    _log.info("auth_cold_login_lock_acquired profile=%s", pid)
    try:
        return fn()
    finally:
        _release_login_lock(pid, owner)
        _log.info("auth_cold_login_lock_released profile=%s", pid)


def wrap_code_with_auth_session(code: str, storage_state: dict[str, Any] | None) -> str:
    """Embed storageState JSON via json.dumps into script (Deno wrap parity). Never log result."""
    src = (code or "").strip()
    if not src:
        return src
    if not re.search(r"export\s+default", src):
        src = f"export default async ({{ page }}) => {{\n{src}\n}};"
    state_lit = json.dumps(storage_state, ensure_ascii=True) if storage_state else "null"
    inner = re.sub(
        r"^[ \t]*export\s+default\s+",
        "const __sessionInnerFn = ",
        src,
        count=1,
        flags=re.M,
    )
    return f"""const __persistedStorageState = {state_lit};
{inner}
export default async (ctx) => {{
  const page = ctx && ctx.page;
  const browserContext = (ctx && ctx.context)
    || (page && typeof page.context === 'function' ? page.context() : null);
  const restoreCookies = async () => {{
    const cookies = __persistedStorageState && Array.isArray(__persistedStorageState.cookies)
      ? __persistedStorageState.cookies : [];
    if (!cookies.length) return;
    if (browserContext && typeof browserContext.addCookies === 'function') {{
      await browserContext.addCookies(cookies);
      return;
    }}
    if (page && typeof page.setCookie === 'function') {{
      await page.setCookie(...cookies);
    }}
  }};
  try {{ await restoreCookies(); }} catch {{}}
  return await __sessionInnerFn(ctx);
}};"""
