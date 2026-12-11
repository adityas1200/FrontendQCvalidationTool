"""Test-result screenshot stream (K5–K6). Heal enqueue removed (FEATURE_REMOVAL_PLAN)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from rtb_backend.auth.deps import DbSession, require_user
from rtb_backend.test_results.screenshot import screenshot_bytes_for_result

router = APIRouter(prefix="/api/v1/test-results", tags=["test-results"])


@router.get("/{test_result_id}/screenshot")
def get_test_result_screenshot(
    test_result_id: UUID,
    db: DbSession,
    _: Annotated[dict[str, Any], Depends(require_user)],
) -> Response:
    """K5–K6: stream PNG bytes. Never accept a raw storage key from the client."""
    data, content_type = screenshot_bytes_for_result(db, test_result_id)
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": "private, max-age=300"},
    )
