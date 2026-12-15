"""Persist main headless run + reference expected updates (10c / K1–K4).

Parity with ScenarioDetail persistManualHeadlessRun ~L3318–3417 and
persistReferenceHeadlessRun ~L3520–3596.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.artifacts.store import artifact_key, get_artifact_store
from rtb_backend.browserless.kpis import extract_kpis_from_run, flatten_stored_side
from rtb_backend.jobs.combo_match import match_combination
from rtb_backend.json_codec import json_dumps
from rtb_backend.runs.sanitize import SUMMARY_ALLOWLIST

_log = logging.getLogger("rtb.jobs.persist")

SCREENSHOT_MAX_BYTES = 5 * 1024 * 1024

# Test hook: raise during insert to prove no stuck running run (K4)
_FORCE_INSERT_FAIL = False


def set_force_insert_fail(on: bool) -> None:
    global _FORCE_INSERT_FAIL
    _FORCE_INSERT_FAIL = on


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def top_level_error_message(payload: dict[str, Any] | None) -> str | None:
    """FE ~L683: data.message || (data.ok === false ? data.error : null).

    Does **not** treat nested extracted.ok=false as top-level (that is scrapeFailed → still persist).
    """
    if not payload or not isinstance(payload, dict):
        return "Run failed"
    if payload.get("message"):
        return str(payload["message"])
    if payload.get("ok") is False:
        err = payload.get("error")
        return str(err) if err else "Run failed"
    return None


def looks_like_login_failure(payload: dict[str, Any] | None) -> bool:
    if not payload:
        return False
    blob = json.dumps(payload, default=str).lower()
    return bool(
        re.search(
            r"login|sign[- ]?in|auth(entication)? failed|invalid credentials|mstr.*password",
            blob,
        )
    )


def should_persist_results(payload: dict[str, Any] | None) -> bool:
    """K2: FE gate — no login failure, no top-level errorMessage."""
    if looks_like_login_failure(payload):
        return False
    if top_level_error_message(payload):
        return False
    return True


def _scrape_failed(payload: dict[str, Any]) -> bool:
    """FE ~L3320–3323: extracted.ok===false / extracted.error / payload.error → fail status, still persist."""
    extracted = payload.get("extracted")
    if isinstance(extracted, dict):
        if extracted.get("ok") is False or extracted.get("error"):
            return True
    if payload.get("error"):
        return True
    data = payload.get("data") if isinstance(payload.get("data"), dict) else None
    if isinstance(data, dict):
        ex = data.get("extracted") if isinstance(data.get("extracted"), dict) else data
        if isinstance(ex, dict) and (ex.get("ok") is False or ex.get("error")):
            return True
    return False


def _strip_screenshot_fields(obj: Any) -> Any:
    """Never persist base64 screenshots in JSON columns."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in {"screenshot", "screenshot_b64", "screenshotb64", "image_b64"}:
                continue
            if isinstance(v, str) and v.startswith("data:image") and len(v) > 200:
                continue
            out[k] = _strip_screenshot_fields(v)
        return out
    if isinstance(obj, list):
        return [_strip_screenshot_fields(x) for x in obj]
    return obj


def _status_from_kpis(
    actual: dict[str, Any],
    expected: dict[str, Any],
    *,
    scrape_failed: bool,
) -> str:
    if scrape_failed:
        return "fail"
    if not actual and not expected:
        return "pending"
    # Actual without expected (main script only) — incomplete, not a pass.
    if not expected:
        return "pending"
    if not actual:
        return "pending"
    keys = set(actual) | set(expected)
    if not keys:
        return "pending"
    for k in keys:
        if str(k).startswith("__"):
            continue
        a, e = actual.get(k), expected.get(k)
        if e is None:
            continue
        if a is None:
            return "fail"
        if str(a).strip() != str(e).strip():
            try:
                if float(str(a).replace(",", "")) != float(str(e).replace(",", "")):
                    return "fail"
            except ValueError:
                return "fail"
    return "pass"


def _summarize(rows: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    pass_n = sum(1 for r in rows if str(r.get("status") or "").lower() == "pass")
    fail_n = sum(1 for r in rows if str(r.get("status") or "").lower() == "fail")
    pending_n = sum(1 for r in rows if str(r.get("status") or "").lower() == "pending")
    summary = {
        "source": "headless",
        "pass": pass_n,
        "fail": fail_n,
        "pending": pending_n,
        "total": len(rows),
    }
    # FE summarizeResultRows: pending → running else completed
    status = "running" if pending_n else "completed"
    return status, summary


def extract_screenshot_png(payload: dict[str, Any]) -> bytes | None:
    candidates: list[str] = []
    for path in (
        payload.get("screenshot_b64"),
        payload.get("screenshot"),
        (payload.get("extracted") or {}).get("screenshot")
        if isinstance(payload.get("extracted"), dict)
        else None,
        (payload.get("data") or {}).get("screenshot")
        if isinstance(payload.get("data"), dict)
        else None,
        ((payload.get("data") or {}).get("extracted") or {}).get("screenshot")
        if isinstance(payload.get("data"), dict)
        and isinstance((payload.get("data") or {}).get("extracted"), dict)
        else None,
    ):
        if isinstance(path, str) and len(path) > 32:
            candidates.append(path)
    for raw in candidates:
        b64 = raw
        if b64.startswith("data:") and "," in b64:
            b64 = b64.split(",", 1)[1]
        try:
            data = base64.b64decode(b64, validate=False)
        except Exception:
            continue
        if data[:8] == b"\x89PNG\r\n\x1a\n" or len(data) > 100:
            return data
    return None


def _normalize_runtime_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Wrap Browserless body so extract_kpis_from_run + FE shapes work."""
    if "extracted" in raw:
        return raw
    data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    return {"extracted": data, **{k: v for k, v in raw.items() if k != "data"}}


def persist_main_manual_run(
    db: Session,
    *,
    scenario_id: str,
    created_by: str | None,
    payload: dict[str, Any],
    filter_combinations: list[Any] | None = None,
    criticality: str = "medium",
    screenshot_png: bytes | None = None,
) -> tuple[str, str | None, list[str]]:
    """Insert runs + test_results + finalize in one tx (K4).

    Returns (run_id, screenshot_key|None, test_result_ids) — one id per combo/row (RD4).
    """
    normalized = _normalize_runtime_payload(payload)
    scrape_failed = _scrape_failed(normalized) or _scrape_failed(payload)
    combos = filter_combinations if isinstance(filter_combinations, list) else []
    crit = criticality or "medium"

    # Upload screenshot before tx (K4)
    screenshot_key: str | None = None
    shot_rejected = False
    run_id = str(uuid4())
    artifact_id = str(uuid4())
    if screenshot_png is not None:
        if len(screenshot_png) > SCREENSHOT_MAX_BYTES:
            shot_rejected = True
            _log.info("screenshot_rejected oversize bytes=%s", len(screenshot_png))
        else:
            key = artifact_key(
                run_id=run_id, scenario_id=scenario_id, artifact_id=artifact_id, ext="png"
            )
            get_artifact_store().put_bytes(key, screenshot_png, content_type="image/png")
            screenshot_key = key

    kpis = extract_kpis_from_run(normalized) or {}
    started = _now_iso()

    # Build rows first
    rows: list[dict[str, Any]] = []
    if combos:
        for i, c in enumerate(combos):
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or f"combo_{i+1}")
            label = str(c.get("label") or f"combo_{i+1}")
            values = dict(kpis) if kpis else {}
            status = _status_from_kpis(values, {}, scrape_failed=scrape_failed)
            rows.append(
                {
                    "scenario_id": scenario_id,
                    "status": status,
                    "expected": {
                        "source": "manual_headless",
                        "combo_id": cid,
                        "filter": label,
                        "values": {},
                    },
                    "actual": _strip_screenshot_fields(
                        {
                            "combo_id": cid,
                            "requested_filters": c.get("filters") or {},
                            "filter": label,
                            "values": values,
                            "source": "manual_headless",
                        }
                    ),
                    "diff": None,
                    "criticality": crit,
                    "severity": crit,
                    "screenshot_url": screenshot_key,
                }
            )
    else:
        status = _status_from_kpis(kpis, {}, scrape_failed=scrape_failed)
        rows.append(
            {
                "scenario_id": scenario_id,
                "status": status,
                "expected": {"source": "manual_headless", "values": {}},
                "actual": _strip_screenshot_fields(
                    {
                        "values": kpis,
                        "source": "manual_headless",
                        "extracted": normalized.get("extracted"),
                    }
                ),
                "diff": None,
                "criticality": crit,
                "severity": crit,
                "screenshot_url": screenshot_key,
            }
        )

    if not rows:
        return "", None, []

    run_status, summary = _summarize(rows)
    # K3: no owner column on runs — audit via summary.created_by (+ job.created_by)
    if created_by:
        summary["created_by"] = str(created_by)
    # Ensure allowlist keys used
    summary = {k: v for k, v in summary.items() if k in SUMMARY_ALLOWLIST or k in ("source", "created_by")}

    # Single transaction (caller should use begin nested or we use savepoint)
    if _FORCE_INSERT_FAIL:
        raise RuntimeError("forced_insert_fail")

    db.execute(
        text(
            """
            INSERT INTO public.runs
              (id, scope_type, scope_id, trigger_source, status, started_at, finished_at, summary)
            VALUES
              (CAST(:id AS uuid), 'scenario', CAST(:sid AS uuid), 'manual', :st,
               CAST(:started AS timestamptz),
               CASE WHEN :st = 'running' THEN NULL ELSE now() END,
               CAST(:sum AS jsonb))
            """
        ),
        {
            "id": run_id,
            "sid": scenario_id,
            "st": run_status,
            "started": started,
            "sum": json_dumps(summary),
        },
    )

    test_result_ids: list[str] = []
    for row in rows:
        tid = str(uuid4())
        db.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, diff,
                   screenshot_url, criticality, severity)
                VALUES
                  (CAST(:id AS uuid), CAST(:rid AS uuid), CAST(:sid AS uuid), :st,
                   CAST(:exp AS jsonb), CAST(:act AS jsonb), NULL,
                   :shot, :crit, :sev)
                """
            ),
            {
                "id": tid,
                "rid": run_id,
                "sid": row["scenario_id"],
                "st": row["status"],
                "exp": json_dumps(row["expected"]),
                "act": json_dumps(row["actual"]),
                "shot": row.get("screenshot_url"),
                "crit": row["criticality"],
                "sev": row["severity"],
            },
        )
        test_result_ids.append(tid)

    # Finalize already applied in INSERT when not pending; if running with pending, leave finished_at null
    if run_status != "running":
        db.execute(
            text(
                """
                UPDATE public.runs
                SET status = :st, summary = CAST(:sum AS jsonb), finished_at = now()
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": run_id, "st": run_status, "sum": json_dumps(summary)},
        )

    _ = shot_rejected
    return run_id, screenshot_key, test_result_ids


def persist_reference_expected(
    db: Session,
    *,
    scenario_id: str,
    target_run_id: str,
    payload: dict[str, Any],
    filter_combinations: list[Any] | None = None,
) -> int:
    """K1: update existing test_results.expected on target_run_id; 0 if no rows."""
    rows = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, run_id, scenario_id, expected, actual, status, created_at
                FROM public.test_results
                WHERE scenario_id = CAST(:sid AS uuid)
                  AND run_id = CAST(:rid AS uuid)
                ORDER BY id
                """
            ),
            {"sid": scenario_id, "rid": target_run_id},
        ).mappings().all()
    ]
    if not rows:
        return 0

    normalized = _normalize_runtime_payload(payload)
    kpis = extract_kpis_from_run(normalized) or {}
    combos = [c for c in (filter_combinations or []) if isinstance(c, dict)]
    updated = 0

    for row in rows:
        # Parse jsonb
        for field in ("expected", "actual"):
            val = row.get(field)
            if isinstance(val, str):
                try:
                    row[field] = json.loads(val)
                except json.JSONDecodeError:
                    row[field] = {}

        # FE ~L3555: matchingCombo = combos.find(c => matchCombination(combos, c, [row]))
        matching = None
        if combos:
            for c in combos:
                if match_combination(combos, c, [row]) is not None:
                    matching = c
                    break
            if not matching:
                continue
            values = dict(kpis)
            if not values:
                continue
            expected = {
                "combo_id": matching.get("id"),
                "requested_filters": matching.get("filters") or {},
                "source": "reference_script",
                "filter": matching.get("label"),
                "values": values,
            }
        else:
            if not kpis:
                continue
            prev = row.get("expected") if isinstance(row.get("expected"), dict) else {}
            expected = {
                "combo_id": prev.get("combo_id"),
                "requested_filters": prev.get("requested_filters") or {},
                "source": "reference_script",
                "filter": prev.get("filter"),
                "values": dict(kpis),
            }
        expected = _strip_screenshot_fields(expected)
        # Flatten nested playwright maps before compare — raw actual.values often
        # still has results_by_id / "Area: …" nests; comparing those to flat KPI
        # leaves falsely marks the row fail while Latest/Runs derive pass.
        actual_vals = flatten_stored_side(row.get("actual") if isinstance(row.get("actual"), dict) else {})
        expected_vals = flatten_stored_side(expected)
        status = _status_from_kpis(actual_vals, expected_vals, scrape_failed=False)
        # Persist flat leaves so Runs/history agree without re-deriving.
        expected["values"] = expected_vals

        db.execute(
            text(
                """
                UPDATE public.test_results
                SET expected = CAST(:exp AS jsonb),
                    status = :st,
                    diff = NULL,
                    analysis = 'Updated from Reference script'
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": str(row["id"]), "exp": json_dumps(expected), "st": status},
        )
        updated += 1

    if updated:
        all_rows = [
            dict(r)
            for r in db.execute(
                text(
                    """
                    SELECT id, status, actual, expected, diff
                    FROM public.test_results
                    WHERE run_id = CAST(:rid AS uuid)
                    """
                ),
                {"rid": target_run_id},
            ).mappings().all()
        ]
        run_status, summary = _summarize(
            [{"status": r.get("status")} for r in all_rows]
        )
        prev = db.execute(
            text("SELECT summary FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": target_run_id},
        ).scalar()
        if isinstance(prev, str):
            try:
                prev = json.loads(prev)
            except json.JSONDecodeError:
                prev = {}
        if not isinstance(prev, dict):
            prev = {}
        merged = {**prev, **summary}
        db.execute(
            text(
                """
                UPDATE public.runs
                SET status = :st,
                    summary = CAST(:sum AS jsonb),
                    finished_at = CASE WHEN :st = 'running' THEN NULL ELSE now() END
                WHERE id = CAST(:id AS uuid)
                """
            ),
            {"id": target_run_id, "st": run_status, "sum": json_dumps(merged)},
        )
    return updated
