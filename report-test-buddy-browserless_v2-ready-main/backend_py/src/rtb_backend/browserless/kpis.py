"""extractKpisFromRun parity — port of ScenarioDetail.tsx helpers (Y5).

Golden fixtures generated from the real FE module via
``scripts/generate-kpi-extract-fixtures.mjs``.
"""

from __future__ import annotations

import re
from typing import Any

KPI_SKIP_KEYS = frozenset(
    {
        "filters_applied",
        "nbrx_elements_found",
        "extraction_error",
        "raw_value",
        "raw_extraction",
        "screenshot",
        "screenshot_b64",
        "screenshot_url",
        "error",
        "ok",
        "note",
        "title",
        "url",
        "result",
        "extracted",
        "report_url",
        "debug",
        "page_snapshot",
        "provider",
        "live_url",
        "requested_mode",
        "fallback_reason",
    }
)

KPI_META_KEYS = frozenset(
    {
        "combo_id",
        "combination_id",
        "requested_filters",
        "filter_verification",
        "execution_status",
        "execution",
        "created_at",
        "run_id",
        "result_id",
        "via",
        "role",
        "nth",
        "selector",
        "locator",
        "snapshot",
        "clicked",
        "opened",
        "option",
        "clickedText",
        "job_id",
        "source",
        "filter",
        "filters",
        "metric",
        "time_bucket",
        "timebucket",
        "navigation",
        "area",
        "region",
        "territory",
        "time_grain",
        "time_grain_retry",
        "chart_title",
        "show_data_error",
        "mstr_error_dismissed",
        "tabledata_rejected",
        "dossier_ready",
        "periods",
        "missing",
        "unparsed_periods",
        "consecutive",
        "trend_error",
        "grains",
        "show_data_debug",
        "extract_via",
        "first_col0",
        "selected_grain",
        "time_grain_click",
        "grain_retries",
        "headers",
        "tableData",
        "tabledata",
        "dates",
        "dates_iso",
        "log",
        "timings",
        "on_screen_selection",
        # Nested playwright maps — never KPI rows (keep aligned with FE extract).
        "results_by_id",
        "diagnostics",
        "kpi_display",
        "locators",
    }
)

KPI_NOISE_NORM = frozenset(
    re.sub(r"[^a-z0-9]", "", k.lower()) for k in (*KPI_SKIP_KEYS, *KPI_META_KEYS)
)


def is_kpi_noise_key(k: str) -> bool:
    raw = str(k or "")
    if not raw or raw.startswith("__"):
        return True
    if raw in KPI_SKIP_KEYS or raw in KPI_META_KEYS:
        return True
    if re.search(
        r"(?:^|[_\s-])(grid_ready|show_data|show_data_debug|show_data_error|open_result|navigation|filters_applied|popup_debug|debug)$",
        raw,
        re.I,
    ) or re.search(
        r"_(grid_ready|show_data|show_data_debug|show_data_error|open_result|navigation|filters_applied|popup_debug|debug)$",
        raw,
        re.I,
    ):
        return True
    return re.sub(r"[^a-z0-9]", "", raw.lower()) in KPI_NOISE_NORM


