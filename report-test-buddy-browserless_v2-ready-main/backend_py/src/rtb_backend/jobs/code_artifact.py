"""Ephemeral script bodies via ArtifactStore (K7) — never in worker_jobs.payload.

Prod: S3 key ``job-code/{id}.js`` (same bucket / 24h lifecycle as screenshots).
Local: filesystem under ARTIFACT_ROOT. API + worker share the store on ECS.
"""

from __future__ import annotations

import logging
from uuid import uuid4

from rtb_backend.artifacts.store import get_artifact_store

_log = logging.getLogger("rtb.jobs.code_artifact")

CODE_CAP_BYTES = 500_000
JOB_CODE_PREFIX = "job-code/"


def store_code(code: str) -> str:
    data = (code or "").encode("utf-8")
    if len(data) > CODE_CAP_BYTES:
        raise ValueError("code_too_large")
    if not data.strip():
        raise ValueError("code_empty")
    aid = uuid4().hex
    key = f"{JOB_CODE_PREFIX}{aid}.js"
    get_artifact_store().put_bytes(key, data, content_type="application/javascript")
    return aid


def load_code(artifact_id: str) -> str | None:
    aid = (artifact_id or "").strip()
    if not aid or ".." in aid or "/" in aid or "\\" in aid:
        return None
    key = f"{JOB_CODE_PREFIX}{aid}.js"
    store = get_artifact_store()
    try:
        if not store.exists(key):
            return None
        data = store.get_bytes(key)
    except Exception:
        _log.info("code_artifact_load_failed id=%s", aid[:12])
        return None
    if len(data) > CODE_CAP_BYTES:
        return None
    return data.decode("utf-8")


def delete_code(artifact_id: str | None) -> None:
    aid = (artifact_id or "").strip()
    if not aid or ".." in aid or "/" in aid or "\\" in aid:
        return
    key = f"{JOB_CODE_PREFIX}{aid}.js"
    try:
        get_artifact_store().delete_bytes(key)
    except Exception:
        _log.info("code_artifact_delete_skipped id=%s", aid[:12])
