"""#11a orchestrate — sync start (O1): lock → 409 → runs insert → expand → enqueue children.

Child handlers are stubs until #11b. No analyze/heal. No agent-scripts (#9 paused).
#9c: missing canonical script → inline auto-gen in orchestrate_exec (Deno L1464/L1574).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.errors import ApiError
from rtb_backend.json_codec import json_dumps
from rtb_backend.jobs.service import enqueue_job

_log = logging.getLogger("rtb.jobs.orchestrate")

SCOPE_TYPES = frozenset({"workstream", "report", "scenario"})
ORCHESTRATE_CHILD_KINDS = frozenset({"orchestrate_report", "orchestrate_scenario"})
KIND_REPORT = "orchestrate_report"
KIND_SCENARIO = "orchestrate_scenario"


def clamp_concurrency(raw: Any) -> int:
    """Body / ORCHESTRATE_CONCURRENCY / BROWSERLESS_CONCURRENT → clamp 1–10, default 3."""
    if raw is None or raw == "":
        env = (
            os.environ.get("ORCHESTRATE_CONCURRENCY")
            or os.environ.get("BROWSERLESS_CONCURRENT")
            or "3"
        ).strip()
        try:
            n = int(env)
        except ValueError:
            n = 3
    else:
        try:
            n = int(raw)
        except (TypeError, ValueError):
            n = 3
    return max(1, min(n, 10))


def suite_main_ref_parallel() -> bool:
    """Parity with Deno SUITE_MAIN_REF_PARALLEL (default false / unset)."""
    raw = (os.environ.get("SUITE_MAIN_REF_PARALLEL") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def browserless_slots_for_suite_child() -> int:
    """O3: main∥ref parallel counts as 2 Browserless slots."""
    return 2 if suite_main_ref_parallel() else 1


def _scope_advisory_keys(scope_type: str, scope_id: str) -> tuple[int, int]:
    digest = hashlib.sha256(f"orch:{scope_type}:{scope_id}".encode("utf-8")).digest()
    k1 = int.from_bytes(digest[0:4], "big", signed=True)
    k2 = int.from_bytes(digest[4:8], "big", signed=True)
    return k1, k2


def _resolve_scope_ancestry(
    db: Session, scope_type: str, scope_id: str
) -> tuple[str | None, str | None]:
    """Return (report_id, workstream_id) for conflict checks."""
    report_id: str | None = None
    workstream_id: str | None = None
    if scope_type == "scenario":
        row = db.execute(
            text(
                """
                SELECT s.report_id::text AS report_id, r.workstream_id::text AS workstream_id
                FROM public.scenarios s
                LEFT JOIN public.reports r ON r.id = s.report_id
                WHERE s.id = CAST(:id AS uuid)
                """
            ),
            {"id": scope_id},
        ).mappings().first()
        if not row:
            raise ApiError(404, "not_found")
        report_id = row["report_id"]
        workstream_id = row["workstream_id"]
    elif scope_type == "report":
        report_id = scope_id
        row = db.execute(
            text(
                "SELECT workstream_id::text AS workstream_id FROM public.reports "
                "WHERE id = CAST(:id AS uuid)"
            ),
            {"id": scope_id},
        ).mappings().first()
        if not row:
            raise ApiError(404, "not_found")
        workstream_id = row["workstream_id"]
    elif scope_type == "workstream":
        workstream_id = scope_id
        exists = db.execute(
            text("SELECT 1 FROM public.workstreams WHERE id = CAST(:id AS uuid)"),
            {"id": scope_id},
        ).first()
        if not exists:
            raise ApiError(404, "not_found")
    else:
        raise ApiError(400, "invalid_scope_type")
    return report_id, workstream_id


def find_active_run_conflict(
    db: Session,
    scope_type: str,
    scope_id: str,
    *,
    exclude_run_id: str | None = None,
    parent_run_id: str | None = None,
) -> dict[str, Any] | None:
    """Port of Deno findActiveRunConflict — overlapping scenario/report/workstream.

    ``parent_run_id`` exemption: workstream child report runs must not 409 against
    their own parent workstream run (only that id; other overlaps still conflict).
    """
    report_id, workstream_id = _resolve_scope_ancestry(db, scope_type, scope_id)
    active = db.execute(
        text(
            """
            SELECT id::text AS id, scope_type, scope_id::text AS scope_id, started_at
            FROM public.runs
            WHERE status = 'running'
              AND scope_type IN ('scenario', 'report', 'workstream')
            ORDER BY started_at ASC NULLS LAST
            LIMIT 1000
            """
        )
    ).mappings().all()
    skip = {x for x in (exclude_run_id, parent_run_id) if x}
    candidates = [dict(r) for r in active if r["id"] not in skip]
    if not candidates:
        return None

    scenario_ids = list(
        {
            c["scope_id"]
            for c in candidates
            if c.get("scope_type") == "scenario" and c.get("scope_id")
        }
    )
    scenario_report: dict[str, str] = {}
    if scenario_ids:
        for row in db.execute(
            text(
                """
                SELECT id::text AS id, report_id::text AS report_id
                FROM public.scenarios
                WHERE id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            {"ids": scenario_ids},
        ).mappings().all():
            if row["id"] and row["report_id"]:
                scenario_report[row["id"]] = row["report_id"]

    direct_report_ids = [
        c["scope_id"]
        for c in candidates
        if c.get("scope_type") == "report" and c.get("scope_id")
    ]
    all_report_ids = list({*direct_report_ids, *scenario_report.values()})
    report_workstream: dict[str, str] = {}
    if all_report_ids:
        for row in db.execute(
            text(
                """
                SELECT id::text AS id, workstream_id::text AS workstream_id
                FROM public.reports
                WHERE id = ANY(CAST(:ids AS uuid[]))
                """
            ),
            {"ids": all_report_ids},
        ).mappings().all():
            if row["id"] and row["workstream_id"]:
                report_workstream[row["id"]] = row["workstream_id"]

    for run in candidates:
        st = run.get("scope_type")
        sid = run.get("scope_id")
        if st == "workstream":
            if sid == workstream_id:
                return run
        elif st == "report":
            if scope_type in ("scenario", "report") and sid == report_id:
                return run
            if scope_type == "workstream" and report_workstream.get(sid or "") == workstream_id:
                return run
        elif st == "scenario":
            if scope_type == "scenario" and sid == scope_id:
                return run
            active_report = scenario_report.get(sid or "")
            if scope_type == "report" and active_report == report_id:
                return run
            if (
                scope_type == "workstream"
                and active_report
                and report_workstream.get(active_report) == workstream_id
            ):
                return run
    return None


def _list_report_ids_for_workstream(db: Session, workstream_id: str) -> list[str]:
    rows = db.execute(
        text(
            """
            SELECT id::text AS id FROM public.reports
            WHERE workstream_id = CAST(:ws AS uuid)
            ORDER BY name NULLS LAST, id
            """
        ),
        {"ws": workstream_id},
    ).mappings().all()
    return [r["id"] for r in rows if r["id"]]


def _list_scenario_ids_for_report(db: Session, report_id: str) -> list[str]:
    rows = db.execute(
        text(
            """
            SELECT id::text AS id FROM public.scenarios
            WHERE report_id = CAST(:rid AS uuid)
              AND COALESCE(deferred, false) = false
            ORDER BY title NULLS LAST, id
            """
        ),
        {"rid": report_id},
    ).mappings().all()
    return [r["id"] for r in rows if r["id"]]


_ALLOWED_COMPARATORS = frozenset({"gte", "lte", "eq", "gt", "lt"})


def normalize_comparator(raw: Any) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip().lower()
    return s if s in _ALLOWED_COMPARATORS else None


def enqueue_orchestrate(
    db: Session,
    *,
    scope_type: str,
    scope_id: str,
    created_by: UUID | str | None = None,
    trigger_source: str = "manual",
    concurrency: Any = None,
    single_combo_id: str | None = None,
    schedule_id: str | None = None,
    existing_run_id: str | None = None,
    comparator_override: str | None = None,
) -> dict[str, Any]:
    """O1: one transaction under advisory lock — conflict → 409, else run + children.

    Returns ``{run_id, status, concurrency}`` (Deno L3105 shape).
    Accepts ``trigger_source`` including ``schedule`` / ``schedule_manual`` + ``schedule_id``.
    ``created_by=None`` for schedule-tick (#12 — Deno has no owner on scheduled runs).
    """
    st = (scope_type or "").strip()
    sid = str(scope_id or "").strip()
    if st not in SCOPE_TYPES or not sid:
        raise ApiError(400, "invalid_input")

    conc = clamp_concurrency(concurrency)
    trig = (trigger_source or "manual").strip()[:64] or "manual"
    combo = str(single_combo_id).strip() if single_combo_id else None
    sched = str(schedule_id).strip() if schedule_id else None
    slots = browserless_slots_for_suite_child()
    # Deno also loads schedules.comparator when schedule_id set; body override wins.
    # Look up only inside a savepoint so a missing column cannot abort the request tx.
    comparator = normalize_comparator(comparator_override)
    if comparator is None and sched:
        try:
            with db.begin_nested():
                row = db.execute(
                    text(
                        "SELECT comparator FROM public.schedules "
                        "WHERE id = CAST(:id AS uuid) LIMIT 1"
                    ),
                    {"id": sched},
                ).mappings().first()
                if row:
                    comparator = normalize_comparator(row.get("comparator"))
        except Exception:
            comparator = normalize_comparator(comparator_override)

    k1, k2 = _scope_advisory_keys(st, sid)
    db.execute(text("SELECT pg_advisory_xact_lock(:k1, :k2)"), {"k1": k1, "k2": k2})

    if existing_run_id:
        # Internal only (HTTP rejects). Require running + matching scope.
        run = db.execute(
            text(
                """
                SELECT id::text AS id, status, scope_type,
                       scope_id::text AS scope_id, summary
                FROM public.runs WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": str(existing_run_id)},
        ).mappings().first()
        if not run:
            raise ApiError(404, "not_found")
        if str(run["scope_type"] or "") != st or str(run["scope_id"] or "") != sid:
            raise ApiError(404, "not_found")
        if str(run["status"] or "") != "running":
            raise ApiError(409, "not_running")
        run_id = run["id"]
        # Child report path: enqueue scenarios under existing report run
        if st != "report":
            raise ApiError(400, "invalid_input")
        scenario_ids = _list_scenario_ids_for_report(db, sid)
        job_ids = _enqueue_scenario_children(
            db,
            run_id=run_id,
            scenario_ids=scenario_ids,
            created_by=created_by,
            concurrency=1,
            single_combo_id=None,
            browserless_slots=slots,
            trigger_source=trig,
            schedule_id=sched,
            report_id=sid,
            comparator=comparator,
        )
        return {
            "run_id": run_id,
            "status": run["status"] or "running",
            "concurrency": 1,
            "child_job_ids": [str(j) for j in job_ids],
        }

    conflict = find_active_run_conflict(db, st, sid)
    if conflict:
        raise ApiError(
            409,
            "RUN_ALREADY_ACTIVE",
            extra={
                "message": "An overlapping execution is already running.",
                "active_run_id": conflict["id"],
            },
        )

    if st == "workstream":
        report_ids = _list_report_ids_for_workstream(db, sid)
        summary: dict[str, Any] = {
            "pass": 0,
            "fail": 0,
            "total": 0,
            "done": 0,
            "child_count": len(report_ids),
            "concurrency": conc,
            "login_blocked_profiles": [],
        }
    else:
        report_ids = []
        summary = {
            "concurrency": conc,
            "login_blocked_profiles": [],
        }
    if comparator:
        summary["comparator"] = comparator
    if sched:
        summary["schedule_id"] = sched

    row = db.execute(
        text(
            """
            INSERT INTO public.runs
              (scope_type, scope_id, trigger_source, status, summary, started_at)
            VALUES
              (:st, CAST(:sid AS uuid), :trig, 'running', CAST(:sum AS jsonb), now())
            RETURNING id::text AS id
            """
        ),
        {
            "st": st,
            "sid": sid,
            "trig": trig,
            "sum": json_dumps(summary),
        },
    ).mappings().first()
    if not row:
        raise ApiError(500, "run_create_failed")
    run_id = row["id"]

    child_job_ids: list[UUID] = []
    if st == "workstream":
        # Decision 4 / O1: per-report children (not per-scenario) under parent run.
        # Expand is DB-only — do not reserve Browserless slots here. Slot budget is
        # for orchestrate_scenario / playwright under each child report run; holding
        # slots during expand starved brand suites when BROWSERLESS_CONCURRENT is low.
        for rid in report_ids:
            jid = enqueue_job(
                db,
                kind=KIND_REPORT,
                payload={
                    "parent_run_id": run_id,
                    "report_id": rid,
                    "concurrency": 1,
                    "trigger_source": trig,
                    "schedule_id": sched,
                    "browserless_slots": 0,
                    "comparator": comparator,
                },
                created_by=created_by,
                dedupe_key=f"orch_report:{run_id}:{rid}",
                run_id=run_id,
            )
            child_job_ids.append(jid)
    elif st == "report":
        scenario_ids = _list_scenario_ids_for_report(db, sid)
        child_job_ids = _enqueue_scenario_children(
            db,
            run_id=run_id,
            scenario_ids=scenario_ids,
            created_by=created_by,
            concurrency=conc,
            single_combo_id=None,
            browserless_slots=slots,
            trigger_source=trig,
            schedule_id=sched,
            report_id=sid,
            comparator=comparator,
        )
    else:  # scenario
        child_job_ids = _enqueue_scenario_children(
            db,
            run_id=run_id,
            scenario_ids=[sid],
            created_by=created_by,
            concurrency=1,
            single_combo_id=combo,
            browserless_slots=slots,
            trigger_source=trig,
            schedule_id=sched,
            report_id=None,
            comparator=comparator,
        )

    _log.info(
        "orchestrate_enqueued run_id=%s scope=%s/%s children=%s concurrency=%s",
        run_id,
        st,
        sid[:8],
        len(child_job_ids),
        conc,
    )
    return {
        "run_id": run_id,
        "status": "running",
        "concurrency": conc,
        "child_job_ids": [str(j) for j in child_job_ids],
    }


def _enqueue_scenario_children(
    db: Session,
    *,
    run_id: str,
    scenario_ids: list[str],
    created_by: UUID | str | None,
    concurrency: int,
    single_combo_id: str | None,
    browserless_slots: int,
    trigger_source: str,
    schedule_id: str | None,
    report_id: str | None,
    comparator: str | None = None,
) -> list[UUID]:
    out: list[UUID] = []
    for scid in scenario_ids:
        payload: dict[str, Any] = {
            "scenario_id": scid,
            "concurrency": concurrency,
            "trigger_source": trigger_source,
            "schedule_id": schedule_id,
            "browserless_slots": browserless_slots,
            "single_combo_id": single_combo_id,
            "report_id": report_id,
            "comparator": comparator,
            # #9c: exec does inline auto-gen; this label stays fail_row for API shape
            "script_missing_policy": "fail_row",
        }
        jid = enqueue_job(
            db,
            kind=KIND_SCENARIO,
            payload=payload,
            created_by=created_by,
            dedupe_key=f"orch_scenario:{run_id}:{scid}:{single_combo_id or '-'}",
            run_id=run_id,
        )
        out.append(jid)
    return out


def finalize_run(db: Session, run_id: str | UUID | None) -> str | None:
    """#11c: idempotent CAS finalizer (see jobs.finalize)."""
    from rtb_backend.jobs.finalize import finalize_run as _finalize

    return _finalize(db, run_id)


def handle_orchestrate_report(job: dict) -> tuple[str, str | None, str | None]:
    from rtb_backend.jobs.orchestrate_exec import handle_orchestrate_report_exec

    return handle_orchestrate_report_exec(job)


def handle_orchestrate_scenario(job: dict) -> tuple[str, str | None, str | None]:
    from rtb_backend.jobs.orchestrate_exec import handle_orchestrate_scenario_exec

    return handle_orchestrate_scenario_exec(job)
