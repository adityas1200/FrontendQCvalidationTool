"""#9c job kind ``generate_script`` — templates + LLM + validate + persist.

Result shape (G5): ``{ target, generated_by, validation }`` only — no playwright
code in job JSON.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any
from uuid import UUID

from sqlalchemy import text

from rtb_backend.auth.rate_limit import SlidingWindowRateLimiter
from rtb_backend.db import session_scope
from rtb_backend.errors import ApiError
from rtb_backend.jobs.payload import assert_payload_ids_only
from rtb_backend.jobs.service import enqueue_job
from rtb_backend.scenarios.script_service import persist_generated_script
from rtb_backend.script_gen.assemble import try_working_templates
from rtb_backend.script_gen.context import load_generate_context
from rtb_backend.script_gen.llm import LlmNoCodeError, generate_via_llm
from rtb_backend.script_gen.validate_loop import (
    public_validation_shape,
    run_generate_validation_loop,
    validation_enabled,
    browserless_token_configured,
)

_log = logging.getLogger("rtb.jobs.generate_script")

KIND = "generate_script"
TARGETS = frozenset({"main", "reference"})

_generate_script_limiter = SlidingWindowRateLimiter(10, 60)

RESULT_REF_MAX_BYTES = 256 * 1024

DEFAULT_GENERATE_SCRIPT_HARD_CAP_S = 3540


def clear_generate_script_limiter() -> None:
    _generate_script_limiter.clear()


def allow_generate_script(actor_key: str) -> bool:
    return _generate_script_limiter.allow(actor_key)


def generate_script_hard_cap_s() -> int:
    """GENERATE_SCRIPT_HARD_CAP_S — LLM budget + attempts×660 (default 3540)."""
    raw = (os.environ.get("GENERATE_SCRIPT_HARD_CAP_S") or "").strip()
    if not raw:
        return DEFAULT_GENERATE_SCRIPT_HARD_CAP_S
    try:
        n = int(raw)
    except ValueError:
        return DEFAULT_GENERATE_SCRIPT_HARD_CAP_S
    return max(60, n)


def browserless_slots_for_validate_payload(payload: dict[str, Any]) -> int:
    """Y6 slots ONE validate attempt needs (0 when validate is off/skipped).

    Not stored at enqueue (W5): the job holds the slot only during each attempt.
    """
    if payload.get("skip_validate"):
        return 0
    if not validation_enabled(force_skip=False):
        return 0
    if not browserless_token_configured():
        return 0
    return 1


def _compact_result_ref(obj: dict[str, Any]) -> str:
    """G5: only target / generated_by / validation; ≤256 KiB."""
    validation = obj.get("validation") if isinstance(obj.get("validation"), dict) else {}
    clean = {
        "target": obj.get("target"),
        "generated_by": obj.get("generated_by"),
        "validation": public_validation_shape(validation)
        if validation
        else validation,
    }
    blob = json.dumps(clean, separators=(",", ":"), ensure_ascii=False)
    if len(blob.encode("utf-8")) > RESULT_REF_MAX_BYTES:
        raise ApiError(500, "result_ref_too_large")
    low = blob.lower()
    if "playwright_code" in low or "prompt" in low:
        raise ApiError(500, "result_ref_forbidden_field")
    return blob


def enqueue_generate_script(
    db,
    *,
    scenario_id: UUID | str,
    created_by: UUID | str,
    target: str = "main",
    skip_validate: bool | None = None,
    validate_max_attempts: int | None = None,
) -> UUID:
    sid = str(scenario_id)
    row = db.execute(
        text("SELECT id FROM public.scenarios WHERE id = CAST(:id AS uuid)"),
        {"id": sid},
    ).first()
    if not row:
        raise ApiError(404, "not_found")

    tgt = (target or "main").strip().lower()
    if tgt not in TARGETS:
        raise ApiError(400, "invalid_target")

    payload: dict[str, Any] = {
        "scenario_id": sid,
        "target": tgt,
    }
    if skip_validate is not None:
        payload["skip_validate"] = bool(skip_validate)
    if validate_max_attempts is not None:
        try:
            n = int(validate_max_attempts)
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_input") from None
        payload["validate_max_attempts"] = max(1, min(10, n))

    # W5: hold NO Browserless slot while queued/LLM-generating. A Y6 slot is taken
    # dynamically around each validate attempt only (see _validate_slot_guard).
    payload["browserless_slots"] = 0

    assert_payload_ids_only(payload)
    for banned in ("playwright_code", "code", "script", "prompt", "messages"):
        if banned in payload:
            raise ApiError(400, "job_payload_secret_key")

    return enqueue_job(
        db,
        kind=KIND,
        payload=payload,
        created_by=created_by,
        dedupe_key=f"generate_script:{sid}:{tgt}",
    )


def run_generate_script_core(
    db,
    *,
    scenario_id: str,
    target: str,
    skip_validate: bool | None = None,
    validate_max_attempts: int | None = None,
    force_skip_validate: bool = False,
    hard_cap_started: float | None = None,
    slot_guard: Any = None,
) -> dict[str, Any]:
    """Shared generate path (#9c) — also used inline by orchestrate.

    Returns ``{ playwright_code, generated_by, target, main_should_use_reference_source,
    cred_id, validation }``. Persists final script via ``persist_generated_script``.
    """
    import time as _time

    # G3: GENERATE_SCRIPT_HARD_CAP_S (240 LLM + 5×660) is measured from the start of
    # generate (before the LLM call), or from the caller's start (orchestrate child).
    started = hard_cap_started if hard_cap_started is not None else _time.monotonic()

    ctx = load_generate_context(db, scenario_id=scenario_id, target=target)
    scenario = ctx["scenario"]
    existing = ctx["existing_script"]
    tgt = "reference" if ctx["is_reference_target"] else "main"
    target_url = ctx["target_url"]
    template_meta: dict[str, Any] | None = None

    hit = try_working_templates(
        scenario=scenario,
        existing_script=existing,
        target=tgt,
        report_url=target_url,
    )
    if hit and hit.get("code"):
        code = hit["code"]
        generated_by = hit["generated_by"]
        path = "template"
        if isinstance(hit.get("meta"), dict):
            template_meta = hit["meta"]
    else:
        try:
            code = generate_via_llm(
                scenario=scenario,
                target_url=target_url,
                filter_combos=ctx["filter_combos"],
                cred=ctx["cred"],
                is_reference_target=ctx["is_reference_target"],
                main_should_use_reference_source=ctx["main_should_use_reference_source"],
                db=db,
            )
        except LlmNoCodeError:
            raise
        generated_by = "skill:llm"
        path = "llm"

    force_skip = force_skip_validate or bool(skip_validate)
    loop_payload: dict[str, Any] = {}
    if skip_validate is not None:
        loop_payload["skip_validate"] = skip_validate
    if validate_max_attempts is not None:
        loop_payload["validate_max_attempts"] = validate_max_attempts

    loop_out = run_generate_validation_loop(
        db,
        scenario_id=scenario_id,
        scenario=scenario,
        target=tgt,
        report_url=target_url,
        initial_code=code,
        generated_by=generated_by,
        meta=template_meta,
        filter_combos=ctx["filter_combos"],
        force_skip=force_skip,
        force_max_attempts=validate_max_attempts,
        hard_cap_started=started,
        slot_guard=slot_guard,
    )

    final_code = str(loop_out.get("playwright_code") or code)
    final_by = str(loop_out.get("generated_by") or generated_by)
    validation = loop_out.get("validation") if isinstance(loop_out.get("validation"), dict) else {}

    persist_generated_script(
        db,
        scenario_id=scenario_id,
        playwright_code=final_code,
        target=tgt,
        generated_by=final_by,
        main_uses_reference_source=bool(ctx["main_should_use_reference_source"]),
        credential_profile_id=ctx["cred_id"] if ctx["main_should_use_reference_source"] else None,
    )
    _log.info(
        "generate_script_ok scenario_id=%s target=%s path=%s generated_by=%s code_bytes=%s "
        "validate_passed=%s",
        scenario_id,
        tgt,
        path,
        final_by,
        len(final_code.encode("utf-8")),
        validation.get("passed"),
    )
    return {
        "playwright_code": final_code,
        "generated_by": final_by,
        "target": tgt,
        "main_should_use_reference_source": ctx["main_should_use_reference_source"],
        "cred_id": ctx["cred_id"],
        "validation": validation,
        "path": path,
    }


def _slot_poll_s() -> float:
    raw = (os.environ.get("GENERATE_SCRIPT_SLOT_POLL_S") or "").strip()
    try:
        return max(0.05, float(raw)) if raw else 2.0
    except ValueError:
        return 2.0


def _validate_slot_guard(job_id: Any, worker_id: str):
    """W5: per-attempt Y6 slot for a standalone generate_script job.

    Waits (polling) until a slot is free or ``deadline`` passes; yields whether a slot
    is held; always releases it afterwards. LLM generate/repair run outside this guard.
    """
    import time as _time
    from contextlib import contextmanager

    from rtb_backend.jobs.service import (
        release_job_browserless_slot,
        try_acquire_job_browserless_slot,
    )

    @contextmanager
    def guard(deadline: float):
        acquired = False
        poll = _slot_poll_s()
        while True:
            s = session_scope()
            try:
                acquired = try_acquire_job_browserless_slot(s, job_id, worker_id=worker_id)
                s.commit()
            except Exception:
                _log.exception("generate_script_slot_acquire_failed job_id=%s", job_id)
                s.rollback()
                acquired = False
            finally:
                s.close()
            if acquired or _time.monotonic() + poll > deadline:
                break
            _time.sleep(poll)
        try:
            yield acquired
        finally:
            if acquired:
                s = session_scope()
                try:
                    release_job_browserless_slot(s, job_id, worker_id=worker_id)
                    s.commit()
                except Exception:
                    _log.exception("generate_script_slot_release_failed job_id=%s", job_id)
                    s.rollback()
                finally:
                    s.close()

    return guard


def handle_generate_script(job: dict) -> tuple[str, str | None, str | None]:
    """Load context → templates → LLM → validate → persist."""
    payload = job.get("payload") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return "failed", None, "invalid_job_payload"
    try:
        assert_payload_ids_only(payload if isinstance(payload, dict) else {})
    except ApiError:
        return "failed", None, "job_payload_secret_key"

    sid = str(payload.get("scenario_id") or "").strip()
    tgt = str(payload.get("target") or "main").strip().lower()
    if not sid or tgt not in TARGETS:
        return "failed", None, "invalid_job_payload"

    skip_validate = payload.get("skip_validate")
    validate_max = payload.get("validate_max_attempts")

    db = session_scope()
    try:
        exists = db.execute(
            text("SELECT 1 FROM public.scenarios WHERE id = CAST(:id AS uuid)"),
            {"id": sid},
        ).first()
        if not exists:
            return "failed", None, "not_found"

        try:
            out = run_generate_script_core(
                db,
                scenario_id=sid,
                target=tgt,
                skip_validate=skip_validate if skip_validate is not None else None,
                validate_max_attempts=validate_max,
                slot_guard=(
                    _validate_slot_guard(job["id"], str(job.get("_worker_id") or ""))
                    if job.get("id") and job.get("_worker_id")
                    else None
                ),
            )
            db.commit()
        except LlmNoCodeError:
            try:
                db.rollback()
            except Exception:
                pass
            return "failed", None, "llm_bad_output"
        except ApiError as e:
            try:
                db.rollback()
            except Exception:
                pass
            code = getattr(e, "error", None) or getattr(e, "code", None) or "generate_failed"
            return "failed", None, str(code)
        except Exception:
            _log.exception("generate_script_failed scenario_id=%s", sid)
            try:
                db.rollback()
            except Exception:
                pass
            return "failed", None, "generate_failed"

        ref = _compact_result_ref(
            {
                "target": out["target"],
                "generated_by": out["generated_by"],
                "validation": out["validation"],
            }
        )
        return "succeeded", ref, None
    finally:
        db.close()