def looks_like_locator_junk(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    s = v.strip().lower()
    return s.startswith("aria-") or s == "via" or "locator" in s or "row-grid" in s


def looks_like_combo_label(k: str) -> bool:
    if re.search(r" / ", k) or re.match(r"^combo[_ ]?\d+", k, re.I) or re.match(r"^filter #\d+", k, re.I):
        return True
    # Filter-matrix labels from playwright (e.g. "Area: AA - East Region: Total …").
    return bool(re.search(r":\s", k) and re.search(r"(area|region|territory|time\s*bucket|filter)", k, re.I))


def unwrap_kpi_leaf(v: Any) -> Any:
    if v is None or isinstance(v, bool):
        return None
    if looks_like_locator_junk(v):
        return None
    if isinstance(v, (int, float, str)):
        return v
    if isinstance(v, list):
        return v if v else None
    if not isinstance(v, dict):
        return None
    if "value" in v:
        inner = unwrap_kpi_leaf(v.get("value"))
        if inner is not None:
            return inner
    keys = [k for k in v.keys() if not is_kpi_noise_key(str(k))]
    if not keys:
        return None
    if any(looks_like_combo_label(str(k)) for k in keys):
        return None
    cleaned: dict[str, Any] = {}
    for k in keys:
        u = unwrap_kpi_leaf(v[k])
        if u is not None:
            cleaned[str(k)] = u
    return cleaned if cleaned else None


def extract_kpis_from_block(block: Any) -> dict[str, Any]:
    if not block or not isinstance(block, dict) or isinstance(block, list):
        return {}
    out: dict[str, Any] = {}
    for k, v in block.items():
        if str(k).startswith("__"):
            continue
        if k in ("extracted", "result", "results") and isinstance(v, dict) and not isinstance(v, list):
            out.update(extract_kpis_from_block(v))
            continue
        # Combo-id map: merge each block's KPIs; never keep the uuid as a KPI key.
        if k == "results_by_id" and isinstance(v, dict) and not isinstance(v, list):
            for block in v.values():
                if isinstance(block, dict) and not isinstance(block, list):
                    out.update(extract_kpis_from_block(block))
            continue
        if is_kpi_noise_key(str(k)):
            continue
        if isinstance(v, dict) and not isinstance(v, list) and (
            looks_like_combo_label(str(k)) or extract_kpis_from_block(v)
        ):
            nested = extract_kpis_from_block(v)
            if looks_like_combo_label(str(k)) and nested:
                out.update(nested)
                continue
        leaf = unwrap_kpi_leaf(v)
        if leaf is not None and not looks_like_combo_label(str(k)):
            out[str(k)] = leaf
    td = block.get("tableData") or block.get("tabledata")
    if td is not None and "tableData" not in out:
        out["tableData"] = td
    if out:
        return out
    nested = [
        (k, v)
        for k, v in block.items()
        if not (
            is_kpi_noise_key(str(k))
            and k not in ("extracted", "result", "results")
        )
        and isinstance(v, dict)
        and not isinstance(v, list)
    ]
    if len(nested) == 1:
        return extract_kpis_from_block(nested[0][1])
    return out


def status_from_kpi_maps(
    actual: dict[str, Any],
    expected: dict[str, Any],
    *,
    scrape_failed: bool = False,
) -> str:
    """Parity helper for stored-row pass/fail (persist_manual_run._status_from_kpis)."""
    if scrape_failed:
        return "fail"
    if not actual and not expected:
        return "pending"
    # One-sided extract (main without reference, or vice versa) stays pending.
    if not expected or not actual:
        return "pending"
    keys = set(actual) | set(expected)
    if not keys:
        return "pending"
    for k in keys:
        if str(k).startswith("__") or is_kpi_noise_key(str(k)):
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


def flatten_stored_side(side: Any) -> dict[str, Any]:
    """Flatten stored test_results actual/expected into KPI leaves (FE unwrapStoredValues)."""
    if not side or not isinstance(side, dict):
        return {}
    values = side.get("values")
    raw: dict[str, Any]
    if isinstance(values, dict) and not isinstance(values, list):
        raw = dict(values)
    else:
        raw = dict(side)
    # Prefer results_by_id / combo-label nests.
    if isinstance(raw.get("results_by_id"), dict) and not isinstance(raw.get("results_by_id"), list):
        flat = extract_kpis_from_block({"results_by_id": raw["results_by_id"]})
    else:
        flat = extract_kpis_from_block(raw)
    # Merge top-level scalars when values was partial.
    if isinstance(values, dict):
        for k, v in side.items():
            if k == "values" or is_kpi_noise_key(str(k)):
                continue
            if isinstance(v, (dict, list)):
                continue
            if str(k) not in flat:
                flat[str(k)] = v
    return {k: v for k, v in flat.items() if not is_kpi_noise_key(str(k))}


def extract_kpis_from_run(rr: Any) -> dict[str, Any] | None:
    """Port of extractKpisFromRun (ScenarioDetail.tsx L3281–3311)."""
    if not rr:
        return None
    candidates = [
        _dig(rr, "extracted", "result", "kpis"),
        _dig(rr, "extracted", "result", "extracted"),
        _dig(rr, "extracted", "result"),
        _dig(rr, "extracted", "kpis"),
        _dig(rr, "extracted", "extracted"),
        _dig(rr, "result", "extracted"),
        _dig(rr, "result"),
        _dig(rr, "extracted"),
        rr,
    ]
    for ex in candidates:
        if not ex or not isinstance(ex, dict) or isinstance(ex, list):
            continue
        kpis = ex.get("kpis")
        if isinstance(kpis, dict) and not isinstance(kpis, list):
            from_kpis = extract_kpis_from_block(kpis)
            if from_kpis:
                return from_kpis
        flat = extract_kpis_from_block(ex)
        if flat:
            return flat
        combo_keys = [
            k
            for k in ex.keys()
            if not str(k).startswith("__") and not is_kpi_noise_key(str(k))
        ]
        combo_blocks = [
            k
            for k in combo_keys
            if isinstance(ex.get(k), dict) and not isinstance(ex.get(k), list)
        ]
        if combo_blocks and len(combo_blocks) == len(combo_keys):
            merged: dict[str, Any] = {}
            for ck in combo_blocks:
                merged.update(extract_kpis_from_block(ex[ck]))
            if merged:
                return merged
    return None


def _dig(obj: Any, *keys: str) -> Any:
    cur = obj
    for k in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur
