"""K5–K6: stream screenshot bytes for a test_result (never hand keys/URLs to clients)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.artifacts.store import get_artifact_store
from rtb_backend.errors import ApiError
from rtb_backend.runs.sanitize import is_supabase_or_signed_url


def load_result_screenshot_meta(db: Session, result_id: UUID | str) -> dict[str, Any]:
    """Resolve test_result + run/scenario ACL. Missing → 404 not_found."""
    row = db.execute(
        text(
            """
            SELECT tr.id, tr.run_id, tr.scenario_id, tr.screenshot_url,
                   r.id AS run_exists
            FROM public.test_results tr
            JOIN public.runs r ON r.id = tr.run_id
            LEFT JOIN public.scenarios s ON s.id = tr.scenario_id
            WHERE tr.id = CAST(:id AS uuid)
            """
        ),
        {"id": str(result_id)},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return dict(row)


def screenshot_bytes_for_result(db: Session, result_id: UUID | str) -> tuple[bytes, str]:
    """Return (png_bytes, content_type). Missing/expired/legacy → screenshot_expired."""
    meta = load_result_screenshot_meta(db, result_id)
    key = meta.get("screenshot_url")
    if not key or not str(key).strip():
        raise ApiError(404, "screenshot_expired")
    raw = str(key).strip()
    if is_supabase_or_signed_url(raw):
        raise ApiError(404, "screenshot_expired")
    # A result may stream only its own server-stored run/scenario key. The client never
    # supplies an object key; this also rejects a tampered row pointing at another run.
    run_id = str(meta.get("run_id") or "")
    scenario_id = str(meta.get("scenario_id") or "")
    expected_prefix = f"runs/{run_id}/scenarios/{scenario_id}/"
    if not run_id or not scenario_id or not raw.startswith(expected_prefix):
        raise ApiError(404, "screenshot_expired")
    store = get_artifact_store()
    if not store.exists(raw):
        raise ApiError(404, "screenshot_expired")
    try:
        data = store.get_bytes(raw)
    except Exception as e:
        raise ApiError(404, "screenshot_expired") from e
    if not data:
        raise ApiError(404, "screenshot_expired")
    return data, "image/png"
