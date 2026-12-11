"""Job kind ``scenarios`` — generate-scenarios (#6), append + per-row skip (T1)."""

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
from rtb_backend.jobs.prompt_caps import cap_json, cap_text
from rtb_backend.jobs.service import enqueue_job
from rtb_backend.llm.client import call_agent
from rtb_backend.llm.fake import get_llm_transport_override
from rtb_backend.llm.json_parse import try_parse_json
from rtb_backend.runs.sanitize import mask_secrets_in_text

_log = logging.getLogger("rtb.jobs.scenarios_gen")

CONTEXT_CAP = 8_000
EXISTING_BLOCK_CAP = 8_000
KPI_CONFIG_CAP = 8_000
TITLE_MAX = 200
DESC_MAX = 4_000
MAX_SCENARIOS = 8

ALLOWED_TYPES = frozenset({"warehouse_match", "reference_match", "trend", "range_check"})
ALLOWED_OPS = frozenset({"eq", "lte", "gte", "gt", "lt"})
ALLOWED_UNITS = frozenset({"pct", "abs"})

_scenarios_limiter = SlidingWindowRateLimiter(5, 60)

SCENARIOS_SYSTEM = (
    "You generate BI report test scenarios. "
    "The user's context is the PRIMARY signal: infer from it which scenario types are actually needed "
    "and ONLY generate those types. Do not add extra types the user didn't ask for or imply. "
    "Allowed types: warehouse_match | reference_match | trend | range_check. "
    "TYPE RULES (STRICT): "
    "- warehouse_match = any Frontend/UI value compared against Backend/Warehouse/DB/SQL data. "
    "This applies REGARDLESS of whether the UI source is the main report URL or the reference URL. "
    "- reference_match = UI value on one screen/URL compared against UI value on ANOTHER screen/URL "
    "(UI-to-UI). Never use reference_match when one side is backend/warehouse/SQL. "
    "- trend = time-series/period-over-period checks. range_check = value within expected bounds. "
    "Do NOT duplicate an existing scenario only when it has the SAME type and the SAME explicit target. "
    "If the context implies only one type, return only that type. If nothing new is warranted, return an empty array. "
    "KPI EXTRACTION (mandatory): For every scenario, populate a `kpis` array. "
    "For type = warehouse_match: emit ONE scenario PER KPI; each warehouse_match `kpis` array must contain exactly one KPI. "
    "Each KPI item MUST be: { name: string, tolerance: number, unit: 'pct' | 'abs', op: 'eq' | 'lte' | 'gte' | 'gt' | 'lt' }. "
    "Reply ONLY with JSON: {scenarios:[{title,description,type,kpis:[{name,tolerance,unit,op}]}]}."
)


def clear_scenarios_gen_limiter() -> None:
    _scenarios_limiter.clear()


def allow_scenarios_gen(actor_key: str) -> bool:
    return _scenarios_limiter.allow(actor_key)


def _transport():
    return get_llm_transport_override()


def enqueue_generate_scenarios(
    db,
    *,
    report_id: UUID | str,
    created_by: UUID | str,
    context: str,
) -> UUID:
    rid = str(report_id)
    row = db.execute(
        text("SELECT id FROM public.reports WHERE id = CAST(:id AS uuid)"),
        {"id": rid},
    ).first()
    if not row:
        raise ApiError(404, "not_found")

    ctx = (context or "").strip()
    if not ctx:
        raise ApiError(400, "context_required")

    masked = mask_secrets_in_text(ctx) or ctx
    payload = {
        "report_id": rid,
        "context": cap_text(masked, CONTEXT_CAP),
    }
    assert_payload_ids_only(payload)
    return enqueue_job(
        db,
        kind="scenarios",
        payload=payload,
        created_by=created_by,
        dedupe_key=f"scenarios:{rid}",
    )


def _validate_kpi(k: Any) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(k, dict):
        return None, "invalid_kpi"
    name = str(k.get("name") or "").strip()
    if not name or len(name) > 200:
        return None, "invalid_kpi"
    op = str(k.get("op") or "eq").strip()
    if op not in ALLOWED_OPS:
        return None, "invalid_kpi_op"
    unit = str(k.get("unit") or "pct").strip()
    if unit not in ALLOWED_UNITS:
        return None, "invalid_kpi_unit"
    try:
        tol = float(k.get("tolerance") if k.get("tolerance") is not None else 0)
    except (TypeError, ValueError):
        return None, "invalid_kpi_tolerance"
    if not (tol == tol):  # NaN
        return None, "invalid_kpi_tolerance"
    return {"name": name, "tolerance": tol, "unit": unit, "op": op}, None


