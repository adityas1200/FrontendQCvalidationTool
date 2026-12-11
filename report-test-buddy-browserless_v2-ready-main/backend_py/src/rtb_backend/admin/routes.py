"""Admin-only routes (connectivity probe)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from rtb_backend.admin.connectivity import (
    get_connectivity_probes,
    run_connectivity_checks,
)
from rtb_backend.auth.audit import write_admin_audit
from rtb_backend.auth.deps import DbSession, require_admin
from rtb_backend.auth.rate_limit import SlidingWindowRateLimiter
from rtb_backend.errors import ApiError

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

# L8: e.g. 3/min
_connectivity_limiter = SlidingWindowRateLimiter(3, 60)


def _client_ip(request: Request) -> str:
    return (request.client.host if request.client else "") or "unknown"


@router.get("/connectivity")
def admin_connectivity(
    request: Request,
    db: DbSession,
    sess: Annotated[dict[str, Any], Depends(require_admin)],
    credential_profile_id: UUID | None = Query(default=None),
) -> dict[str, Any]:
    ip = _client_ip(request)
    if not _connectivity_limiter.allow(f"connectivity:{sess['user_id']}:{ip}"):
        raise ApiError(429, "rate_limited")

    probes = get_connectivity_probes(db)
    checks = run_connectivity_checks(
        probes, credential_profile_id=credential_profile_id
    )
    # Audit: ok/failed flags only (target_type connectivity)
    write_admin_audit(
        db,
        actor_user_id=sess["user_id"],
        action="connectivity_probe",
        target_type="connectivity",
        ip=ip,
        meta={
            "checks": [
                {"name": c["name"], "ok": c["ok"]} for c in checks
            ]
        },
    )
    return {"checks": checks}


def clear_connectivity_limiter() -> None:
    _connectivity_limiter.clear()
