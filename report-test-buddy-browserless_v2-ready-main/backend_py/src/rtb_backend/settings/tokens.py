"""API token generation — hash must match trigger-run (SHA-256 UTF-8 lowercase hex)."""

from __future__ import annotations

import hashlib
import secrets


def generate_api_token() -> str:
    return secrets.token_urlsafe(32)


def hash_api_token(token: str) -> str:
    """Byte-identical to supabase/functions/trigger-run sha256()."""
    digest = hashlib.sha256(token.encode("utf-8")).digest()
    return "".join(f"{b:02x}" for b in digest)
