"""#11b real orchestrate child execution (Browserless + warehouse + compare + persist).

No analyze/heal. #9c: inline auto-gen when canonical script missing (Deno L1464/L1574).

expected.sql stores warehouse meta (ok/error/where_clause/…) — not resolved SQL text
(Deno agent-orchestrate L2322–2331 / L2820–2855).
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text

from rtb_backend.artifacts.store import artifact_key, get_artifact_store
from rtb_backend.browserless.kpis import (
    extract_kpis_from_run,
    is_kpi_noise_key,
    looks_like_combo_label,
    status_from_kpi_maps,
)
from rtb_backend.browserless.runner import FunctionRunner, ScriptRunner
from rtb_backend.browserless.timeouts import playwright_job_hard_cap_s
from rtb_backend.browserless.wrap import prepare_wrapped_script
from rtb_backend.db import session_scope
from rtb_backend.errors import ApiError
from rtb_backend.json_codec import json_dumps
from rtb_backend.jobs.combo_match import normal_combo_label
from rtb_backend.jobs.orchestrate import (
    _enqueue_scenario_children,
    _list_scenario_ids_for_report,
    browserless_slots_for_suite_child,
    finalize_run,
    find_active_run_conflict,
    suite_main_ref_parallel,
)
from rtb_backend.jobs.persist_manual_run import (
    SCREENSHOT_MAX_BYTES,
    extract_screenshot_png,
    looks_like_login_failure,
)
from rtb_backend.jobs.playwright_runtime import (
    _load_script_body,
    _resolve_creds_and_url,
)
from rtb_backend.jobs import playwright_runtime as pw
from rtb_backend.jobs.service import (
    heartbeat_job_detached,
    run_gate_for_job,
    update_job_progress_detached,
)
from rtb_backend.script_gen.extraction_outcome import classify_runtime_payload
from rtb_backend.jobs.warehouse_sql import run_warehouse_sql
from rtb_backend.scenarios.filters_service import list_filter_matrix
from rtb_backend.scenarios.script_service import REF_CODE_KEY, pick_canonical_script
from rtb_backend.orchestrate.warehouse_parity import (
    build_where,
    MISSING,
    comparison_kpi_selection,
    kpi_aliases,
    resolve_configured_kpi,
    kpi_empty_error,
    kpi_not_found_error,
    kpi_returned_keys,
    map_sql_to_expected,
    project_actual_for_comparison,
    project_expected_for_comparison,
    report_kpi_labels,
)

_log = logging.getLogger("rtb.jobs.orchestrate_exec")

CRIT_ORDER = ["low", "medium", "high", "critical"]

# Deno agent-orchestrate L1476: actual.error = gen?.message || gen?.error || this literal.
AUTOGEN_NO_CODE_MESSAGE = "agent-scripts returned no code"
# Deno agent-scripts LLM_NO_CODE `message` (static text; raw_preview never stored).
AUTOGEN_LLM_NO_CODE_MESSAGE = (
    "Agent did not return playwright_code. The response was likely truncated or not "
    "valid JSON. Check edge function logs for the raw response."
)


def _summary_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            return dict(json.loads(raw))
        except json.JSONDecodeError:
            return {}
    return {}


def is_login_blocked(db, run_id: str, cred_profile_id: str | None) -> bool:
    if not run_id or not cred_profile_id:
        return False
    row = db.execute(
        text("SELECT summary FROM public.runs WHERE id = CAST(:id AS uuid)"),
        {"id": run_id},
    ).mappings().first()
    summary = _summary_dict(row["summary"] if row else None)
    blocked = summary.get("login_blocked_profiles") or []
    return str(cred_profile_id) in {str(x) for x in blocked}


def mark_login_blocked(db, run_id: str, cred_profile_id: str | None) -> None:
    """Decision 3: run-scoped breaker visible to all workers via runs.summary."""
    if not run_id or not cred_profile_id:
        return
    row = db.execute(
        text(
            """
            SELECT summary FROM public.runs
            WHERE id = CAST(:id AS uuid) FOR UPDATE
            """
        ),
        {"id": run_id},
    ).mappings().first()
    if not row:
        return
    summary = _summary_dict(row["summary"])
    blocked = list(summary.get("login_blocked_profiles") or [])
    cid = str(cred_profile_id)
    if cid not in blocked:
        blocked.append(cid)
    summary["login_blocked_profiles"] = blocked
    db.execute(
        text(
            """
            UPDATE public.runs
            SET summary = CAST(:sum AS jsonb)
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": run_id, "sum": json_dumps(summary)},
    )


def _cred_profile_id(db, scenario_id: str, target: str = "main") -> str | None:
    row = db.execute(
        text(
            """
            SELECT sc.credential_profile_id::text AS script_cred,
                   sc.reference_credential_profile_id::text AS script_ref,
                   r.credential_profile_id::text AS report_cred,
                   r.reference_credential_profile_id::text AS report_ref
            FROM public.scenarios s
            LEFT JOIN public.reports r ON r.id = s.report_id
            LEFT JOIN LATERAL (
              SELECT credential_profile_id, reference_credential_profile_id
              FROM public.scripts
              WHERE scenario_id = s.id
              ORDER BY created_at DESC NULLS LAST
              LIMIT 1
            ) sc ON true
            WHERE s.id = CAST(:sid AS uuid)
            """
        ),
        {"sid": scenario_id},
    ).mappings().first()
    if not row:
        return None
    if target == "reference":
        return row["script_ref"] or row["report_ref"] or row["script_cred"] or row["report_cred"]
    return row["script_cred"] or row["report_cred"]


def _load_canonical(db, scenario_id: str) -> dict[str, Any] | None:
    rows = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, scenario_id, playwright_code, assertion_spec, sql_template_id,
                       credential_profile_id, reference_credential_profile_id, created_at
                FROM public.scripts
                WHERE scenario_id = CAST(:sid AS uuid)
                ORDER BY created_at DESC NULLS LAST
                LIMIT 25
                """
            ),
            {"sid": scenario_id},
        ).mappings().all()
    ]
    return pick_canonical_script(rows)


def _scenario_meta(db, scenario_id: str) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT s.id::text AS id, s.title, s.type, s.criticality, s.report_id::text AS report_id,
                   r.default_sql_template_id::text AS default_sql_template_id
            FROM public.scenarios s
            LEFT JOIN public.reports r ON r.id = s.report_id
            WHERE s.id = CAST(:sid AS uuid)
            """
        ),
        {"sid": scenario_id},
    ).mappings().first()
    return dict(row) if row else {}


def _key_map_for_report(db, report_id: str | None) -> list[dict[str, Any]]:
    """Deno index.ts:1395-1396 — scenario_filter_key_map by report_id."""
    if not report_id:
        return []
    return [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT fe_label, be_column
                FROM public.scenario_filter_key_map
                WHERE report_id = CAST(:rid AS uuid)
                """
            ),
            {"rid": report_id},
        ).mappings().all()
    ]


def _report_kpi_config(db, report_id: str | None) -> Any:
    if not report_id:
        return None
    return db.execute(
        text("SELECT kpi_config FROM public.reports WHERE id = CAST(:rid AS uuid)"),
        {"rid": report_id},
    ).scalar()


def _assertion_spec(script: dict[str, Any] | None) -> dict[str, Any]:
    spec = (script or {}).get("assertion_spec") or {}
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError:
            spec = {}
    return spec if isinstance(spec, dict) else {}


def _combos_for_scenario(
    db, scenario_id: str, single_combo_id: str | None
) -> list[dict[str, Any]]:
    items = list_filter_matrix(db, UUID(scenario_id)).get("items") or []
    combos = [
        {
            "id": it["id"],
            "label": it.get("label") or it["id"],
            "filters": it.get("filters") or {},
        }
        for it in items
    ]
    if single_combo_id:
        combos = [c for c in combos if str(c["id"]) == str(single_combo_id)]
        if not combos:
            combos = [{"id": single_combo_id, "label": single_combo_id, "filters": {}}]
    if not combos:
        combos = [{"id": None, "label": None, "filters": {}}]
    return combos


def _rank_for(crit: str | None, *, passed: bool) -> int:
    if passed:
        return 0
    c = (crit or "medium").lower()
    return CRIT_ORDER.index(c) + 1 if c in CRIT_ORDER else 2


def _insert_test_result(
    db,
    *,
    run_id: str,
    scenario_id: str,
    status: str,
    expected: dict[str, Any],
    actual: dict[str, Any],
    diff: dict[str, Any] | None,
    criticality: str | None,
    severity: str | None,
    rank_score: int | None,
    screenshot_url: str | None,
) -> str:
    tid = str(uuid4())
    db.execute(
        text(
            """
            INSERT INTO public.test_results
              (id, run_id, scenario_id, status, expected, actual, diff,
               criticality, severity, rank_score, screenshot_url)
            VALUES
              (CAST(:id AS uuid), CAST(:rid AS uuid), CAST(:sid AS uuid), :st,
               CAST(:exp AS jsonb), CAST(:act AS jsonb), CAST(:diff AS jsonb),
               :crit, :sev, :rank, :shot)
            """
        ),
        {
            "id": tid,
            "rid": run_id,
            "sid": scenario_id,
            "st": status,
            "exp": json_dumps(expected),
            "act": json_dumps(actual),
            "diff": json_dumps(diff) if diff is not None else None,
            "crit": criticality,
            "sev": severity,
            "rank": rank_score,
            "shot": screenshot_url,
        },
    )
    return tid


def _strip_noise(vals: dict[str, Any] | None) -> dict[str, Any]:
    if not vals:
        return {}
    from rtb_backend.browserless.kpis import TREND_KEEP_KEYS

    keep_trend = frozenset(TREND_KEEP_KEYS)
    return {
        k: v
        for k, v in vals.items()
        if not str(k).startswith("__")
        and k not in ("results_by_id", "next_combo_start", "error", "ok")
        and (
            k in keep_trend
            or str(k).startswith("Trend check")
            or (
                not is_kpi_noise_key(str(k))
                and not looks_like_combo_label(str(k))
            )
        )
    }


def _merge_trend_siblings(vals: dict[str, Any], block: dict[str, Any]) -> dict[str, Any]:
    """Trend scripts put grains/periods on the combo row, not always under values."""
    from rtb_backend.browserless.kpis import TREND_KEEP_KEYS

    out = dict(vals)
    for key in TREND_KEEP_KEYS:
        if out.get(key) is None and block.get(key) is not None:
            out[key] = block[key]
    for key, val in block.items():
        if str(key).startswith("Trend check") and out.get(key) is None and val is not None:
            out[key] = val
    return out


COMBO_NOT_FOUND = "combo_not_found_in_payload"
_PAYLOAD_SHAPE_DEPTH = 4
_PAYLOAD_SHAPE_KEY_MAX = 80
_PAYLOAD_SHAPE_SKIP_RE = re.compile(r"(?:screenshot|base64|\bb64\b|image|wrapped|code|password|token)", re.I)
_PAYLOAD_SHAPE_KEYS = frozenset(
    {
        "extracted", "result", "results", "results_by_id", "data", "kpis", "values",
        "ok", "error", "filter_verification", "requested_filters", "filters_applied",
        "filters_confirmed", "next_combo_start", "timings", "navigation", "diagnostics",
        "tableData", "tabledata", "execution", "status", "message",
    }
)
_PAYLOAD_SHAPE_MAPS = frozenset({"results", "results_by_id"})

# Per-row bookkeeping the templates (mstr-*-template.ts) and generated scripts put
# next to the KPIs on a combo row. Never KPI values.
_ROW_BOOKKEEPING = frozenset(
    {
        "combo_id",
        "combination_id",
        "requested_filters",
        "filters_applied",
        "filters_confirmed",
        "filter_verification",
        "ok",
        "error",
        "message",
        "navigation",
        "timings",
        "label",
        "filter",
        "filters",
        "combo",
        "debug",
        "evidence",
        "final_state",
        "failed_on",
        "detail",
        "screenshot",
        "url",
    }
)


@dataclass(frozen=True)
class ComboPick:
    """Result of mapping one combo back to the script output.

    ``values``: KPI map for this combo only. ``error``: the combo could not be
    located (``combo_not_found_in_payload``). ``row_error``: the script reported
    ``ok:false`` / ``error`` on this combo's own row (e.g. ``FILTER_DRIFT``).
    ``candidates`` holds row labels/IDs only, never returned values.
    """

    values: dict[str, Any]
    error: str | None = None
    row_error: str | None = None
    candidates: list[str] | None = None


def payload_shape(value: Any, *, depth: int = 0, structural_key: str | None = None) -> Any:
    """Privacy-safe Browserless structure: allowlisted paths, positions, and types only."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "num"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return f"list[{len(value)}]"
    if not isinstance(value, dict):
        return type(value).__name__
    if depth >= _PAYLOAD_SHAPE_DEPTH:
        return "dict"
    out: dict[str, Any] = {}
    for key, item in value.items():
        raw = str(key)
        if _PAYLOAD_SHAPE_SKIP_RE.search(raw):
            continue
        if raw in _PAYLOAD_SHAPE_KEYS:
            safe_key = raw
        elif structural_key in _PAYLOAD_SHAPE_MAPS:
            # Result-map keys can be physician names, emails, labels, or IDs.
            safe_key = f"row[{len([k for k in out if k.startswith('row[')])}]"
        else:
            # Dynamic payload keys are never diagnostic-safe, even if their values are not shown.
            continue
        out[safe_key] = payload_shape(item, depth=depth + 1, structural_key=raw)
    return out


def _payload_row_positions(by_id: dict[str, Any], results: dict[str, Any]) -> list[str]:
    rows = _distinct_rows(by_id, results)
    return [f"row[{index}]" for index, _ in enumerate(rows[:20])]


def _combo_not_found_message(pick: ComboPick) -> str:
    rows = list(pick.candidates or [])
    suffix = f"; payload rows [{', '.join(rows)}]" if rows else ""
    return f"{COMBO_NOT_FOUND}{suffix}"


def _result_maps(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(results_by_id, results) from the wrapped payload, wherever the script put them."""
    roots: list[dict[str, Any]] = []
    for r in (payload.get("extracted"), payload):
        if isinstance(r, dict):
            roots.append(r)
            if isinstance(r.get("result"), dict):
                roots.append(r["result"])
    by_id: dict[str, Any] = {}
    results: dict[str, Any] = {}
    for r in roots:
        if not by_id and isinstance(r.get("results_by_id"), dict):
            by_id = r["results_by_id"]
        if not results and isinstance(r.get("results"), dict):
            results = r["results"]
    return by_id, results


def _filter_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        for key in ("observed", "verified", "actual", "selected", "value", "option"):
            if value.get(key) is not None:
                return _filter_value(value[key])
        return None
    return " ".join(str(value).strip().split()).lower() or None


def _filter_map(filters: Any) -> dict[str, str] | None:
    if not isinstance(filters, dict) or not filters:
        return None
    out: dict[str, str] = {}
    for key, value in filters.items():
        normalized = _filter_value(value)
        if normalized is None:
            return None
        out[" ".join(str(key).strip().split()).lower()] = normalized
    return out


def _label_tokens(value: Any) -> Counter[str] | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    tokens = [" ".join(part.strip().split()).lower() for part in re.split(r"\s*[/|]\s*", raw)]
    return Counter(token for token in tokens if token) or None


def _distinct_rows(by_id: dict[str, Any], results: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    seen: set[int] = set()
    rows: list[tuple[str, dict[str, Any]]] = []
    for mapping in (by_id, results):
        for key, row in mapping.items():
            if isinstance(row, dict) and id(row) not in seen:
                seen.add(id(row))
                rows.append((str(key), row))
    return rows


def _one_row(matches: list[dict[str, Any]]) -> dict[str, Any] | None:
    distinct = {id(row): row for row in matches}
    return next(iter(distinct.values())) if len(distinct) == 1 else None


def _find_combo_row(
    by_id: dict[str, Any], results: dict[str, Any], combo: dict[str, Any]
) -> dict[str, Any] | None:
    """Find one row by id, named filter map, or unique order-free label tokens."""
    cid = combo.get("id")
    rows = _distinct_rows(by_id, results)
    wanted_filters = _filter_map(combo.get("filters"))
    if cid is not None:
        hit = by_id.get(str(cid))
        if isinstance(hit, dict):
            hit_filters = _filter_map(hit.get("requested_filters") or hit.get("filters_applied"))
            if wanted_filters is None or hit_filters is None or hit_filters == wanted_filters:
                return hit
            return None
        match = _one_row(
            [row for _, row in rows if str(row.get("combo_id") or "") == str(cid)]
        )
        if match is not None:
            match_filters = _filter_map(match.get("requested_filters") or match.get("filters_applied"))
            if wanted_filters is None or match_filters is None or match_filters == wanted_filters:
                return match
            return None

    if wanted_filters is not None:
        row_filter_maps = [
            _filter_map(row.get("requested_filters") or row.get("filters_applied"))
            for _, row in rows
        ]
        filter_matches = [
            row
            for (_, row), row_filters in zip(rows, row_filter_maps)
            if row_filters == wanted_filters
        ]
        match = _one_row(filter_matches)
        if match is not None:
            return match
        # Named filters are authoritative. If any script row provides them but none
        # match, token order/multiset similarity must not override the contradiction.
        if any(row_filters is not None for row_filters in row_filter_maps):
            return None

    label = combo.get("label")
    want = normal_combo_label(label) if label is not None else ""
    if want:
        direct = _one_row([row for key, row in rows if normal_combo_label(key) == want])
        if direct is not None:
            return direct
        tokens = _label_tokens(label)
        if tokens is not None:
            multiset = _one_row([row for key, row in rows if _label_tokens(key) == tokens])
            if multiset is not None:
                return multiset
    return None


def _row_values(block: dict[str, Any]) -> dict[str, Any]:
    vals = block.get("values") if isinstance(block.get("values"), dict) else None
    if vals is None and isinstance(block.get("kpis"), dict):
        vals = block["kpis"]
    if vals is None and isinstance(block.get("result"), dict):
        inner = block["result"]
        vals = inner.get("kpis") if isinstance(inner.get("kpis"), dict) else inner
    if isinstance(vals, dict):
        return _strip_noise(_merge_trend_siblings(vals, block))
    # Template rows: KPIs sit directly on the row next to bookkeeping keys.
    return _strip_noise({k: v for k, v in block.items() if k not in _ROW_BOOKKEEPING})


def _row_error(block: dict[str, Any]) -> str | None:
    err = block.get("error")
    if err:
        return str(err)[:300]
    if block.get("ok") is False:
        return "combo_row_failed"
    verification = block.get("filter_verification")
    if isinstance(verification, dict):
        if verification.get("ok") is False:
            return str(verification.get("error") or "FILTER_DRIFT")[:300]
        if verification.get("error"):
            return str(verification["error"])[:300]
    return None


def _singleton_nested_blocks(value: Any, labels: list[str], *, depth: int = 0) -> list[dict[str, Any]]:
    if depth >= _PAYLOAD_SHAPE_DEPTH or not isinstance(value, dict):
        return []
    out: list[dict[str, Any]] = []
    values = _row_values(value)
    if labels and any(resolve_configured_kpi(values, label, {})[0] is not MISSING for label in labels):
        out.append(value)
    for key, child in value.items():
        if _PAYLOAD_SHAPE_SKIP_RE.search(str(key)):
            continue
        if isinstance(child, dict):
            out.extend(_singleton_nested_blocks(child, labels, depth=depth + 1))
    return out


def pick_combo_result(
    payload: dict[str, Any] | None,
    combo: dict[str, Any],
    *,
    n_combos: int,
    configured_labels: list[str] | None = None,
) -> ComboPick:
    """Map one combo back to one script row; never merge multiple combo rows."""
    if not payload:
        return ComboPick({}, COMBO_NOT_FOUND, None, [])
    by_id, results = _result_maps(payload)
    candidates = _payload_row_positions(by_id, results)
    row = _find_combo_row(by_id, results, combo)
    if row is not None:
        return ComboPick(_row_values(row), None, _row_error(row), candidates)
    if n_combos == 1:
        singleton = _one_row([row for _, row in _distinct_rows(by_id, results)])
        if singleton is not None:
            wanted_filters = _filter_map(combo.get("filters"))
            row_filters = _filter_map(singleton.get("requested_filters") or singleton.get("filters_applied"))
            # A configured filter combination needs matching row-level evidence.
            if wanted_filters is None or row_filters == wanted_filters:
                return ComboPick(_row_values(singleton), None, _row_error(singleton), candidates)
        nested = _one_row(_singleton_nested_blocks(payload, configured_labels or []))
        if nested is not None:
            wanted_filters = _filter_map(combo.get("filters"))
            nested_filters = _filter_map(nested.get("requested_filters") or nested.get("filters_applied"))
            if wanted_filters is None or nested_filters == wanted_filters:
                return ComboPick(_row_values(nested), None, _row_error(nested), candidates)
        # A genuinely flat one-combo payload is safe: there are no candidate rows
        # to merge. Never use this fallback when results/results_by_id exists.
        if not by_id and not results:
            flat = _strip_noise(extract_kpis_from_run(payload) or {})
            if flat:
                return ComboPick(flat, None, None, candidates)
    return ComboPick({}, COMBO_NOT_FOUND, None, candidates)


def _pick_combo_kpis(
    payload: dict[str, Any] | None, combo: dict[str, Any], *, n_combos: int = 1
) -> dict[str, Any]:
    """Values-only view of ``pick_combo_result`` (display rows on scrape failure)."""
    return pick_combo_result(payload, combo, n_combos=n_combos).values


def report_fallback_kpi_scope(
    labels: list[str],
    picks: list[ComboPick],
    *,
    aliases: dict[str, str],
) -> tuple[list[str], list[str], bool]:
    """Return (in_scope, out_of_scope, has_successful_row) for report fallback.

    A row reporting any row-level execution/filter error supplies no scope evidence.
    A resolved null still proves the metric belongs to this scenario and must later be
    evaluated as ``kpi_empty_or_not_found`` rather than silently excluded.
    """
    successful = [p.values for p in picks if not p.error and not p.row_error]
    if not successful:
        return [], [], False
    in_scope = [
        label
        for label in labels
        if any(resolve_configured_kpi(values, label, aliases)[0] is not MISSING for values in successful)
    ]
    out_of_scope = [label for label in labels if label not in in_scope]
    return in_scope, out_of_scope, True


def configured_kpi_states(
    labels: list[str],
    values: dict[str, Any],
    *,
    aliases: dict[str, str],
) -> list[dict[str, Any]]:
    """Projection provenance indexed by configured-KPI position, never label/value text."""
    states: list[dict[str, Any]] = []
    for index, label in enumerate(labels):
        raw, _ = resolve_configured_kpi(values, label, aliases)
        if raw is MISSING:
            state = "missing"
        elif raw is None:
            state = "explicit_null"
        elif isinstance(raw, str) and not raw.strip():
            state = "blank"
        else:
            state = "populated"
        states.append({"index": index, "state": state})
    return states


def attach_payload_shape_diagnostic(
    diff: dict[str, Any] | None,
    *,
    main_payload: dict[str, Any] | None,
    reference_payload: dict[str, Any] | None,
    main_kpi_states: list[dict[str, Any]],
    reference_kpi_states: list[dict[str, Any]] | None,
    run_id: str,
    scenario_id: str,
) -> dict[str, Any]:
    """Attach safe structural/projection evidence without payload values or dynamic labels."""
    out = dict(diff or {})
    out["payload_shape"] = {
        "main": payload_shape(main_payload or {}),
        "reference": payload_shape(reference_payload or {}) if reference_payload is not None else None,
    }
    out["configured_kpi_states"] = {
        "main": main_kpi_states,
        "reference": reference_kpi_states,
    }
    _log.info("payload_shape run_id=%s scenario_id=%s", run_id, scenario_id)
    return out


def _scrape_failed(payload: dict[str, Any] | None) -> bool:
    if not payload:
        return True
    if payload.get("ok") is False:
        return True
    if payload.get("__rtb_login_blocked"):
        return True
    extracted = payload.get("extracted")
    if isinstance(extracted, dict) and (
        extracted.get("ok") is False or extracted.get("error")
    ):
        return True
    return looks_like_login_failure(payload)


def _compare_with_op(
    actual: dict[str, Any],
    expected: dict[str, Any],
    *,
    comparator: str | None,
) -> tuple[str, dict[str, Any]]:
    """Return (status, diff). comparator used for numeric ops (ref path)."""
    op = comparator or "eq"
    if op == "eq" or op not in ("gte", "lte", "gt", "lt", "eq"):
        status = status_from_kpi_maps(actual, expected, scrape_failed=False)
        diff: dict[str, Any] = {}
        if status == "fail":
            for k in set(actual) | set(expected):
                if (
                    str(k).startswith("__")
                    or is_kpi_noise_key(str(k))
                    or looks_like_combo_label(str(k))
                ):
                    continue
                a, e = actual.get(k), expected.get(k)
                if e is None:
                    continue
                if a is None or str(a).strip() != str(e).strip():
                    try:
                        if float(str(a).replace(",", "")) == float(str(e).replace(",", "")):
                            continue
                    except (TypeError, ValueError):
                        pass
                    diff[k] = {"actual": a, "expected": e, "op": "eq"}
        return status, diff

    diff = {}
    ok = True
    for k in set(actual) | set(expected):
        if str(k).startswith("__") or is_kpi_noise_key(str(k)) or looks_like_combo_label(str(k)):
            continue
        a, e = actual.get(k), expected.get(k)
        if e is None:
            continue
        if a is None:
            ok = False
            diff[k] = {"actual": None, "expected": e, "op": op, "error": "missing_actual"}
            continue
        try:
            af = float(str(a).replace(",", ""))
            ef = float(str(e).replace(",", ""))
            if op == "gte":
                passed = af >= ef
            elif op == "lte":
                passed = af <= ef
            elif op == "gt":
                passed = af > ef
            else:
                passed = af < ef
        except ValueError:
            passed = str(a).strip() == str(e).strip()
        if not passed:
            ok = False
            diff[k] = {"actual": a, "expected": e, "op": op}
    if not expected:
        return "pending", diff
    if not actual:
        return "pending", diff
    return ("pass" if ok else "fail"), diff


def _run_browserless(
    *,
    scenario_id: str,
    target: str,
    filters: list[dict[str, Any]],
    runner: ScriptRunner,
) -> dict[str, Any]:
    """One Browserless call with full matrix (isolateCombos=false)."""
    db = session_scope()
    try:
        code = _load_script_body(db, scenario_id, target, None)
        creds, report_url = _resolve_creds_and_url(db, scenario_id, target)
        wrapped = prepare_wrapped_script(code, creds, report_url, filters)
    finally:
        db.close()
    result = runner.run(wrapped)
    if not result.ok:
        return {
            "ok": False,
            "error": result.error_code or "browserless_error",
            "extracted": {"ok": False, "error": result.error_code},
        }
    raw = result.payload or {}
    if isinstance(raw.get("extracted"), dict):
        fe = dict(raw)
    else:
        inner = raw.get("data", raw) if isinstance(raw.get("data"), dict) else raw
        fe = {
            "extracted": inner if isinstance(inner, dict) else {"ok": True},
            **{k: v for k, v in raw.items() if k != "data"},
        }
    if "ok" not in fe:
        fe["ok"] = True
    return fe


def _account_failed_workstream_child(
    db,
    *,
    parent_run_id: str,
    report_id: str,
    error: str,
) -> None:
    """Roll up a report child that never produced a run (conflict / expand failure)."""
    from rtb_backend.jobs.finalize import _bump_workstream_parent

    try:
        _bump_workstream_parent(
            db,
            parent_run_id=str(parent_run_id),
            report_id=str(report_id),
            child_status="failed",
            counts={"pass": 0, "fail": 1, "cancelled": 0, "pending": 0, "total": 0},
            account_error=str(error or "child_failed"),
        )
        _log.info(
            "workstream_child_accounted parent=%s report=%s error=%s",
            str(parent_run_id)[:8],
            str(report_id)[:8],
            error,
        )
    except Exception:
        _log.exception(
            "workstream_child_account_failed parent=%s report=%s",
            str(parent_run_id)[:8],
            str(report_id)[:8],
        )


def handle_orchestrate_report_exec(job: dict) -> tuple[str, str | None, str | None]:
    """Create child report run (parent exempt from 409) + enqueue scenarios concurrency 1."""
    payload = job.get("payload") or {}
    report_id = payload.get("report_id")
    parent_run_id = payload.get("parent_run_id") or (
        str(job["run_id"]) if job.get("run_id") else None
    )
    created_by = str(job["created_by"]) if job.get("created_by") else None
    job_id = job.get("id")
    worker_id = job.get("_worker_id") or "worker"
    if not report_id or not parent_run_id:
        return "failed", None, "invalid_job_payload"

    db = session_scope()
    try:
        gate = run_gate_for_job(db, parent_run_id)
        if gate:
            # Parent cancelled/missing — do not bump; parent is already terminal or gone.
            return "cancelled", None, gate

        if job_id:
            heartbeat_job_detached(job_id, worker_id=worker_id)
            update_job_progress_detached(job_id, worker_id=worker_id, progress={"phase": "expand"})

        conflict = find_active_run_conflict(
            db,
            "report",
            str(report_id),
            parent_run_id=str(parent_run_id),
            exclude_run_id=str(parent_run_id),
        )
        if conflict:
            _account_failed_workstream_child(
                db,
                parent_run_id=str(parent_run_id),
                report_id=str(report_id),
                error="RUN_ALREADY_ACTIVE",
            )
            db.commit()
            return "failed", None, "RUN_ALREADY_ACTIVE"

        # Scenario / playwright jobs need real Browserless slots; this expand job may
        # have been enqueued with browserless_slots=0 (workstream fan-out).
        raw_slots = payload.get("browserless_slots")
        try:
            expand_slots = int(raw_slots) if raw_slots is not None else None
        except (TypeError, ValueError):
            expand_slots = None
        slots = (
            expand_slots
            if expand_slots and expand_slots > 0
            else browserless_slots_for_suite_child()
        )
        trig = payload.get("trigger_source") or "manual"
        summary: dict[str, Any] = {
            "concurrency": 1,
            "parent_run_id": str(parent_run_id),
            "login_blocked_profiles": [],
        }
        if payload.get("comparator"):
            summary["comparator"] = payload["comparator"]
        if payload.get("schedule_id"):
            summary["schedule_id"] = payload["schedule_id"]

        child = db.execute(
            text(
                """
                INSERT INTO public.runs
                  (scope_type, scope_id, trigger_source, status, summary, started_at)
                VALUES
                  ('report', CAST(:sid AS uuid), :trig, 'running', CAST(:sum AS jsonb), now())
                RETURNING id::text AS id
                """
            ),
            {
                "sid": str(report_id),
                "trig": trig,
                "sum": json_dumps(summary),
            },
        ).mappings().first()
        child_run_id = child["id"]

        scenario_ids = _list_scenario_ids_for_report(db, str(report_id))
        # Schedule ticks have created_by=NULL (no owner). Do NOT fabricate a
        # random uuid — worker_jobs.created_by REFERENCES users(id), so a
        # synthetic id IntegrityError-rolls back the child run and the brand
        # suite shows 10× child_failed with Total cases: 0 (run f1d8b0ef).
        _enqueue_scenario_children(
            db,
            run_id=child_run_id,
            scenario_ids=scenario_ids,
            created_by=created_by,
            concurrency=1,
            single_combo_id=None,
            browserless_slots=slots,
            trigger_source=trig,
            schedule_id=payload.get("schedule_id"),
            report_id=str(report_id),
            comparator=payload.get("comparator"),
        )
        db.commit()
        finalize_run(db, child_run_id)
        return "succeeded", f"orch_report:{report_id}:{child_run_id}", None
    except ApiError as e:
        db.rollback()
        try:
            _account_failed_workstream_child(
                db,
                parent_run_id=str(parent_run_id),
                report_id=str(report_id),
                error=str(e.error or "orchestrate_report_failed"),
            )
            db.commit()
        except Exception:
            db.rollback()
        return "failed", None, e.error
    except Exception:
        _log.exception("orchestrate_report_failed")
        db.rollback()
        try:
            _account_failed_workstream_child(
                db,
                parent_run_id=str(parent_run_id),
                report_id=str(report_id),
                error="orchestrate_report_failed",
            )
            db.commit()
        except Exception:
            db.rollback()
        return "failed", None, "orchestrate_report_failed"
    finally:
        db.close()


KPI_NOT_FOUND_SCENARIO_TYPES = frozenset({"reference_match", "warehouse_match"})


def apply_kpi_not_found(
    *,
    scen_type: str,
    source: str,
    status: str,
    diff: dict[str, Any] | None,
    actual_error: str | None,
    expected_error: str | None,
    actual_missing: list[str],
    actual_keys: list[str],
    expected_missing: list[str],
    expected_keys: list[str],
    comparison_labels: list[str] | None = None,
    actual_vals: dict[str, Any] | None = None,
    expected_vals: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any], str | None, str | None]:
    """Python-only: a configured KPI that cannot be resolved on a side records a
    ``kpi_not_found`` error on that side (key names only) instead of a silent
    pending. Any non-empty ``actual.error`` / ``expected.error`` derives to fail in
    result_status._first_payload_error and FE firstPayloadError. Existing errors win.

    Safety net for EXISTING saved scripts (``comparison_labels`` given): a configured
    KPI that resolved but is null / blank on a side with no error there records
    ``kpi_empty_or_not_found`` (key names only) — never a silent pending. Templates
    turn "label not found" into ``null`` without an error, so this is the only
    signal for those rows until the templates report per-KPI errors.

    Returns (status, diff, actual_error, expected_error).
    """
    out_diff = dict(diff or {})
    if scen_type not in KPI_NOT_FOUND_SCENARIO_TYPES:
        return status, out_diff, actual_error, expected_error
    has_expected_side = source in ("reference_script", "warehouse")
    side = "reference" if source == "reference_script" else "warehouse"
    category: str | None = None
    if actual_missing and not actual_error:
        actual_error = kpi_not_found_error(actual_missing, actual_keys, side="script")
        category = category or "kpi_not_found"
    if expected_missing and not expected_error and has_expected_side:
        expected_error = kpi_not_found_error(expected_missing, expected_keys, side=side)
        category = category or "kpi_not_found"
    labels = [lbl for lbl in (comparison_labels or []) if lbl]
    if labels:
        a_empty = [
            lbl
            for lbl in labels
            if lbl not in actual_missing and _blank_kpi((actual_vals or {}).get(lbl))
        ]
        if a_empty and not actual_error:
            actual_error = kpi_empty_error(a_empty, actual_keys, side="script")
            category = category or "kpi_empty_or_not_found"
        e_empty = [
            lbl
            for lbl in labels
            if lbl not in expected_missing and _blank_kpi((expected_vals or {}).get(lbl))
        ]
        if e_empty and not expected_error and has_expected_side:
            expected_error = kpi_empty_error(e_empty, expected_keys, side=side)
            category = category or "kpi_empty_or_not_found"
    if category:
        status = "fail"
        out_diff.setdefault("failure_category", category)
    return status, out_diff, actual_error, expected_error


def _blank_kpi(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _build_expected_for_combo(
    *,
    scenario_id: str,
    combo: dict[str, Any],
    scen_type: str,
    sql_tpl: str | None,
    ref_payload: dict[str, Any] | None,
    key_map: list[dict[str, Any]] | None = None,
    has_combos: bool = False,
    comparison_labels: list[str] | None = None,
    aliases: dict[str, str] | None = None,
    scraped: dict[str, Any] | None = None,
    expected_missing_out: list[str] | None = None,
    expected_keys_out: list[str] | None = None,
    n_combos: int = 1,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    """Returns (expected_vals, sql_meta, sql_row). Own DB session for warehouse.

    ``expected_missing_out`` / ``expected_keys_out`` (Python-only, kpi_not_found):
    configured labels unresolvable on the expected side, and the key/column names
    that side did return (names only).
    """
    label = combo.get("label")
    if ref_payload is not None or scen_type == "reference_match":
        pick = pick_combo_result(
            ref_payload,
            combo,
            n_combos=n_combos,
            configured_labels=list(comparison_labels or []),
        )
        raw_expected = pick.values
        if expected_keys_out is not None:
            expected_keys_out.extend(kpi_returned_keys(raw_expected))
        # Python-only: expected is projected onto configured labels like actual,
        # so reference bookkeeping (next_combo_start, browser, …) is never stored.
        expected_vals = project_expected_for_comparison(
            comparison_labels=comparison_labels or [],
            expected=raw_expected,
            aliases=aliases or {},
            missing_out=expected_missing_out,
        )
        top_error = (ref_payload or {}).get("error")
        pick_error = pick.error or pick.row_error
        sql_meta = {
            "source": "reference_script",
            "ok": (ref_payload or {}).get("ok", True) is not False and not pick_error,
            "error": top_error or pick_error,
            "ran_without_filters": False,
            "configured_kpi_states": configured_kpi_states(
                list(comparison_labels or []), raw_expected, aliases=aliases or {}
            ),
        }
        if not top_error and pick_error:
            sql_meta["failure_category"] = (
                COMBO_NOT_FOUND if pick.error else "scrape_failed"
            )
        return expected_vals, sql_meta, expected_vals or None

    if sql_tpl:
        # Deno agent-orchestrate/index.ts:2277-2279 — WHERE from FE↔BE key map
        # (only "Total" skipped), only when the scenario has filter combinations.
        built = (
            build_where(combo.get("filters") or {}, key_map or [])
            if has_combos
            else {"where": "", "pairs": [], "missing": []}
        )
        if built["missing"]:
            # index.ts:2280-2313 — fail this combo without running SQL.
            sql_meta = {
                "source": "warehouse",
                "ok": False,
                "error": "missing_filter_mapping",
                "missing_keys": built["missing"],
                "where_clause": None,
                "ran_without_filters": not has_combos,
            }
            return {}, sql_meta, None
        db = session_scope()
        try:
            # index.ts:2315-2321 — run-warehouse-sql payload (no `filters`).
            wh = run_warehouse_sql(
                db,
                scenario_id=scenario_id,
                sql_template_id=sql_tpl,
                where_clause=built["where"] or None,
                filter_pairs=built["pairs"],
                limit=5,
            )
        except Exception:
            wh = {"ok": False, "error": "warehouse_failed"}
        finally:
            db.close()
        # index.ts:2322-2331: meta only — no resolved_sql in test_results.
        rows = wh.get("rows") if isinstance(wh.get("rows"), list) else []
        sql_meta = {
            "source": "warehouse",
            "connector": wh.get("connector"),
            "where_clause": built["where"] or None,
            "missing_keys": built["missing"],
            "ok": wh.get("ok"),
            "error": wh.get("error"),
            "row_count": wh.get("row_count") if wh.get("row_count") is not None else len(rows),
            "ran_without_filters": not has_combos,
        }
        cols = wh.get("columns") if isinstance(wh.get("columns"), list) else []
        sql_row = rows[0] if rows and isinstance(rows[0], dict) else None
        if expected_keys_out is not None:
            expected_keys_out.extend(str(c) for c in cols[:20])
        # index.ts:2333-2374 — expected keyed by comparison KPI label.
        expected_vals = map_sql_to_expected(
            comparison_labels=comparison_labels or [],
            scraped=scraped or {},
            aliases=aliases or {},
            columns=cols,
            rows=[r for r in rows if isinstance(r, dict)],
            scalar=wh.get("scalar"),
            missing_out=expected_missing_out,
        )
        return expected_vals, sql_meta, sql_row

    return {}, {"source": "none", "ok": True}, None


def swap_goto_url(src: str, new_url: str, old_url: str | None = None) -> str:
    """Port of Deno agent-orchestrate ``swapGotoUrl`` (L936–L950)."""
    if not src or not new_url:
        return src
    out = src
    if old_url and old_url != new_url:
        out = out.replace(old_url, new_url)
    m = re.search(r"(page\s*\.\s*goto\s*\(\s*)(['\"`])([^'\"`]*)\2", out)
    if m and new_url not in out:
        out = out[: m.start()] + f"{m.group(1)}{m.group(2)}{new_url}{m.group(2)}" + out[m.end():]
    return out


def _ensure_reference_code(
    db,
    *,
    scenario_id: str,
    script: dict[str, Any] | None,
    main_code: str,
    hard_cap_started: float,
) -> tuple[str | None, bool]:
    """Deno agent-orchestrate L1556–L1580 for reference_match.

    Saved ``__reference_playwright_code`` → use it. Else if report.reference_url and
    report.url differ → URL swap of the main code, saved as
    ``{__reference_playwright_code, __reference_generated_by: "url_swap"}``.
    Else inline reference auto-gen (``callFn("agent-scripts", {scenario_id,
    target:"reference"})`` — default validate, no timeout) via the shared core.

    Returns ``(ref_error, autogen_ran)``. ``ref_error`` mirrors Deno
    ``gen?.error || gen?.message || "reference_script_generation_failed"``.
    """
    spec = (script or {}).get("assertion_spec") or {}
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError:
            spec = {}
    if str((spec or {}).get(REF_CODE_KEY) or "").strip():
        return None, False

    urls = db.execute(
        text(
            """
            SELECT r.url, r.reference_url
            FROM public.scenarios s JOIN public.reports r ON r.id = s.report_id
            WHERE s.id = CAST(:sid AS uuid)
            """
        ),
        {"sid": scenario_id},
    ).mappings().first() or {}
    ref_url = str(urls.get("reference_url") or "")
    primary_url = str(urls.get("url") or "")

    if ref_url and primary_url and ref_url != primary_url:
        ref_code = swap_goto_url(main_code, ref_url, primary_url)
        if ref_code and (script or {}).get("id"):
            db.execute(
                text(
                    """
                    UPDATE public.scripts
                       SET assertion_spec = COALESCE(assertion_spec, '{}'::jsonb)
                                            || CAST(:patch AS jsonb)
                     WHERE id = CAST(:id AS uuid)
                    """
                ),
                {
                    "id": str(script["id"]),
                    "patch": json_dumps(
                        {REF_CODE_KEY: ref_code, "__reference_generated_by": "url_swap"}
                    ),
                },
            )
            db.commit()
        return (None if ref_code.strip() else "reference_script_generation_failed"), False

    from rtb_backend.jobs.generate_script import run_generate_script_core
    from rtb_backend.script_gen.llm import LlmNoCodeError

    try:
        out = run_generate_script_core(
            db,
            scenario_id=scenario_id,
            target="reference",
            hard_cap_started=hard_cap_started,
        )
        db.commit()
    except LlmNoCodeError:
        db.rollback()
        return "LLM_NO_CODE", True  # Deno: gen.error ("LLM_NO_CODE") wins over message
    except Exception:
        _log.exception("orchestrate_ref_autogen_failed scenario_id=%s", scenario_id)
        db.rollback()
        return "generate_failed", True  # Deno String(e) — masked
    if not str(out.get("playwright_code") or "").strip():
        return "reference_script_generation_failed", True
    return None, True


_INFRA_ERRORS = frozenset({"browserless_failed", "browserless_error"})


def _unexecuted_reason(error_code: str) -> str:
    """Map a child error_code to a Deno UnexecutedReason (run-accounting.ts L8–L13)."""
    if error_code in ("job_hard_cap", "worker_lost"):
        return "browserless_timeout"
    if error_code in _INFRA_ERRORS:
        return "blocked"
    if error_code in ("login_blocked", "auth_failure"):
        return "auth_failure"
    if error_code in ("cancelled", "run_cancelled"):
        return "cancelled"
    return "not_started"


def _pick_unexecuted_status(reason: str) -> str:
    """Deno pickUnexecutedStatus (run-accounting.ts L24–L30)."""
    if reason == "cancelled":
        return "cancelled"
    if reason == "auth_failure":
        return "auth_failure"
    if reason in ("browserless_timeout", "blocked"):
        return "browserless_timeout"
    return "pending"  # missing work must not masquerade as deliberate cancellation


def ensure_scenario_has_rows(
    db,
    *,
    run_id: str,
    scenario_id: str,
    error_code: str | None,
    single_combo_id: str | None = None,
) -> int:
    """No scenario may end with zero test_results rows (F2/C2).

    Rows = Deno ``buildUnexecutedRows`` (_shared/run-accounting.ts L32–L64): one per
    combo unit, status from ``pickUnexecutedStatus``. finalize_run counts
    browserless_timeout as fail and leftover pending as a failed run (Deno L2941–L2960).
    Caller commits. Returns rows inserted.
    """
    has = db.execute(
        text(
            "SELECT 1 FROM public.test_results "
            "WHERE run_id = CAST(:r AS uuid) AND scenario_id = CAST(:s AS uuid) LIMIT 1"
        ),
        {"r": run_id, "s": scenario_id},
    ).first()
    if has:
        return 0
    meta = _scenario_meta(db, scenario_id)
    if not meta:
        return 0
    reason = _unexecuted_reason(str(error_code or "not_started"))
    status = _pick_unexecuted_status(reason)
    category = (
        "not_started" if reason == "not_started"
        else "infrastructure_blocked" if reason == "blocked"
        else reason
    )
    detail = str(error_code or category)
    crit = meta.get("criticality") or "medium"
    n = 0
    for c in _combos_for_scenario(db, scenario_id, single_combo_id):
        db.execute(
            text(
                """
                INSERT INTO public.test_results
                  (id, run_id, scenario_id, status, expected, actual, diff,
                   criticality, severity, analysis)
                VALUES (gen_random_uuid(), CAST(:rid AS uuid), CAST(:sid AS uuid), :st,
                        CAST(:exp AS jsonb), CAST(:act AS jsonb), CAST(:diff AS jsonb),
                        :crit, :crit, :analysis)
                """
            ),
            {
                "rid": run_id,
                "sid": scenario_id,
                "st": status,
                "exp": json_dumps(
                    {
                        "combo_id": c.get("id"),
                        "filter": c.get("label"),
                        "error": detail,
                        "reason": category,
                        "unexecuted": True,
                    }
                ),
                "act": json_dumps(
                    {
                        "combo_id": c.get("id"),
                        "requested_filters": c.get("filters") or {},
                        "error": detail,
                        "execution": {
                            "status": status,
                            "failure_category": category,
                            "error": detail,
                            "unexecuted": True,
                        },
                    }
                ),
                "diff": json_dumps(
                    {"failure_category": category, "error": detail, "unexecuted": True}
                ),
                "crit": crit,
                "analysis": f"Not executed: {category}",
            },
        )
        n += 1
    return n


def _ensure_rows_for_job(job: dict, error_code: str | None) -> None:
    payload = job.get("payload") or {}
    scenario_id = str(payload.get("scenario_id") or "")
    run_id = str(job["run_id"]) if job.get("run_id") else None
    if not scenario_id or not run_id:
        return
    db = session_scope()
    try:
        ensure_scenario_has_rows(
            db,
            run_id=run_id,
            scenario_id=scenario_id,
            error_code=error_code,
            single_combo_id=payload.get("single_combo_id"),
        )
        db.commit()
    except Exception:
        _log.exception("orchestrate_zero_row_guard_failed scenario_id=%s", scenario_id)
        db.rollback()
    finally:
        db.close()


def handle_orchestrate_scenario_exec(job: dict) -> tuple[str, str | None, str | None]:
    try:
        status, ref, err = _handle_orchestrate_scenario_inner(job)
    except Exception:
        _log.exception("orchestrate_scenario_unhandled")
        status, ref, err = "failed", None, "orchestrate_failed"
    if status == "failed":
        _ensure_rows_for_job(job, err)
    return status, ref, err


def _handle_orchestrate_scenario_inner(job: dict) -> tuple[str, str | None, str | None]:
    """Script → Browserless (full matrix) → per-combo warehouse/ref → compare → persist."""
    payload = job.get("payload") or {}
    scenario_id = str(payload.get("scenario_id") or "")
    run_id = str(job["run_id"]) if job.get("run_id") else None
    job_id = job.get("id")
    worker_id = job.get("_worker_id") or "worker"
    if not scenario_id or not run_id:
        return "failed", None, "invalid_job_payload"

    single_combo = payload.get("single_combo_id")
    comparator = payload.get("comparator")
    try:
        concurrency = int(payload.get("concurrency") or 1)
    except (TypeError, ValueError):
        concurrency = 1
    pool_size = max(1, min(concurrency, 8))
    child_started = time.monotonic()
    hard_deadline = child_started + playwright_job_hard_cap_s()

    ref_error: str | None = None
    db = session_scope()
    try:
        gate = run_gate_for_job(db, run_id)
        if gate:
            return "cancelled", None, gate

        if job_id:
            heartbeat_job_detached(job_id, worker_id=worker_id)

        meta = _scenario_meta(db, scenario_id)
        crit = meta.get("criticality") or "medium"
        scen_type = meta.get("type") or "warehouse_match"
        script = _load_canonical(db, scenario_id)
        code = str((script or {}).get("playwright_code") or "").strip()
        combos = _combos_for_scenario(db, scenario_id, single_combo)

        if not code:
            # #9c inline auto-gen — Deno agent-orchestrate L1464:
            #   callFn("agent-scripts", { scenario_id }) — no skip_validate /
            #   validate_max_attempts, so validate runs with env defaults (5 attempts),
            #   and callFn has no timeout. No nested generate_script job here.
            from rtb_backend.jobs.generate_script import run_generate_script_core
            from rtb_backend.script_gen.llm import LlmNoCodeError

            gen_error = AUTOGEN_NO_CODE_MESSAGE
            try:
                run_generate_script_core(
                    db,
                    scenario_id=scenario_id,
                    target="main",
                    hard_cap_started=child_started,
                )
                db.commit()
                script = _load_canonical(db, scenario_id)
                code = str((script or {}).get("playwright_code") or "").strip()
            except LlmNoCodeError:
                try:
                    db.rollback()
                except Exception:
                    pass
                gen_error = AUTOGEN_LLM_NO_CODE_MESSAGE
                code = ""
            except Exception:
                _log.exception("orchestrate_autogen_failed scenario_id=%s", scenario_id)
                try:
                    db.rollback()
                except Exception:
                    pass
                # Deno writes String(e); masked here (no raw exception text in rows).
                gen_error = "generate_failed"
                code = ""
            # Child cap must cover auto-gen: the P14 Browserless budget restarts
            # after generate (generate itself is bounded by GENERATE_SCRIPT_HARD_CAP_S).
            hard_deadline = max(hard_deadline, time.monotonic() + playwright_job_hard_cap_s())

            if not code:
                # Deno L1471–L1479: ONE row per scenario (not per combo),
                # expected.error = "script_generation_failed" (FE RunScenarioCard
                # keys its "Script generation failed" banner on this), diff null,
                # no rank_score / screenshot.
                _insert_test_result(
                    db,
                    run_id=run_id,
                    scenario_id=scenario_id,
                    status="fail",
                    expected={"error": "script_generation_failed"},
                    actual={"error": gen_error},
                    diff=None,
                    criticality=crit,
                    severity=crit,
                    rank_score=None,
                    screenshot_url=None,
                )
                db.commit()
                finalize_run(db, run_id)
                return "failed", None, "generate_failed"

        if scen_type == "reference_match":
            ref_error, ref_autogen_ran = _ensure_reference_code(
                db,
                scenario_id=scenario_id,
                script=script,
                # Deno L1567 swaps executableCode = String(script.playwright_code) — RAW
                # saved bytes, not the .strip()ped `code` used for the emptiness check.
                main_code=str((script or {}).get("playwright_code") or ""),
                hard_cap_started=child_started,
            )
            if ref_autogen_ran:
                # Same cap handling as main auto-gen (W2).
                hard_deadline = max(
                    hard_deadline, time.monotonic() + playwright_job_hard_cap_s()
                )

        cred_id = _cred_profile_id(db, scenario_id, "main")
        blocked = is_login_blocked(db, run_id, cred_id)
        sql_tpl = None
        if script and script.get("sql_template_id"):
            sql_tpl = str(script["sql_template_id"])
        elif meta.get("default_sql_template_id"):
            sql_tpl = str(meta["default_sql_template_id"])
        # Deno index.ts:1390-1396, 1483-1520 — key map + comparison KPI labels.
        key_map = _key_map_for_report(db, meta.get("report_id"))
        cmp_labels, kpi_scope_source = comparison_kpi_selection(
            _assertion_spec(script),
            report_kpi_labels(_report_kpi_config(db, meta.get("report_id"))),
        )
        cmp_aliases = kpi_aliases(_assertion_spec(script))

        update_job_progress_detached(
            job_id,
            worker_id=worker_id,
            progress={"phase": "login_blocked" if blocked else "browserless"},
        )
        db.commit()
    except Exception:
        _log.exception("orchestrate_scenario_prepare_failed")
        db.rollback()
        return "failed", None, "orchestrate_prepare_failed"
    finally:
        db.close()

    if time.monotonic() > hard_deadline:
        return "failed", None, "job_hard_cap"

    runner: ScriptRunner = pw._RUNNER_OVERRIDE or FunctionRunner()
    # Deno index.ts:1537 hasCombos — Python uses a {"id": None} placeholder when empty.
    has_combos = any(c.get("id") is not None for c in combos)
    full_matrix = [
        {"id": c.get("id"), "label": c.get("label"), "filters": c.get("filters") or {}}
        for c in combos
    ]

    main_payload: dict[str, Any]
    ref_payload: dict[str, Any] | None = None
    login_blocked_flag = False
    need_ref = scen_type == "reference_match"

    if blocked:
        main_payload = {
            "ok": False,
            "error": "login_blocked",
            "extracted": {"ok": False, "error": "login_blocked"},
            "__rtb_login_blocked": True,
        }
        login_blocked_flag = True
    else:
        try:
            main_payload = _run_browserless(
                scenario_id=scenario_id,
                target="main",
                filters=full_matrix,
                runner=runner,
            )
            if need_ref and ref_error:
                # Deno L1762/L1831: wantRef = isRef && !refError && refCode — no ref
                # scrape; per-combo rows carry sql.error = refError (L2221–L2236).
                ref_payload = {
                    "ok": False,
                    "error": ref_error,
                    "extracted": {"ok": False, "error": ref_error},
                }
            elif need_ref:
                ref_payload = _run_browserless(
                    scenario_id=scenario_id,
                    target="reference",
                    filters=full_matrix,
                    runner=runner,
                )
        except ApiError as e:
            return "failed", None, e.error
        except Exception:
            _log.exception("orchestrate_browserless_failed")
            return "failed", None, "browserless_failed"

        main_class = classify_runtime_payload(main_payload, target="main")
        if main_class["auth_failure"]:
            # Only Deno-structured auth evidence may trip the shared profile breaker.
            db = session_scope()
            try:
                mark_login_blocked(db, run_id, cred_id)
                db.commit()
            finally:
                db.close()
            login_blocked_flag = True
            main_payload = {
                **main_payload,
                "ok": False,
                "error": main_class["error"] or main_payload.get("error"),
                "__rtb_login_blocked": True,
            }

    if time.monotonic() > hard_deadline:
        return "failed", None, "job_hard_cap"

    # Persist per combo (pool ≤ min(concurrency, 8) for expected build; insert serial)
    db = session_scope()
    try:
        gate = run_gate_for_job(db, run_id)
        if gate:
            return "cancelled", None, gate

        if job_id:
            heartbeat_job_detached(job_id, worker_id=worker_id)
            update_job_progress_detached(
                job_id, worker_id=worker_id, progress={"phase": "compare"}
            )

        shot_key = None
        png = extract_screenshot_png(main_payload)
        if png and len(png) <= SCREENSHOT_MAX_BYTES:
            key = artifact_key(
                run_id=run_id,
                scenario_id=scenario_id,
                artifact_id=str(uuid4()),
                ext="png",
            )
            get_artifact_store().put_bytes(key, png, content_type="image/png")
            shot_key = key

        scrape_failed = login_blocked_flag or _scrape_failed(main_payload)

        if scrape_failed:
            err_msg = (
                "login_blocked"
                if login_blocked_flag
                else (
                    main_payload.get("error")
                    or (main_payload.get("extracted") or {}).get("error")
                    or "scrape_failed"
                )
            )
            is_auth = login_blocked_flag or "login" in str(err_msg).lower()
            for c in combos:
                _insert_test_result(
                    db,
                    run_id=run_id,
                    scenario_id=scenario_id,
                    status="auth_failure" if is_auth else "fail",
                    expected={
                        "combo_id": c.get("id"),
                        "source": "reference_script" if need_ref else "scrape",
                        "filter": c.get("label"),
                        "values": (
                            _pick_combo_kpis(ref_payload, c, n_combos=len(combos))
                            if ref_payload
                            else {}
                        ),
                        "error": None,
                    },
                    actual={
                        "combo_id": c.get("id"),
                        "filter": c.get("label"),
                        "values": {},
                        "error": err_msg,
                        "requested_filters": c.get("filters") or {},
                        "filters_applied": c.get("filters") or {},
                    },
                    diff={
                        "failure_category": "auth_failure" if is_auth else "scrape_failed",
                        "error": err_msg,
                    },
                    criticality=crit,
                    severity=crit,
                    rank_score=None,  # Deno scrape-fail path omits rank_score
                    screenshot_url=shot_key,
                )
            db.commit()
            finalize_run(db, run_id)
            return (
                "failed",
                None,
                "login_blocked" if login_blocked_flag else "scrape_failed",
            )

        # Build expected+status per combo (warehouse can fail per-combo — O7).
        # Deno persists a fresh actualMap projected onto configured comparison labels;
        # never persist every incidental key from the raw browser scrape.
        n_combos = len(combos)
        main_picks = [
            pick_combo_result(
                main_payload,
                c,
                n_combos=n_combos,
                configured_labels=cmp_labels,
            )
            for c in combos
        ]
        main_picks_by_id = {str(c.get("id")): pick for c, pick in zip(combos, main_picks)}
        scoped_labels = list(cmp_labels)
        out_of_scope: list[str] = []
        has_scope_evidence = False
        if kpi_scope_source == "report_fallback":
            scoped_labels, out_of_scope, has_scope_evidence = report_fallback_kpi_scope(
                cmp_labels,
                main_picks,
                aliases=cmp_aliases,
            )
            _log.info(
                "kpi_scope source=report_fallback in_scope=%s out_of_scope=%s scenario_id=%s run_id=%s",
                len(scoped_labels),
                out_of_scope,
                scenario_id,
                run_id,
            )

        def _one(c: dict[str, Any]) -> dict[str, Any]:
            # Python-only: read THIS combo's row; never merge other combos' values.
            main_pick = main_picks_by_id[str(c.get("id"))]
            raw_scraped = main_pick.values
            if (
                kpi_scope_source == "report_fallback"
                and has_scope_evidence
                and not scoped_labels
                and not main_pick.error
                and not main_pick.row_error
            ):
                return {
                    "combo": c,
                    "status": "fail",
                    "expected_vals": {},
                    "actual_vals": {},
                    "sql_meta": {"source": "none", "ok": True},
                    "sql_row": None,
                    "diff": attach_payload_shape_diagnostic(
                        {
                            "failure_category": "no_kpis_in_scope",
                            "error": "no_kpis_in_scope",
                            "kpi_scope_source": "report_fallback",
                            "kpis_out_of_scope": out_of_scope,
                        },
                        main_payload=main_payload,
                        reference_payload=ref_payload,
                        main_kpi_states=[],
                        reference_kpi_states=None,
                        run_id=run_id,
                        scenario_id=scenario_id,
                    ),
                    "source": "none",
                    "actual_error": None,
                    "expected_error": None,
                }
            actual_missing: list[str] = []
            expected_missing: list[str] = []
            expected_keys: list[str] = []
            actual_vals = project_actual_for_comparison(
                comparison_labels=scoped_labels,
                scraped=raw_scraped,
                aliases=cmp_aliases,
                missing_out=actual_missing,
            )
            expected_vals, sql_meta, sql_row = _build_expected_for_combo(
                scenario_id=scenario_id,
                combo=c,
                scen_type=scen_type,
                sql_tpl=sql_tpl,
                ref_payload=ref_payload if need_ref else None,
                key_map=key_map,
                has_combos=has_combos,
                comparison_labels=scoped_labels,
                aliases=cmp_aliases,
                scraped=actual_vals,
                expected_missing_out=expected_missing,
                expected_keys_out=expected_keys,
                n_combos=n_combos,
            )
            source = sql_meta.get("source") or "none"
            actual_error = main_pick.error or main_pick.row_error
            if sql_meta.get("error") == "missing_filter_mapping":
                # Deno index.ts:2280-2313 — mapping failure row, SQL not run.
                missing = list(sql_meta.get("missing_keys") or [])
                return {
                    "combo": c,
                    "status": "fail",
                    "expected_vals": {},
                    "actual_vals": actual_vals,
                    "sql_meta": sql_meta,
                    "sql_row": None,
                    "diff": {"error": "missing_filter_mapping", "missing_keys": missing},
                    "source": source,
                    "actual_error": f"Missing FE-to-BE filter mapping for: {', '.join(missing)}",
                }
            if (
                source in ("warehouse", "reference_script")
                and sql_meta.get("ok") is False
                and (
                    not expected_vals
                    # Expected is projected to configured labels (all-None when the
                    # reference combo failed), so "empty" no longer means {}.
                    or source == "reference_script"
                )
            ):
                # reference_script: Deno refOutcome != pass → comboPass=false (L2725–L2741).
                status = "fail"
                diff_map = {"error": sql_meta.get("error") or "warehouse_error"}
            else:
                status, diff_map = _compare_with_op(
                    actual_vals, expected_vals, comparator=comparator if need_ref else None
                )
                if source == "warehouse":
                    # Deno index.ts:2650-2672 — a KPI whose expected value is null
                    # fails ("no_expected_value"); the shared Python comparator skips it.
                    null_labels = [k for k, v in expected_vals.items() if v is None]
                    if null_labels:
                        status = "fail"
                        diff_map = dict(diff_map or {})
                        for k in null_labels:
                            diff_map[k] = {"expected": None, "error": "no_expected_value"}
            # Row-level script failure / combo not located → fail with that error.
            # Set the category first: apply_kpi_not_found keeps an existing one.
            pick_category = None
            if main_pick.error:
                actual_error = _combo_not_found_message(main_pick)
                pick_category = COMBO_NOT_FOUND
            elif main_pick.row_error:
                pick_category = "scrape_failed"
            elif sql_meta.get("failure_category"):
                pick_category = sql_meta["failure_category"]
            if pick_category:
                status = "fail"
                diff_map = dict(diff_map or {})
                diff_map["failure_category"] = pick_category
                diff_map.setdefault("error", actual_error or sql_meta.get("error"))
            status, diff_map, actual_error, expected_error = apply_kpi_not_found(
                scen_type=scen_type,
                source=source,
                status=status,
                diff=diff_map,
                actual_error=actual_error,
                expected_error=sql_meta.get("error"),
                actual_missing=actual_missing,
                actual_keys=kpi_returned_keys(raw_scraped),
                expected_missing=expected_missing,
                expected_keys=expected_keys,
                comparison_labels=scoped_labels,
                actual_vals=actual_vals,
                expected_vals=expected_vals,
            )
            if kpi_scope_source == "report_fallback" and out_of_scope:
                diff_map = dict(diff_map or {})
                diff_map["kpi_scope_source"] = "report_fallback"
                diff_map["kpis_out_of_scope"] = out_of_scope
            failure_category = str((diff_map or {}).get("failure_category") or "")
            if failure_category in {
                "kpi_not_found",
                "kpi_empty_or_not_found",
                "no_kpis_in_scope",
                COMBO_NOT_FOUND,
            }:
                diff_map = attach_payload_shape_diagnostic(
                    diff_map,
                    main_payload=main_payload,
                    reference_payload=ref_payload,
                    main_kpi_states=configured_kpi_states(
                        scoped_labels, raw_scraped, aliases=cmp_aliases
                    ),
                    reference_kpi_states=sql_meta.get("configured_kpi_states")
                    if isinstance(sql_meta.get("configured_kpi_states"), list)
                    else None,
                    run_id=run_id,
                    scenario_id=scenario_id,
                )
            return {
                "combo": c,
                "status": status,
                "expected_vals": expected_vals,
                "actual_vals": actual_vals,
                "sql_meta": sql_meta,
                "sql_row": sql_row,
                "diff": diff_map,
                "source": source,
                "actual_error": actual_error,
                "expected_error": expected_error,
            }

        built: list[dict[str, Any]] = []
        if pool_size == 1 or len(combos) == 1:
            built = [_one(c) for c in combos]
        else:
            with ThreadPoolExecutor(max_workers=pool_size) as ex:
                futs = {ex.submit(_one, c): i for i, c in enumerate(combos)}
                ordered: list[dict[str, Any] | None] = [None] * len(combos)
                for fut in as_completed(futs):
                    ordered[futs[fut]] = fut.result()
                built = [x for x in ordered if x is not None]

        for row in built:
            c = row["combo"]
            status = row["status"]
            passed = status == "pass"
            _insert_test_result(
                db,
                run_id=run_id,
                scenario_id=scenario_id,
                status=status,
                expected={
                    "combo_id": c.get("id"),
                    "error": row["sql_meta"].get("error") or row.get("expected_error"),
                    "source": row["source"],
                    "filter": c.get("label"),
                    "where_clause": row["sql_meta"].get("where_clause"),
                    "values": row["expected_vals"],
                    "row": row["sql_row"],
                    "sql": row["sql_meta"],
                },
                actual={
                    "combo_id": c.get("id"),
                    "filter": c.get("label"),
                    "values": row["actual_vals"],
                    "requested_filters": c.get("filters") or {},
                    "filters_applied": c.get("filters") or {},
                    "error": row.get("actual_error"),
                },
                diff=row["diff"] or {},
                criticality=None if passed else crit,
                severity=None if passed else crit,
                rank_score=_rank_for(crit, passed=passed),
                screenshot_url=shot_key,
            )

        db.commit()
        finalize_run(db, run_id)
        return "succeeded", f"orch_scenario:{scenario_id}", None
    except Exception:
        _log.exception("orchestrate_scenario_persist_failed")
        db.rollback()
        return "failed", None, "orchestrate_persist_failed"
    finally:
        db.close()
