"""extractKpisFromRun parity — port of ScenarioDetail.tsx helpers (Y5).

Golden fixtures generated from the real FE module via
``scripts/generate-kpi-extract-fixtures.mjs``.
"""

from __future__ import annotations

import json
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
        "logs",
        "timings",
        "on_screen_selection",
        # Reference-script diagnostics (Geography / crosstab) — not grid KPIs.
        "subtab",
        "metrics_check",
        "load_after_filters",
        # Warehouse / expected envelope — never KPI leaves (FE KPI_VALUE_NOISE).
        # Null `row` / `where_clause` used to survive flatten and make empty
        # expected look non-empty → status_from_kpi_maps returned pass.
        "row",
        "where_clause",
        "whereclause",
        "sql",
        "script",
        "missing_periods",
        # Nested playwright maps — never KPI rows (keep aligned with FE extract).
        "results_by_id",
        "diagnostics",
        "kpi_display",
        "locators",
        # Reference-match bookkeeping that is expected-only and must not fail
        # Runs Checks while configured KPIs / tables already match (FE Run Detail).
        "grain_selection",
        "kpis_read",
        "script_version",
        "next_combo_start",
        "details_read",
        "selected_physician",
        "screen_filter_labels",
        "defaults_used",
        "load_after_subtab",
        "grid",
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


_DATE_ONLY_RE = re.compile(r"^[\d\s/.\-]+$")

# Bookkeeping keys every template combo row carries (mstr-*-template.ts). A dict
# holding any of them is a combo ROW, never a KPI value.
COMBO_ROW_MARKERS = frozenset(
    {"requested_filters", "filter_verification", "filters_applied", "combo_id"}
)


def is_combo_row(v: Any) -> bool:
    return isinstance(v, dict) and any(m in v for m in COMBO_ROW_MARKERS)


def looks_like_combo_label(k: str) -> bool:
    """Filter-combination label used as a map key — never a KPI name.

    Keep IDENTICAL to FE ``looksLikeFilterLabelKpi`` (src/lib/kpi-values.ts); shared
    cases live in src/lib/combo-label-cases.json (parity-tested on both sides).
    """
    raw = str(k or "").strip()
    if not raw:
        return False
    if re.match(r"^combo[_ ]?\d+", raw, re.I) or re.match(r"^filter #\d+", raw, re.I):
        return True
    # Slash-joined filter labels with any spacing: "AA - East / Total",
    # "AA - East  / Total", "AA - East /Total/…", "Total/Total/Total/QTD/All/Total".
    # A slash with whitespace on either side, or 2+ slashes unless the key is date-only.
    if re.search(r"\s/|/\s", raw):
        return True
    if raw.count("/") >= 2 and not _DATE_ONLY_RE.match(raw):
        return True
    # Pipe-joined filter chips (reference_match), any spacing:
    # "Total | Total | All | Latest Week | Total", "Total|Total|All".
    if raw.count("|") >= 2:
        return True
    # Multi-segment filter path labels from trend scripts
    # (e.g. ": Total : Prostate : Xofigo : Total : YTD").
    if len(re.findall(r":\s*", raw)) >= 3:
        return True
    # Filter-matrix labels from playwright (e.g. "Area: AA - East Region: Total …").
    return bool(re.search(r":\s", raw) and re.search(r"(area|region|territory|time\s*bucket|filter)", raw, re.I))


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
    if is_combo_row(v):
        # A whole combo row is never one KPI's value (it leaked under label keys).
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
        # A label-keyed block, a "null"/"undefined" key (missing combo_id from
        # reference extracts) or any template combo row (whatever its key format)
        # contributes its KPIs, never itself as a dict-valued KPI leaf.
        combo_block = isinstance(v, dict) and (
            looks_like_combo_label(str(k))
            or str(k) in ("null", "undefined")
            or is_combo_row(v)
        )
        if isinstance(v, dict) and not isinstance(v, list) and (
            combo_block or extract_kpis_from_block(v)
        ):
            nested = extract_kpis_from_block(v)
            if nested and combo_block:
                out.update(nested)
                continue
        if combo_block:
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


_TREND_GRAINS = ("Weekly", "Monthly", "Quarterly")


def _trend_score(map: dict[str, Any], grain: str | None = None) -> float | None:
    """Read Trend check / bare grain score (0/1) from a flat KPI map."""
    if grain:
        for key in (f"Trend check {grain}", grain):
            if key in map and map[key] is not None and not isinstance(map[key], (dict, list)):
                try:
                    return float(str(map[key]).replace(",", ""))
                except ValueError:
                    return None
        return None
    if map.get("Trend check") is not None and not isinstance(map.get("Trend check"), (dict, list)):
        try:
            return float(str(map["Trend check"]).replace(",", ""))
        except ValueError:
            return None
    scores = [_trend_score(map, g) for g in _TREND_GRAINS]
    present = [s for s in scores if s is not None]
    if not present:
        return None
    if any(s == 0 for s in present):
        return 0.0
    if len(present) == len(_TREND_GRAINS) and all(s == 1 for s in present):
        return 1.0
    return None


def normalize_trend_error(value: Any) -> str | None:
    """Scripts often write Python sentinels (\"None\") instead of null — not a fail."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text or re.match(r"^(none|null|undefined|n/?a|nan)$", text, re.I):
        return None
    return text


def status_from_trend_maps(actual: dict[str, Any]) -> str | None:
    """Trend consecutive check — expected side is usually empty (source=none)."""
    if not actual:
        return None
    if actual.get("consecutive") is False or normalize_trend_error(actual.get("trend_error")):
        return "fail"
    if actual.get("consecutive") is True:
        return "pass"
    overall = _trend_score(actual)
    if overall == 1:
        return "pass"
    if overall == 0:
        return "fail"
    grain_scores = [_trend_score(actual, g) for g in _TREND_GRAINS]
    if any(s == 0 for s in grain_scores if s is not None):
        return "fail"
    if all(s == 1 for s in grain_scores):
        return "pass"
    # Partial grain scores or grains blob without a clear 0/1 → incomplete.
    if any(s is not None for s in grain_scores) or actual.get("grains"):
        return "pending"
    return None


def norm_kpi_key(k: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(k or "").lower())


def is_stored_table_value(v: Any) -> bool:
    """Parity with FE toStoredTableModel / isStoredTableValue (rows-shaped tables)."""
    if not isinstance(v, dict) or isinstance(v, list):
        return False
    rows = v.get("rows")
    if isinstance(rows, list):
        return True
    data = v.get("data")
    cols = v.get("columns")
    if isinstance(data, list) and isinstance(cols, list):
        return True
    return False


def configured_kpi_names(spec: Any) -> list[str]:
    """FE storedResultKpiNames / configuredKpiNames — tolerances win, then kpis[]."""
    if not isinstance(spec, dict):
        return []
    tols = spec.get("kpi_tolerances")
    if isinstance(tols, dict) and tols:
        return [
            str(k)
            for k in tols.keys()
            if k and not is_kpi_noise_key(str(k)) and not looks_like_combo_label(str(k))
        ]
    kpis = spec.get("kpis")
    if isinstance(kpis, list):
        return [
            str(k)
            for k in kpis
            if isinstance(k, str)
            and k
            and not is_kpi_noise_key(k)
            and not looks_like_combo_label(k)
        ]
    return []


def lookup_kpi_value(mapi: dict[str, Any], name: str) -> Any:
    """FE lookupStoredKpiValue — exact, normalized, then Count↔Row Count alias."""
    if not isinstance(mapi, dict) or not name:
        return None
    if name in mapi and mapi[name] is not None:
        return mapi[name]
    want = norm_kpi_key(name)
    for k, v in mapi.items():
        if norm_kpi_key(str(k)) == want and v is not None:
            return v
    if want == "count":
        row_counts = [
            k
            for k in mapi.keys()
            if norm_kpi_key(str(k)).startswith("rowcount") and mapi.get(k) is not None
        ]
        if len(row_counts) == 1:
            return mapi[row_counts[0]]
    return None


def _values_equal(a: Any, e: Any) -> bool | None:
    if a is None or e is None:
        return None
    if is_stored_table_value(a) or is_stored_table_value(e):
        if not (is_stored_table_value(a) and is_stored_table_value(e)):
            return False
        return json.dumps(a.get("rows"), sort_keys=True, default=str) == json.dumps(
            e.get("rows"), sort_keys=True, default=str
        )
    if str(a).strip() == str(e).strip():
        return True
    try:
        return float(str(a).replace(",", "")) == float(str(e).replace(",", ""))
    except ValueError:
        return False


# Trend evidence kept on stored values even though extract treats these as noise
# for KPI name lists (parity with FE attachTrendFields / TREND_KEEP).
TREND_KEEP_KEYS = (
    "grains",
    "periods",
    "missing",
    "unparsed_periods",
    "consecutive",
    "trend_error",
    "time_grain",
)


def status_from_kpi_maps(
    actual: dict[str, Any],
    expected: dict[str, Any],
    *,
    scrape_failed: bool = False,
    configured_names: list[str] | None = None,
) -> str:
    """Parity helper for stored-row pass/fail (persist_manual_run._status_from_kpis).

    When ``configured_names`` is set (from assertion_spec), only those KPIs are
    compared — matching FE Run Detail / deriveStoredResultStatus so Runs Checks
    do not fail on expected-only diagnostics (kpis_read, Refresh Date, …).
    """
    if scrape_failed:
        return "fail"
    trend = status_from_trend_maps(actual)
    if trend is not None and (not expected or trend != "pending"):
        # Trend checks don't need an expected warehouse side. Prefer a decisive
        # pass/fail from grain scores; keep pending only when grains are incomplete
        # AND there is no expected side to compare.
        if trend in ("pass", "fail"):
            return trend
        if not expected:
            return trend
    if not actual and not expected:
        return "pending"
    # One-sided extract (main without reference, or vice versa) stays pending.
    if not expected or not actual:
        return "pending"

    names = [n for n in (configured_names or []) if n]
    if names:
        pending = False
        compared = 0
        for name in names:
            if is_kpi_noise_key(str(name)) or looks_like_combo_label(str(name)):
                continue
            a = lookup_kpi_value(actual, name)
            e = lookup_kpi_value(expected, name)
            if a is None and e is None:
                continue
            eq = _values_equal(a, e)
            if eq is None:
                # Missing one side for a configured KPI → incomplete, not fail
                # (FE evalStoredKpiValue returns null → pending unless coerced).
                pending = True
                continue
            compared += 1
            if eq is False:
                return "fail"
        if compared == 0:
            return trend or "pending"
        return "pending" if pending else "pass"

    keys = set(actual) | set(expected)
    if not keys:
        return "pending"
    compared = 0
    for k in keys:
        if str(k).startswith("__") or is_kpi_noise_key(str(k)) or looks_like_combo_label(str(k)):
            continue
        a, e = actual.get(k), expected.get(k)
        if e is None:
            continue
        compared += 1
        if a is None:
            return "fail"
        eq = _values_equal(a, e)
        if eq is False:
            return "fail"
        if eq is None:
            return "fail"
    # Only phantom/null expected keys (filtered above) must not count as a pass.
    if compared == 0:
        return trend or "pending"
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
            if k == "values" or is_kpi_noise_key(str(k)) or looks_like_combo_label(str(k)):
                continue
            if v is None or isinstance(v, (dict, list)):
                continue
            if str(k) not in flat:
                flat[str(k)] = v
    # FE unwrapStoredValues keeps scalars / arrays / tables only — drop plain
    # diagnostic objects (grain_selection, defaults_used, …) even if extract
    # peeled them into nested dicts.
    out: dict[str, Any] = {}
    for k, v in flat.items():
        if v is None or is_kpi_noise_key(str(k)) or looks_like_combo_label(str(k)):
            continue
        if (
            isinstance(v, dict)
            and not isinstance(v, list)
            and not is_stored_table_value(v)
        ):
            if str(k) in TREND_KEEP_KEYS or str(k).startswith("Trend check"):
                out[str(k)] = v
            continue
        out[str(k)] = v
    # extract_kpis_from_block skips TREND_KEEP as noise — reattach like FE pickTrendView
    # so derive/persist see consecutive / trend_error the same way.
    out = attach_trend_fields(out, side, values if isinstance(values, dict) else None)
    te = normalize_trend_error(out.get("trend_error"))
    if te is None:
        out.pop("trend_error", None)
    else:
        out["trend_error"] = te
    grains = out.get("grains")
    if isinstance(grains, dict):
        cleaned_grains: dict[str, Any] = {}
        for gk, gv in grains.items():
            if not isinstance(gv, dict):
                cleaned_grains[str(gk)] = gv
                continue
            g = dict(gv)
            gte = normalize_trend_error(g.get("trend_error"))
            if gte is None:
                g.pop("trend_error", None)
            else:
                g["trend_error"] = gte
            cleaned_grains[str(gk)] = g
        out["grains"] = cleaned_grains
    return out


def attach_trend_fields(values: dict[str, Any], *sources: Any) -> dict[str, Any]:
    """Copy periods/grains/… that extract_kpis_from_block skips as noise."""
    out = dict(values or {})
    for src in sources:
        if not src or not isinstance(src, dict):
            continue
        maps: list[dict[str, Any]] = [src]
        for nest_key in ("values", "extracted", "result", "results", "kpis"):
            nest = src.get(nest_key)
            if isinstance(nest, dict) and not isinstance(nest, list):
                maps.append(nest)
        for m in maps:
            for k in TREND_KEEP_KEYS:
                if out.get(k) is None and m.get(k) is not None:
                    out[k] = m[k]
            for k, v in m.items():
                if str(k).startswith("Trend check") and out.get(k) is None and v is not None:
                    out[k] = v
    return out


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
    flat: dict[str, Any] | None = None
    for ex in candidates:
        if not ex or not isinstance(ex, dict) or isinstance(ex, list):
            continue
        kpis = ex.get("kpis")
        if isinstance(kpis, dict) and not isinstance(kpis, list):
            from_kpis = extract_kpis_from_block(kpis)
            if from_kpis:
                flat = from_kpis
                break
        block_flat = extract_kpis_from_block(ex)
        if block_flat:
            flat = block_flat
            break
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
                flat = merged
                break
    if flat is None:
        return None
    # Re-attach trend period lists so Latest result is not score-only PASS.
    return attach_trend_fields(flat, *candidates, rr)


def _dig(obj: Any, *keys: str) -> Any:
    cur = obj
    for k in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur
