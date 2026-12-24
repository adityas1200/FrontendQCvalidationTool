"""Line-for-line port of Deno agent-orchestrate warehouse SQL behaviour.

Sources (Deno, supabase/functions/):
  - agent-orchestrate/index.ts:952-973    buildWhere
  - agent-orchestrate/index.ts:2277-2321  where/pairs → run-warehouse-sql call
  - agent-orchestrate/index.ts:2333-2374  SQL columns/scalar → expected per KPI label
  - agent-orchestrate/index.ts:458-485    toNum / isNumericScalar / preserveScalar /
                                          isIdentifierKpi / preserveConfiguredScalar
  - agent-orchestrate/index.ts:558-572    DATE_VALUE_RE / looksLikeDateValue
  - agent-orchestrate/index.ts:630,644-660 STRUCTURED_KPI_KEYS / isStructuredVal
  - agent-orchestrate/index.ts:1483-1527  comparison KPI labels + kpi aliases
  - _shared/table-compare.ts:47-61,77-111 parseCell / toTableModel
  - _shared/brand-extraction.ts:5-26,76-121 isNoise / unwrap / findNamed /
                                          lookupConfiguredKpiValue

Behaviour is intentionally identical to Deno, including:
  - only "Total" is skipped in the WHERE clause ("All" IS emitted);
  - when no column matches a KPI, a single SQL scalar is copied to it — for every
    such KPI, however many KPIs are compared.
See docs/PROPOSED_FOR_MAYANK.md for proposed changes to both.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from rtb_backend.warehouse.sql_filter import qualify_column

# JS `undefined` (distinct from JS `null` == Python None).
MISSING: Any = object()


# --- small JS-semantics helpers ---------------------------------------------------


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


def _js_string(v: Any) -> str:
    """JS String(v) for the scalar shapes we see in SQL rows / scraped values."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if _is_number(v):
        f = float(v)
        if math.isfinite(f) and f == int(f):
            return str(int(f))
        return repr(f)  # JS String(1.5) == "1.5" (also for Decimal("1.50"))
    return str(v)


def _num_out(f: float) -> int | float:
    """JS numbers serialize 295.0 as 295 — keep that in stored JSON."""
    return int(f) if math.isfinite(f) and f == int(f) and abs(f) < 2**53 else f


def norm_kpi_key(k: Any) -> str:
    """index.ts normKpiKey / brand-extraction normalize / findCol norm."""
    return re.sub(r"[^a-z0-9]", "", str(k or "").lower())


# --- index.ts:952-973 buildWhere ----------------------------------------------------


def build_where(
    filters: Mapping[str, Any] | None,
    key_map: Sequence[Mapping[str, Any]] | None,
) -> dict[str, Any]:
    """Deno buildWhere(combo.filters, keyMap) — called WITHOUT sqlText (index.ts:2278),
    so firstAlias is null and columns are only double-quoted, not alias-qualified."""
    mapping: dict[Any, Any] = {}
    for k in key_map or []:
        mapping[k.get("fe_label")] = k.get("be_column")  # Map(): last entry wins
    parts: list[str] = []
    pairs: list[dict[str, str]] = []
    missing: list[str] = []

    def esc(s: str) -> str:  # index.ts:961 — String(s).replace(/'/g, "''")
        return str(s).replace("'", "''")

    for fe, v in (filters or {}).items():
        val = "" if v is None else _js_string(v)  # String(v ?? "")
        # index.ts:965-966: "Total" is a UI-only sentinel — skipped in SQL WHERE.
        if val.strip().lower() == "total":
            continue
        be = mapping.get(fe)
        if not be:
            missing.append(fe)
            continue
        parts.append(f"{qualify_column(be, None)} = '{esc(val)}'")
        pairs.append({"be": be, "value": val})
    return {"where": " AND ".join(parts), "pairs": pairs, "missing": missing}


# --- index.ts:458-485 scalars ---------------------------------------------------------

_NUMERIC_SCALAR_RE = re.compile(r"^\s*[-+]?[$€£]?\s*\d[\d,\s]*(?:\.\d+)?\s*%?\s*$")
_IDENTIFIER_KPI_RE = re.compile(
    r"\b(phone|telephone|mobile|zip|zipcode|zip code|postal|postal code)\b", re.IGNORECASE
)
_PARSE_FLOAT_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)")


def to_num(v: Any) -> int | float | None:
    if v is None or v is MISSING:
        return None
    if _is_number(v):
        f = float(v)
        return _num_out(f) if math.isfinite(f) else None
    s = re.sub(r"[^0-9.\-]", "", _js_string(v))
    m = _PARSE_FLOAT_RE.match(s)  # JS parseFloat: longest valid leading prefix
    if not m:
        return None
    f = float(m.group(0))
    return _num_out(f) if math.isfinite(f) else None


def is_numeric_scalar(v: Any) -> bool:
    if _is_number(v):
        return math.isfinite(float(v))
    if not isinstance(v, str):
        return False
    return bool(_NUMERIC_SCALAR_RE.match(v))


def preserve_scalar(v: Any) -> Any:
    if v is None or v is MISSING or isinstance(v, (dict, list)):
        return v
    if isinstance(v, str) and not is_numeric_scalar(v):
        return v.strip()
    return to_num(v)


def is_identifier_kpi(label: str) -> bool:
    return bool(_IDENTIFIER_KPI_RE.search(label))


def preserve_configured_scalar(v: Any, label: str) -> Any:
    if v is None or v is MISSING or isinstance(v, (dict, list)):
        return v
    if is_identifier_kpi(label):
        return _js_string(v).strip()
    return preserve_scalar(v)


# --- index.ts:558-572 dates -----------------------------------------------------------

DATE_VALUE_RE = re.compile(
    "|".join(
        [
            r"\d{1,2}\s*[\/.\-]\s*\d{1,2}\s*[\/.\-]\s*\d{2,4}",  # 6/30/2026
            r"[A-Za-z]{3,9}\.?\s+\d{1,2}\s*[-,]?\s*\d{2,4}",  # Sep 11 - 2026
            r"\d{1,2}\s+[A-Za-z]{3,9}\.?\s*[-,]?\s*\d{2,4}",  # 30 Jun 2026
            r"\d{4}-\d{2}-\d{2}",  # 2026-09-11
        ]
    ),
    re.IGNORECASE,
)


def looks_like_date_value(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    s = v.strip()
    if not s:
        return False
    return bool(DATE_VALUE_RE.search(s))


# --- table-compare.ts:47-61 parseCell, 77-111 toTableModel --------------------------


def parse_cell(v: Any) -> float | None:
    if v is None:
        return None
    if _is_number(v):
        f = float(v)
        return f if math.isfinite(f) else None
    s = _js_string(v).strip()
    if not s or s in ("-", "--", "N/A") or s.lower() == "null":
        return None
    neg = False
    if re.fullmatch(r"\(.*\)", s):
        neg = True
        s = s[1:-1]
    s = re.sub(r"[,\s$%]", "", s)
    if s.startswith("-"):
        neg = True
        s = s[1:]
    if not re.fullmatch(r"\d*\.?\d+", s):
        return None
    n = float(s)
    if not math.isfinite(n):
        return None
    return -n if neg else n


def to_table_model(v: Any) -> dict[str, Any] | None:
    if v is None or not isinstance(v, (dict, list)):
        return None
    if isinstance(v, dict):
        nested = next(
            (
                v.get(k)
                for k in ("data", "grid", "graph", "table", "tableData", "dataset")
                if isinstance(v.get(k), (dict, list))
            ),
            None,
        )
        if nested is not None and nested is not v:
            inner = to_table_model(nested)
            if inner:
                return inner
        rows = v.get("rows")
        if isinstance(rows, list):
            if isinstance(v.get("columns"), list):
                cols = ["" if c is None else _js_string(c) for c in v["columns"]]
            elif isinstance(v.get("headers"), list):
                cols = ["" if c is None else _js_string(c) for c in v["headers"]]
            else:
                cols = None
            if rows and isinstance(rows[0], dict):
                keys: list[str] = []
                for r in rows:
                    for k in (r or {}).keys():
                        if k not in keys:
                            keys.append(k)
                return {
                    "columns": keys,
                    "rows": [
                        [("" if (r or {}).get(k) is None else (r or {}).get(k)) for k in keys]
                        for r in rows
                    ],
                }
            if rows and isinstance(rows[0], list):
                return {
                    "columns": cols
                    if cols is not None
                    else [f"Col {i + 1}" for i in range(len(rows[0]))],
                    "rows": rows,
                }
        return None
    # list
    if not v:
        return None
    if isinstance(v[0], list):
        headerish = all(isinstance(c, str) and parse_cell(c) is None for c in v[0])
        if headerish and len(v) > 1:
            return {"columns": [_js_string(c) for c in v[0]], "rows": v[1:]}
        return {"columns": [f"Col {i + 1}" for i in range(len(v[0]))], "rows": v}
    return None


# --- index.ts:630, 644-660 isStructuredVal ------------------------------------------

STRUCTURED_KPI_KEYS = frozenset(
    {"grid", "graph", "data", "table", "tabledata", "series", "chart", "rows", "heatmap", "viz", "dataset"}
)


def is_structured_val(v: Any) -> bool:
    if v is None or v is MISSING or isinstance(v, bool):
        return False
    if to_table_model(v):
        return True
    if isinstance(v, list):
        return len(v) > 0
    if not isinstance(v, dict):
        return False
    for k, nested in v.items():
        if norm_kpi_key(k) not in STRUCTURED_KPI_KEYS:
            continue
        if isinstance(nested, list):
            if len(nested) > 0:
                return True
            continue
        if not isinstance(nested, dict):
            continue
        if any(
            (len(value) > 0) if isinstance(value, list) else isinstance(value, dict)
            for value in nested.values()
        ):
            return True
    return False


# --- brand-extraction.ts: isNoise / unwrap / findNamed / lookupConfiguredKpiValue ----

_METADATA = frozenset(
    {
        "ok", "error", "message", "filtersapplied", "navigation", "debug",
        "screenshot", "screenshoturl", "url", "title", "note", "jobid", "comboid",
        "requestedfilters", "filterverification", "execution", "executionstatus",
    }
)
_NOISE_SUFFIX_RE = re.compile(
    r"(?:_|\s)(debug|navigation|grid_ready|show_data|show_data_error|filters_applied)$",
    re.IGNORECASE,
)


def _is_noise(key: str) -> bool:
    return key.startswith("__") or norm_kpi_key(key) in _METADATA or bool(
        _NOISE_SUFFIX_RE.search(key)
    )


def _unwrap(value: Any) -> Any:
    while isinstance(value, dict) and "value" in value:
        value = value["value"]
    return value


def _js_json(v: Any) -> str:
    return json.dumps(v, separators=(",", ":"), default=str, ensure_ascii=False)


def find_named(node: Any, name: str, depth: int = 0) -> Any:
    if not isinstance(node, dict) or depth > 8:
        return MISSING
    target = norm_kpi_key(name)
    key = next((k for k in node.keys() if norm_kpi_key(k) == target), None)
    if key is not None:
        return _unwrap(node[key])
    if target == "count":
        row_counts = [k for k in node.keys() if norm_kpi_key(k).startswith("rowcount")]
        if len(row_counts) == 1:
            return _unwrap(node[row_counts[0]])
    matches: list[Any] = []
    for k, value in node.items():
        if _is_noise(k) or norm_kpi_key(k) in ("rows", "data", "series", "headers"):
            continue
        found = find_named(value, name, depth + 1)
        if found is not MISSING:
            matches.append(found)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1 and all(_js_json(m) == _js_json(matches[0]) for m in matches):
        return matches[0]
    return MISSING


def lookup_configured_kpi_value(
    values: Mapping[str, Any] | None, name: str, aliases: Mapping[str, str] | None
) -> Any:
    alias = (aliases or {}).get(name)
    if alias:
        found = find_named(values, alias)
        if found is not MISSING:
            return found
    return find_named(values, name)


# Python-only (not in Deno): a configured name like "Segment Summary Graph" may be
# emitted by the script as "Segment Summary". Strip ONE trailing suffix and accept
# the result only when exactly one top-level key matches. No other fuzzy matching.
_KPI_LABEL_SUFFIX_RE = re.compile(
    r"\s*(?:grid\s*data|grid|graph|table)\s*$", re.IGNORECASE
)
KPI_NOT_FOUND = "kpi_not_found"
KPI_EMPTY_OR_NOT_FOUND = "kpi_empty_or_not_found"
_KPI_KEYS_CAP = 20


def kpi_suffix_candidate(values: Mapping[str, Any] | None, name: str) -> str | None:
    """Top-level key matching ``name`` minus ONE trailing Grid Data/Grid/Graph/Table, iff unique."""
    if not isinstance(values, Mapping) or not name:
        return None
    stripped = _KPI_LABEL_SUFFIX_RE.sub("", str(name))
    if stripped == str(name) or not norm_kpi_key(stripped):
        return None
    want = norm_kpi_key(stripped)
    hits = [
        k
        for k in values.keys()
        if isinstance(k, str) and not _is_noise(k) and norm_kpi_key(k) == want
    ]
    return hits[0] if len(hits) == 1 else None


def resolve_configured_kpi(
    values: Mapping[str, Any] | None, name: str, aliases: Mapping[str, str] | None
) -> tuple[Any, str | None]:
    """(value, suffix_key). Exact/alias lookup first (unchanged behaviour); the
    suffix rule runs only when that misses. ``suffix_key`` is set only when the
    suffix rule produced the match. Returns (MISSING, None) when not found."""
    found = lookup_configured_kpi_value(values, name, aliases)
    if found is not MISSING:
        return found, None
    key = kpi_suffix_candidate(values, name)
    if key is None:
        return MISSING, None
    return _unwrap(values[key]), key  # type: ignore[index]


def kpi_returned_keys(values: Mapping[str, Any] | None) -> list[str]:
    """Key names only (never values), noise removed, capped for error messages."""
    if not isinstance(values, Mapping):
        return []
    keys = [str(k) for k in values.keys() if isinstance(k, str) and not _is_noise(k)]
    return keys[:_KPI_KEYS_CAP]


def kpi_not_found_error(missing: Sequence[str], keys: Sequence[str], *, side: str) -> str:
    """``kpi_not_found: configured 'X', 'Y'; <side> returned keys [a, b]``."""
    return _kpi_error(KPI_NOT_FOUND, missing, keys, side=side)


def kpi_empty_error(empty: Sequence[str], keys: Sequence[str], *, side: str) -> str:
    """``kpi_empty_or_not_found: configured 'X'; <side> returned keys [a, b]`` —
    the configured KPI resolved to null (or blank) with no other error on that side."""
    return _kpi_error(KPI_EMPTY_OR_NOT_FOUND, empty, keys, side=side)


def _kpi_error(code: str, labels: Sequence[str], keys: Sequence[str], *, side: str) -> str:
    names = ", ".join(f"'{m}'" for m in labels)
    shown = list(keys)[:_KPI_KEYS_CAP]
    return f"{code}: configured {names}; {side} returned keys [{', '.join(shown)}]"


# --- index.ts:1483-1527 comparison KPI labels / aliases ------------------------------


def report_kpi_labels(kpi_config: Any) -> list[str]:
    """index.ts:1390-1393."""
    if isinstance(kpi_config, list):
        return [x for x in kpi_config if isinstance(x, str)]
    if isinstance(kpi_config, dict):
        return list(kpi_config.keys())
    return []


def comparison_kpi_selection(
    assertion_spec: Any, report_labels: Sequence[str]
) -> tuple[list[str], str]:
    """Return comparison labels plus their configuration source.

    ``report_fallback`` is deliberately distinguishable from scenario-owned labels:
    only report fallback may later exclude KPIs that no successful script row exposes.
    """
    spec = assertion_spec if isinstance(assertion_spec, dict) else {}
    kpis = spec.get("kpis")
    if isinstance(kpis, list):
        configured = []
        for x in kpis:
            if isinstance(x, str):
                lbl = x
            elif isinstance(x, dict):
                lbl = x.get("label") or x.get("name") or ""
            else:
                lbl = ""
            if isinstance(lbl, str) and lbl.strip():
                configured.append(lbl)
    elif isinstance(kpis, dict):
        configured = list(kpis.keys())
    else:
        configured = []
    tol = spec.get("kpi_tolerances")
    tolerance_kpis = list(tol.keys()) if isinstance(tol, dict) else []
    source = "scenario" if tolerance_kpis or configured else "report_fallback"
    preferred = tolerance_kpis or configured or list(report_labels)
    out: list[str] = []
    for label in preferred:
        s = _js_string(label).strip() if label is not None else ""
        if s and not s.startswith("__") and s not in out:
            out.append(s)
    return out, source


def comparison_kpi_labels(assertion_spec: Any, report_labels: Sequence[str]) -> list[str]:
    """Compatibility wrapper for callers that do not need scope-source metadata."""
    return comparison_kpi_selection(assertion_spec, report_labels)[0]


def kpi_aliases(assertion_spec: Any) -> dict[str, str]:
    spec = assertion_spec if isinstance(assertion_spec, dict) else {}
    a = spec.get("kpi_aliases")
    return a if isinstance(a, dict) else {}


# --- index.ts:2333-2374 SQL → expected per KPI label ---------------------------------


def project_actual_for_comparison(
    *,
    comparison_labels: Sequence[str],
    scraped: Mapping[str, Any],
    aliases: Mapping[str, str] | None,
    missing_out: list[str] | None = None,
) -> dict[str, Any]:
    """Port Deno agent-orchestrate actualMap projection (index.ts:2377–2677).

    Python-only: a configured label that misses exact/alias lookup may resolve via
    ``resolve_configured_kpi``'s single-candidate suffix rule. Configured labels that
    still cannot be found are appended to ``missing_out`` (when given).

    ``pickComboKpis`` may retain incidental scraped values. Deno never persists those
    directly for a configured case: it creates a fresh ``actualMap`` by iterating
    ``comparisonKpiLabels``. When no labels are configured it falls back to the raw
    scraped keys, so retain that exact fallback rather than adding Python-only filtering.

    Trend scripts also attach ``grains`` / ``periods`` / ``Trend check *`` on the combo
    row. Those must survive projection so Latest result can show period labels — not
    only bare Weekly/Monthly/Quarterly scores.
    """
    from rtb_backend.browserless.kpis import TREND_KEEP_KEYS

    labels = list(comparison_labels) if comparison_labels else list(scraped.keys())
    actual: dict[str, Any] = {}
    for label in labels:
        raw, _ = resolve_configured_kpi(scraped, label, aliases)
        if raw is MISSING:
            # JS lookupConfiguredKpiValue -> undefined; Deno toNum(undefined) -> null.
            actual[label] = None
            if missing_out is not None and comparison_labels:
                missing_out.append(label)
        elif is_structured_val(raw):
            actual[label] = raw
        elif is_identifier_kpi(label):
            actual[label] = _js_string(raw).strip()
        elif looks_like_date_value(raw):
            actual[label] = _js_string(raw).strip()
        elif isinstance(raw, str) and not is_numeric_scalar(raw):
            actual[label] = raw.strip()
        else:
            actual[label] = to_num(raw)
    for key in TREND_KEEP_KEYS:
        if key not in actual and scraped.get(key) is not None:
            actual[key] = scraped[key]
    for key, val in scraped.items():
        if str(key).startswith("Trend check") and key not in actual and val is not None:
            actual[key] = val
    return actual


def project_expected_for_comparison(
    *,
    comparison_labels: Sequence[str],
    expected: Mapping[str, Any],
    aliases: Mapping[str, str] | None,
    missing_out: list[str] | None = None,
) -> dict[str, Any]:
    """Python-only (reference_match): project the EXPECTED side onto the configured
    KPI labels exactly like ``project_actual_for_comparison`` projects actual.

    Only configured labels (plus trend keys) are stored, so script bookkeeping such
    as ``next_combo_start``, ``browser`` or ``timings`` never lands in
    ``expected.values``. Labels resolve via alias / exact / single-candidate suffix
    rule; unresolved labels are stored as ``None`` and appended to ``missing_out``.
    No configured labels → the raw map is returned unchanged (Deno parity: Deno
    stores the reference side under raw keys).
    """
    if not comparison_labels:
        return dict(expected or {})
    return project_actual_for_comparison(
        comparison_labels=comparison_labels,
        scraped=expected or {},
        aliases=aliases,
        missing_out=missing_out,
    )


def map_sql_to_expected(
    *,
    comparison_labels: Sequence[str],
    scraped: Mapping[str, Any],
    aliases: Mapping[str, str] | None,
    columns: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
    scalar: Any,
    missing_out: list[str] | None = None,
) -> dict[str, Any]:
    """``missing_out`` (Python-only) collects configured labels with no matching SQL
    column and no scalar — not labels whose column exists but returned zero rows."""
    expected: dict[str, Any] = {}
    col_norms = [(c, norm_kpi_key(c)) for c in columns]

    def find_col(lbl: str) -> str | None:
        n = norm_kpi_key(lbl)
        if not n:
            return None
        for c, cn in col_norms:
            if cn == n:
                return c
        for c, cn in col_norms:
            if cn.startswith(n) or n.startswith(cn):
                return c
        return None

    warehouse_labels = list(comparison_labels) if comparison_labels else list(scraped.keys())
    structured_label = (
        warehouse_labels[0]
        if len(warehouse_labels) == 1
        and is_structured_val(lookup_configured_kpi_value(scraped, warehouse_labels[0], aliases))
        else None
    )
    if structured_label is not None and rows and columns:
        expected[structured_label] = {
            "columns": list(columns),
            "rows": [[(row or {}).get(c) for c in columns] for row in rows],
        }

    def _shape(raw: Any, lbl: str) -> Any:
        return raw.strip() if looks_like_date_value(raw) else preserve_configured_scalar(raw, lbl)

    for lbl in warehouse_labels:
        if lbl == structured_label:
            continue
        col = find_col(lbl)
        if col and rows and rows[0] is not None:
            raw = rows[0].get(col, MISSING)
            shaped = _shape(raw, lbl)
            if shaped is not MISSING:  # JS undefined → key dropped by JSON
                expected[lbl] = shaped
        elif scalar is not None:
            expected[lbl] = _shape(scalar, lbl)
        else:
            expected[lbl] = None
            if missing_out is not None and comparison_labels and col is None and columns:
                missing_out.append(lbl)
    return expected
