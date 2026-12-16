"""Job kind ``playwright_runtime`` (#10b) — enqueue + worker handler (no early runs / P13)."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.browserless.errors import mask_browserless_payload
from rtb_backend.browserless.kpis import extract_kpis_from_run
from rtb_backend.browserless.runner import FunctionRunner, ScriptRunner
from rtb_backend.browserless.timeouts import playwright_job_hard_cap_s
from rtb_backend.browserless.wrap import prepare_wrapped_script
from rtb_backend.credentials.resolve import resolve_mstr_secret
from rtb_backend.db import session_scope
from rtb_backend.errors import ApiError
from rtb_backend.jobs.code_artifact import CODE_CAP_BYTES, delete_code, load_code, store_code
from rtb_backend.jobs.payload import assert_payload_ids_only
from rtb_backend.jobs.service import (
    PLAYWRIGHT_JOB_KIND,
    enqueue_job,
    is_job_cancel_requested,
    update_job_progress,
)

_log = logging.getLogger("rtb.jobs.playwright")

PROGRESS_CAP_BYTES = 256 * 1024
REF_CODE_KEY = "__reference_playwright_code"

# Pytest injects a ScriptRunner
_RUNNER_OVERRIDE: ScriptRunner | None = None


def set_playwright_runner_override(runner: ScriptRunner | None) -> None:
    global _RUNNER_OVERRIDE
    _RUNNER_OVERRIDE = runner


def _fingerprint(obj: Any) -> str:
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def _advisory_keys(scenario_id: str, target: str, mode: str) -> tuple[int, int]:
    digest = hashlib.sha256(f"pw:{scenario_id}:{target}:{mode}".encode("utf-8")).digest()
    k1 = int.from_bytes(digest[0:4], "big", signed=True)
    k2 = int.from_bytes(digest[4:8], "big", signed=True)
    return k1, k2


def _cap_progress(progress: dict[str, Any]) -> dict[str, Any]:
    """P10: keep KPIs / small fields; drop HTML dumps; cap 256 KiB."""
    out: dict[str, Any] = {}
    for k in (
        "phase",
        "provider",
        "mode",
        "requested_mode",
        "fallback_reason",
        "screenshot_key",
        "truncated",
        "kpis",
        "ok",
        "error_code",
        "cancel_requested",
        "raw_js_retried",
        "run_id",
        "test_result_ids",
        "target_run_id",
    ):
        if k in progress:
            out[k] = progress[k]
    extracted = progress.get("extracted")
    if isinstance(extracted, dict):
        slim: dict[str, Any] = {}
        for k in ("ok", "error", "url"):
            if k in extracted:
                slim[k] = extracted[k]
        # Prefer nested result KPIs only
        result = extracted.get("result")
        if isinstance(result, dict):
            kpis = result.get("kpis") if isinstance(result.get("kpis"), dict) else None
            if kpis is not None:
                slim["result"] = {"kpis": kpis}
            else:
                # drop large text/html keys
                slim_result = {
                    rk: rv
                    for rk, rv in result.items()
                    if rk.lower() not in {"html", "text", "page_content", "screenshot", "screenshot_b64"}
                    and not (isinstance(rv, str) and len(rv) > 2000)
                }
                slim["result"] = slim_result
        out["extracted"] = slim
    raw = json.dumps(out, separators=(",", ":"), default=str)
    if len(raw.encode("utf-8")) <= PROGRESS_CAP_BYTES:
        return out
    # Aggressive truncate — keep RD4 ids
    out = {
        "phase": out.get("phase"),
        "ok": out.get("ok"),
        "kpis": out.get("kpis") or {},
        "screenshot_key": None,
        "truncated": True,
        "error_code": out.get("error_code"),
        "provider": out.get("provider"),
        "mode": out.get("mode"),
        "requested_mode": out.get("requested_mode"),
        "run_id": out.get("run_id"),
        "test_result_ids": out.get("test_result_ids"),
        "target_run_id": out.get("target_run_id"),
    }
    out["truncated"] = True
    return out


def enqueue_playwright_runtime(
    db: Session,
    *,
    scenario_id: UUID | str,
    created_by: UUID | str,
    mode: str = "headless",
    target: str = "main",
    code: str | None = None,
    filter_combinations: list[Any] | None = None,
    script_version_id: str | None = None,
    target_run_id: str | UUID | None = None,
) -> UUID:
    """Enqueue under advisory xact lock. Returns existing job_id on active dedupe (P3/P4).

    K1: optional ``target_run_id`` (UUID only) for reference expected updates.
    """
    sid = str(scenario_id)
    mode_s = mode if mode in ("headless", "headed") else "headless"
    tgt = "reference" if target == "reference" else "main"

    # Ensure scenario exists (404)
    from rtb_backend.scenarios.service import get_scenario_or_404

    scen = get_scenario_or_404(db, UUID(sid))
    report_id = str(scen["report_id"])

    tid: str | None = None
    if target_run_id is not None and str(target_run_id).strip():
        try:
            tid = str(UUID(str(target_run_id).strip()))
        except ValueError as e:
            raise ApiError(400, "invalid_target_run_id") from e

    code_artifact_id: str | None = None
    script_hash = "saved"
    if isinstance(code, str) and code.strip():
        raw = code.encode("utf-8")
        if len(raw) > CODE_CAP_BYTES:
            raise ApiError(400, "code_too_large")
        code_artifact_id = store_code(code)
        script_hash = _fingerprint({"code_sha": hashlib.sha256(raw).hexdigest()})
    elif script_version_id:
        script_hash = f"ver:{script_version_id}"
    else:
        script_hash = "db"

    filters = filter_combinations if isinstance(filter_combinations, list) else []
    filters_hash = _fingerprint(filters)
    tid_part = tid or "-"
    dedupe = f"playwright_runtime:{sid}:{tgt}:{mode_s}:{script_hash}:{filters_hash}:{tid_part}"

    k1, k2 = _advisory_keys(sid, tgt, mode_s)
    db.execute(text("SELECT pg_advisory_xact_lock(:k1, :k2)"), {"k1": k1, "k2": k2})

    existing = db.execute(
        text(
            """
            SELECT id FROM public.worker_jobs
            WHERE dedupe_key = :d AND status IN ('queued', 'running')
            LIMIT 1
            """
        ),
        {"d": dedupe},
    ).first()
    if existing:
        if code_artifact_id:
            delete_code(code_artifact_id)
        return UUID(str(existing[0]))

    payload: dict[str, Any] = {
        "scenario_id": sid,
        "report_id": report_id,
        "target": tgt,
        "mode": mode_s,
        "script_hash": script_hash,
        "filters_hash": filters_hash,
    }
    if filters:
        payload["filter_combinations"] = filters
    if script_version_id:
        payload["script_version_id"] = str(script_version_id)
    if code_artifact_id:
        payload["code_artifact_id"] = code_artifact_id
    if tid:
        payload["target_run_id"] = tid

    assert_payload_ids_only(payload)
    return enqueue_job(
        db,
        kind=PLAYWRIGHT_JOB_KIND,
        payload=payload,
        created_by=created_by,
        dedupe_key=dedupe,
        run_id=None,
    )


def _load_script_body(db: Session, scenario_id: str, target: str, artifact_id: str | None) -> str:
    if artifact_id:
        body = load_code(artifact_id)
        if body:
            return body
    from rtb_backend.scenarios.script_service import get_canonical_script

    script = get_canonical_script(db, UUID(scenario_id))
    if not script:
        raise ApiError(404, "script_not_found")
    if target == "reference":
        spec = script.get("assertion_spec") or {}
        if isinstance(spec, str):
            try:
                spec = json.loads(spec)
            except json.JSONDecodeError:
                spec = {}
        code = str((spec or {}).get(REF_CODE_KEY) or "").strip()
    else:
        code = str(script.get("playwright_code") or "").strip()
    if not code:
        raise ApiError(400, "no_script")
    return code


def _resolve_creds_and_url(
    db: Session, scenario_id: str, target: str
) -> tuple[dict[str, Any] | None, str | None]:
    base = db.execute(
        text(
            """
            SELECT
              s.reference_url AS scenario_ref_url,
              r.url AS report_url,
              r.reference_url AS report_ref_url,
              r.credential_profile_id AS report_cred,
              r.reference_credential_profile_id AS report_ref_cred
            FROM public.scenarios s
            JOIN public.reports r ON r.id = s.report_id
            WHERE s.id = CAST(:sid AS uuid)
            """
        ),
        {"sid": scenario_id},
    ).mappings().first()
    if not base:
        return None, None

    script = db.execute(
        text(
            """
            SELECT credential_profile_id, reference_credential_profile_id
            FROM public.scripts
            WHERE scenario_id = CAST(:sid AS uuid)
            ORDER BY created_at DESC
            LIMIT 1
            """
        ),
        {"sid": scenario_id},
    ).mappings().first()

    script_cred = script["credential_profile_id"] if script else None
    script_ref = script["reference_credential_profile_id"] if script else None

    if target == "reference":
        cred_id = script_ref or base["report_ref_cred"] or script_cred or base["report_cred"]
        report_url = base["scenario_ref_url"] or base["report_ref_url"] or base["report_url"]
    else:
        cred_id = script_cred or base["report_cred"]
        report_url = base["report_url"]

    if not cred_id:
        return None, report_url

    cred = db.execute(
        text(
            """
            SELECT username, login_url, password_secret_ref
            FROM public.credential_profiles
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": str(cred_id)},
    ).mappings().first()
    if not cred:
        return None, report_url
    try:
        password = resolve_mstr_secret(cred.get("password_secret_ref"))
    except RuntimeError as e:
        raise ApiError(500, "credential_unavailable") from e
    return {
        "username": cred.get("username") or "",
        "password": password or "",
        "loginUrl": cred.get("login_url") or "",
    }, report_url


