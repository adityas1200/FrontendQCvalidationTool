from __future__ import annotations

import bcrypt

BCRYPT_ROUNDS = 12
MIN_LEN = 12
MAX_CHARS = 64
MAX_BYTES = 72

# Small embedded blocklist (common passwords). Extend later via file if needed.
_COMMON = frozenset(
    {
        "password",
        "password123",
        "password1234",
        "password12345",
        "123456789012",
        "qwertyuiopas",
        "letmeinletmein",
        "adminadmin12",
        "welcome12345",
        "changeme1234",
        "iloveyou1234",
        "monkey123456",
        "dragon123456",
        "master123456",
        "loginlogin12",
        "abc123abc123",
        "passw0rdpass",
        "football1234",
        "baseball1234",
        "trustno1trust",
    }
)

# Precomputed dummy hash so unknown/inactive logins still call checkpw.
_DUMMY_HASH = bcrypt.hashpw(b"__rtb_dummy_password__", bcrypt.gensalt(rounds=BCRYPT_ROUNDS))


class PasswordPolicyError(ValueError):
    pass


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def validate_password_policy(password: str) -> None:
    if not isinstance(password, str):
        raise PasswordPolicyError("Invalid password")
    if len(password) < MIN_LEN:
        raise PasswordPolicyError(f"Password must be at least {MIN_LEN} characters")
    if len(password) > MAX_CHARS:
        raise PasswordPolicyError(f"Password must be at most {MAX_CHARS} characters")
    raw = password.encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise PasswordPolicyError("Password exceeds bcrypt byte limit")
    if password.lower() in _COMMON:
        raise PasswordPolicyError("Password is too common")


def hash_password(password: str) -> str:
    validate_password_policy(password)
    hashed = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=BCRYPT_ROUNDS))
    return hashed.decode("ascii")


def verify_password(password: str, password_hash: str | None) -> bool:
    """Return True iff password matches. Always runs bcrypt when possible."""
    try:
        pw_bytes = password.encode("utf-8")
    except Exception:
        return False
    if len(pw_bytes) > MAX_BYTES:
        # Still burn time against dummy
        bcrypt.checkpw(pw_bytes[:MAX_BYTES], _DUMMY_HASH)
        return False
    if not password_hash:
        bcrypt.checkpw(pw_bytes or b"x", _DUMMY_HASH)
        return False
    try:
        return bcrypt.checkpw(pw_bytes, password_hash.encode("ascii"))
    except Exception:
        bcrypt.checkpw(pw_bytes or b"x", _DUMMY_HASH)
        return False


def verify_dummy(password: str) -> None:
    """Burn bcrypt time for unknown/inactive accounts."""
    try:
        pw_bytes = password.encode("utf-8")
    except Exception:
        pw_bytes = b"x"
    if len(pw_bytes) > MAX_BYTES:
        pw_bytes = pw_bytes[:MAX_BYTES]
    bcrypt.checkpw(pw_bytes or b"x", _DUMMY_HASH)