def validate_scenario_row(s: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Return (normalized_row, error_code). Invalid → skipped with error_code (T1)."""
    if not isinstance(s, dict):
        return None, "invalid_scenario"
    title = str(s.get("title") or "").strip()
    if not title or len(title) > TITLE_MAX:
        return None, "invalid_title"
    desc = str(s.get("description") or "").strip()
    if not desc or len(desc) > DESC_MAX:
        return None, "invalid_description"
    stype = str(s.get("type") or "warehouse_match").strip()
    if stype not in ALLOWED_TYPES:
        return None, "invalid_type"
    kpis_raw = s.get("kpis") if isinstance(s.get("kpis"), list) else []
    kpis: list[dict[str, Any]] = []
    for k in kpis_raw:
        nk, err = _validate_kpi(k)
        if err:
            # Skip bad KPI entries silently for non-warehouse; warehouse needs exact one.
            if stype == "warehouse_match":
                return None, err
            continue
        assert nk is not None
        kpis.append(nk)
    if stype == "warehouse_match" and len(kpis) != 1:
        return None, "warehouse_match_one_kpi"
    return {
        "title": title,
        "description": desc,
        "type": stype,
        "kpis": kpis,
    }, None


def _insert_valid_batch(db, report_id: str, rows: list[dict[str, Any]]) -> int:
    """Insert all valid scenarios + draft scripts in the current transaction."""
    inserted = 0
    for s in rows:
        sid = db.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, description, type)
                VALUES (gen_random_uuid(), CAST(:rid AS uuid), :title, :desc, :stype)
                RETURNING id
                """
            ),
            {
                "rid": report_id,
                "title": s["title"],
                "desc": s["description"],
                "stype": s["type"],
            },
        ).scalar_one()
        inserted += 1
        kpis = s.get("kpis") or []
        if not kpis:
            continue
        kpi_names = [k["name"] for k in kpis]
        kpi_tolerances = {
            k["name"]: {"value": k["tolerance"], "unit": k["unit"], "op": k["op"]}
            for k in kpis
        }
        assertion_spec = {"kpis": kpi_names, "kpi_tolerances": kpi_tolerances}
        db.execute(
            text(
                """
                INSERT INTO public.scripts (id, scenario_id, assertion_spec, debug_status)
                VALUES (
                  gen_random_uuid(), CAST(:sid AS uuid),
                  CAST(:spec AS jsonb), 'draft'
                )
                """
            ),
            {"sid": str(sid), "spec": json.dumps(assertion_spec)},
        )
    return inserted


def handle_scenarios(job: dict) -> tuple[str, str | None, str | None]:
    payload = job.get("payload") or {}
    rid = payload.get("report_id")
    if not rid:
        return "failed", None, "invalid_job_payload"
    try:
        assert_payload_ids_only(payload)
    except ApiError:
        return "failed", None, "job_payload_secret_key"

    db = session_scope()
    try:
        report = db.execute(
            text(
                """
                SELECT id, name, url, kpi_config
                FROM public.reports WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": str(rid)},
        ).mappings().first()
        if not report:
            return "failed", None, "not_found"

        existing = db.execute(
            text(
                """
                SELECT title, description, type FROM public.scenarios
                WHERE report_id = CAST(:rid AS uuid)
                ORDER BY created_at NULLS LAST
                LIMIT 200
                """
            ),
            {"rid": str(rid)},
        ).mappings().all()
        existing_block = ""
        if existing:
            lines = [
                f"{i + 1}. [{r['type']}] {r['title']} — {r['description'] or ''}"
                for i, r in enumerate(existing)
            ]
            existing_block = (
                "\n\nExisting scenarios (DO NOT duplicate — skip anything overlapping in intent):\n"
                + "\n".join(lines)
            )
            existing_block = cap_text(existing_block, EXISTING_BLOCK_CAP)

        ctx = cap_text(payload.get("context") or "", CONTEXT_CAP)
        user = (
            f"Report: {cap_text(report.get('name'), 500)}\n"
            f"URL: {cap_text(report.get('url'), 1000)}\n"
            f"KPIs: {cap_json(report.get('kpi_config'), KPI_CONFIG_CAP)}"
            f"\n\nUser context (authoritative):\n{ctx}"
            f"{existing_block}"
            f"\n\nGenerate only the scenarios the user context calls for (0-6). No filler."
        )
        raw = call_agent(
            agent_key="scenarios",
            messages=[
                {"role": "system", "content": SCENARIOS_SYSTEM},
                {"role": "user", "content": user},
            ],
            json_mode=True,
            transport=_transport(),
            env={
                "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", "test-key"),
                "ANTHROPIC_BASE_URL": os.environ.get(
                    "ANTHROPIC_BASE_URL", "https://llm.test.invalid/anthropic"
                ),
            },
        )
        parsed = try_parse_json(raw)
        if parsed is None or not isinstance(parsed, dict) or not isinstance(
            parsed.get("scenarios"), list
        ):
            return "failed", None, "llm_bad_output"

        scenarios_in = (parsed.get("scenarios") or [])[:MAX_SCENARIOS]
        skipped: list[dict[str, str]] = []
        valid: list[dict[str, Any]] = []
        generated_titles: list[str] = []
        for s in scenarios_in:
            title_guess = (
                str(s.get("title") or "").strip()
                if isinstance(s, dict)
                else "Untitled scenario"
            ) or "Untitled scenario"
            if isinstance(s, dict) and s.get("title"):
                generated_titles.append(str(s["title"]).strip())
            row, err = validate_scenario_row(s)
            if err or row is None:
                skipped.append({"title": title_guess, "error_code": err or "invalid_scenario"})
                continue
            valid.append(row)
            if row["title"] not in generated_titles:
                generated_titles.append(row["title"])

        # Deduplicate titles list to match Deno: map of AI titles that are truthy
        generated_titles = [
            str(s.get("title") or "").strip()
            for s in scenarios_in
            if isinstance(s, dict) and str(s.get("title") or "").strip()
        ]

        try:
            inserted = _insert_valid_batch(db, str(rid), valid)
            db.commit()
        except Exception:
            _log.exception("scenarios_gen_insert_failed")
            try:
                db.rollback()
            except Exception:
                pass
            return "failed", None, "insert_failed"

        result = {
            "inserted": inserted,
            "generated": len(scenarios_in),
            "skipped": skipped,
            "generated_titles": generated_titles,
        }
        ref = json.dumps(result, separators=(",", ":"))
        return "succeeded", ref, None
    except Exception:
        _log.exception("handle_scenarios_failed")
        try:
            db.rollback()
        except Exception:
            pass
        return "failed", None, "scenarios_handler_error"
    finally:
        db.close()