def _looks_like_login_failure(payload: dict[str, Any] | None) -> bool:
    """Structured auth classifier only — never scan whole JSON for the word ``login``.

    Date templates return ``timings.login`` (phase duration). The old whole-payload
    regex treated that as ``login_failed`` and aborted successful Browserless runs.
    """
    if not payload:
        return False
    from rtb_backend.jobs.persist_manual_run import looks_like_login_failure

    # Browserless wrap shape: { ok, error, result, url } — also accept FE { extracted }.
    if looks_like_login_failure(payload):
        return True
    inner = payload.get("result") if isinstance(payload.get("result"), dict) else None
    if inner and looks_like_login_failure(inner):
        return True
    extracted = payload.get("extracted") if isinstance(payload.get("extracted"), dict) else None
    if extracted and looks_like_login_failure(extracted):
        return True
    return False


def handle_playwright_runtime(job: dict) -> tuple[str, str | None, str | None]:
    """Worker entry. max_attempts=1. Persist runs/results on success (10c / K1–K4)."""
    job_id = job["id"]
    worker_id = job.get("_worker_id") or "worker"
    payload = job.get("payload") or {}
    scenario_id = str(payload.get("scenario_id") or "")
    target = "reference" if payload.get("target") == "reference" else "main"
    mode = "headed" if payload.get("mode") == "headed" else "headless"
    artifact_id = payload.get("code_artifact_id")
    filters = payload.get("filter_combinations") if isinstance(payload.get("filter_combinations"), list) else []
    target_run_id = payload.get("target_run_id")
    created_by = str(job["created_by"]) if job.get("created_by") else None

    abort_event = threading.Event()
    stop_watch = threading.Event()
    password_for_mask = ""

    def _watch() -> None:
        # P7: poll cancel ≤5s; abort Browserless HTTP
        while not stop_watch.wait(1.0):
            db = session_scope()
            try:
                if is_job_cancel_requested(db, job_id):
                    abort_event.set()
                    return
            except Exception:
                pass
            finally:
                db.close()

    watch = threading.Thread(target=_watch, name=f"pw-cancel-{job_id}", daemon=True)
    watch.start()

    hard_deadline = time.monotonic() + playwright_job_hard_cap_s()
    progress: dict[str, Any] = {
        "phase": "wrapping",
        "screenshot_key": None,
        "requested_mode": mode,
        "mode": "headless" if mode == "headed" else mode,
    }
    if mode == "headed":
        progress["fallback_reason"] = (
            "headed requested; ECS/runtime uses Browserless headless "
            "(local-chrome parity deferred)"
        )

    db = session_scope()
    try:
        if is_job_cancel_requested(db, job_id):
            return "cancelled", None, "cancelled"
        if time.monotonic() > hard_deadline:
            return "failed", None, "job_hard_cap"

        update_job_progress(db, job_id, worker_id=worker_id, progress=_cap_progress(progress))
        db.commit()

        code = _load_script_body(db, scenario_id, target, artifact_id)
        creds, report_url = _resolve_creds_and_url(db, scenario_id, target)
        if creds and creds.get("password"):
            password_for_mask = str(creds["password"])
        wrapped = prepare_wrapped_script(code, creds, report_url, filters)
        # Never log wrapped/code
        progress["phase"] = "browserless"
        update_job_progress(db, job_id, worker_id=worker_id, progress=_cap_progress(progress))
        db.commit()
    except ApiError as e:
        stop_watch.set()
        delete_code(artifact_id if isinstance(artifact_id, str) else None)
        return "failed", None, e.error
    except Exception:
        _log.exception("playwright_prepare_failed job=%s", job_id)
        stop_watch.set()
        delete_code(artifact_id if isinstance(artifact_id, str) else None)
        return "failed", None, "playwright_prepare_failed"
    finally:
        db.close()

    if abort_event.is_set():
        stop_watch.set()
        delete_code(artifact_id if isinstance(artifact_id, str) else None)
        return "cancelled", None, "cancelled"

    runner: ScriptRunner = _RUNNER_OVERRIDE or FunctionRunner()
    result = runner.run(wrapped, abort_event=abort_event)

    stop_watch.set()
    watch.join(timeout=2.0)
    delete_code(artifact_id if isinstance(artifact_id, str) else None)

    if result.error_code == "browserless_aborted" or abort_event.is_set():
        return "cancelled", None, "cancelled"

    if not result.ok:
        return "failed", None, result.error_code or "browserless_error"

    raw = result.payload or {}
    # Never retry after login failure (P6) — FunctionRunner already did content-type retry only
    if _looks_like_login_failure(raw):
        progress.update(
            {
                "phase": "done",
                "ok": False,
                "error_code": "login_failed",
                "provider": result.provider,
                "raw_js_retried": result.raw_js_retried,
            }
        )
        db = session_scope()
        try:
            safe = mask_browserless_payload(
                _cap_progress(progress),
                password=password_for_mask or None,
            )
            update_job_progress(db, job_id, worker_id=worker_id, progress=safe if isinstance(safe, dict) else progress)
            db.commit()
        finally:
            db.close()
        return "failed", None, "login_failed"

    from rtb_backend.jobs.persist_manual_run import (
        extract_screenshot_png,
        persist_main_manual_run,
        persist_reference_expected,
        should_persist_results,
        top_level_error_message,
    )

    # FE-shaped payload for K2 gate (~L681–684)
    inner = raw.get("data", raw) if isinstance(raw.get("data"), dict) else raw
    fe_payload: dict[str, Any] = (
        raw if isinstance(raw.get("extracted"), dict) else {"extracted": inner, **{k: v for k, v in raw.items() if k != "data"}}
    )
    if not isinstance(fe_payload.get("extracted"), dict):
        fe_payload = {"extracted": inner if isinstance(inner, dict) else {"ok": True}}

    if not should_persist_results(fe_payload):
        err = top_level_error_message(fe_payload) or "Run failed"
        progress.update(
            {
                "phase": "done",
                "ok": False,
                "error_code": "run_failed",
                # Masked human text for FE toast (U1 / today L782) — never rely on error_code alone
                "message": err,
                "provider": result.provider,
                "raw_js_retried": result.raw_js_retried,
            }
        )
        db = session_scope()
        try:
            safe = mask_browserless_payload(
                _cap_progress(progress),
                password=password_for_mask or None,
            )
            update_job_progress(
                db, job_id, worker_id=worker_id, progress=safe if isinstance(safe, dict) else progress
            )
            db.commit()
        finally:
            db.close()
        return "failed", None, "run_failed" if err else "run_failed"

    kpis = extract_kpis_from_run(fe_payload)
    png = extract_screenshot_png(fe_payload) or extract_screenshot_png(raw if isinstance(raw, dict) else {})
    screenshot_key: str | None = None
    run_id_out: str | None = None

    db = session_scope()
    try:
        if is_job_cancel_requested(db, job_id):
            return "cancelled", None, "cancelled"

        crit = "medium"
        try:
            crow = db.execute(
                text("SELECT criticality FROM public.scenarios WHERE id = CAST(:sid AS uuid)"),
                {"sid": scenario_id},
            ).first()
            if crow and crow[0]:
                crit = str(crow[0])
        except Exception:
            pass

        test_result_ids: list[str] = []
        if target == "reference":
            # K1: update expected on target_run_id only; no insert when no rows (U3 parity)
            if target_run_id:
                persist_reference_expected(
                    db,
                    scenario_id=scenario_id,
                    target_run_id=str(target_run_id),
                    payload=fe_payload,
                    filter_combinations=filters,
                )
                run_id_out = str(target_run_id)
                test_result_ids = [
                    str(r[0])
                    for r in db.execute(
                        text(
                            """
                            SELECT id FROM public.test_results
                            WHERE run_id = CAST(:rid AS uuid)
                            ORDER BY id
                            """
                        ),
                        {"rid": run_id_out},
                    ).fetchall()
                ]
        else:
            run_id_out, screenshot_key, test_result_ids = persist_main_manual_run(
                db,
                scenario_id=scenario_id,
                created_by=created_by,
                payload=fe_payload,
                filter_combinations=filters,
                criticality=crit,
                screenshot_png=png,
            )
            if run_id_out:
                db.execute(
                    text(
                        """
                        UPDATE public.worker_jobs
                        SET run_id = CAST(:rid AS uuid)
                        WHERE id = CAST(:jid AS uuid)
                        """
                    ),
                    {"rid": run_id_out, "jid": str(job_id)},
                )

        progress.update(
            {
                "phase": "done",
                "ok": True,
                "kpis": kpis if isinstance(kpis, dict) else {},
                "extracted": fe_payload.get("extracted")
                if isinstance(fe_payload.get("extracted"), dict)
                else {"ok": True},
                "provider": result.provider,
                "screenshot_key": screenshot_key,
                "raw_js_retried": result.raw_js_retried,
                "run_id": run_id_out,
                "test_result_ids": test_result_ids,
                "target_run_id": str(target_run_id) if target_run_id else None,
            }
        )
        capped = _cap_progress(progress)
        safe = mask_browserless_payload(capped, password=password_for_mask or None)
        if not isinstance(safe, dict):
            safe = capped
        update_job_progress(db, job_id, worker_id=worker_id, progress=safe)
        db.commit()
    except Exception:
        _log.exception("playwright_persist_failed job=%s", job_id)
        try:
            db.rollback()
        except Exception:
            pass
        return "failed", None, "persist_failed"
    finally:
        db.close()

    return "succeeded", f"playwright:{job_id}", None
