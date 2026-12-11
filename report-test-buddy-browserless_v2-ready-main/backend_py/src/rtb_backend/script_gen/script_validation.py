"""Post-generate validation analysis (Deno script-validation.ts)."""

from __future__ import annotations

import json
import re
from typing import Any, Literal, TypedDict


class ValidationCheck(TypedDict):
    name: str
    pass_: bool
    detail: str


class ScriptExpectations(TypedDict, total=False):
    kind: str
    navSteps: list[str]
    timeGrain: str | None
    extract: Literal["kpi", "chart_table", "grid", "dates", "trend_periods"]
    kpiLabels: list[str]
    dateLabels: list[str]
    chartTitle: str
    gridTitle: str
    filterKeys: list[str]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def _as_obj(v: Any) -> dict[str, Any] | None:
    return v if isinstance(v, dict) else None


def pick_result_root(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    candidates = [
        (payload.get("extracted") or {}).get("result") if isinstance(payload.get("extracted"), dict) else None,
        payload.get("result"),
        payload.get("extracted"),
        payload,
    ]
    for c in candidates:
        o = _as_obj(c)
        if not o:
            continue
        if any(k in o for k in ("navigation", "filters_applied", "tableData", "grid", "results")):
            return o
    ext = payload.get("extracted")
    if isinstance(ext, dict):
        return _as_obj(ext.get("result")) or _as_obj(ext)
    return None


def first_combo_block(root: Any) -> dict[str, Any] | None:
    if not root:
        return None
    if not isinstance(root, dict):
        return None
    if any(
        k in root
        for k in (
            "filters_applied",
            "tableData",
            "grid",
            "grains",
        )
    ) or isinstance(root.get("periods"), list) or isinstance(root.get("consecutive"), bool):
        return root
    nested = _as_obj(root.get("results"))
    if nested:
        keys = [k for k in nested if not str(k).startswith("__") and k != "navigation"]
        if keys:
            first = _as_obj(nested[keys[0]])
            if first:
                return first
    return root


def build_expectations(
    *,
    scenario: dict[str, Any],
    kind: str | None = None,
    meta: dict[str, Any] | None = None,
    filter_keys: list[str] | None = None,
) -> ScriptExpectations:
    meta = meta or {}
    kind_s = str(kind or meta.get("generated_by") or "llm").replace("skill:", "")
    nav_steps = [str(x) for x in meta.get("nav_steps", [])] if isinstance(meta.get("nav_steps"), list) else []
    time_grain = meta.get("time_grain") or None
    chart_title = str(meta.get("chart_title") or "")
    grid_title = (
        (str(meta.get("grid_title") or "Geography Details"))
        if ("grid" in kind_s or kind_s == "geography_grid")
        else str(meta.get("grid_title") or "")
    )
    extract: ScriptExpectations["extract"] = "kpi"
    if "trend" in kind_s or kind_s == "trend_check":
        extract = "trend_periods"
    elif "chart" in kind_s or kind_s == "chart_show_data":
        extract = "chart_table"
    elif "grid" in kind_s or kind_s == "geography_grid":
        extract = "grid"
    elif "date" in kind_s or kind_s == "date_refresh":
        extract = "dates"
    date_labels = (
        [str(x) for x in meta["date_labels"]]
        if isinstance(meta.get("date_labels"), list)
        else []
    )
    kpi_labels = (
        [str(x) for x in meta["kpi_labels"]]
        if isinstance(meta.get("kpi_labels"), list)
        else []
    )
    return ScriptExpectations(
        kind=kind_s,
        navSteps=nav_steps,
        timeGrain=time_grain,
        extract=extract,
        chartTitle=chart_title,
        gridTitle=grid_title,
        filterKeys=filter_keys or [],
        kpiLabels=kpi_labels,
        dateLabels=date_labels,
    )


def analyze_script_run(payload: Any, expectations: ScriptExpectations) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    if (
        not payload
        or (isinstance(payload, dict) and payload.get("ok") is False)
        or (isinstance(payload, dict) and payload.get("error"))
    ):
        msg = ""
        if isinstance(payload, dict):
            msg = str(payload.get("message") or payload.get("error") or "Script run failed")
        else:
            msg = "Script run failed"
        checks.append({"name": "runtime", "pass": False, "detail": msg})
        return {
            "ok": False,
            "checks": checks,
            "summary": f"Runtime failure: {msg}",
            "repairHints": "Ensure login and report URL succeed before navigation.",
        }

    root = pick_result_root(payload) or {}
    block = first_combo_block(root) or root
    navigation = root.get("navigation") if isinstance(root.get("navigation"), list) else []
    if not navigation and isinstance(block.get("navigation"), list):
        navigation = block["navigation"]
    filters_applied = block.get("filters_applied") or root.get("filters_applied") or {}

    nav_steps = expectations.get("navSteps") or []
    if nav_steps:

        def nav_clicked(step: str) -> bool:
            want = _norm(step)
            for n in navigation:
                if not isinstance(n, dict):
                    continue
                st = _norm(str(n.get("step") or n.get("text") or ""))
                if st != want and want not in st and st not in want:
                    continue
                if n.get("clicked") is True or (not n.get("error") and (n.get("via") or n.get("clicked"))):
                    return True
            return False

        missing = [s for s in nav_steps if not nav_clicked(s)]
        tg = expectations.get("timeGrain")
        grain_ok = not tg or nav_clicked(str(tg)) or (
            isinstance(block.get("time_grain"), dict)
            and (block["time_grain"].get("clicked") or block["time_grain"].get("grain"))
        )
        if missing or not grain_ok:
            detail = "; ".join(
                x
                for x in (
                    f"Missing/failed tabs: {', '.join(missing)}" if missing else None,
                    f"Time grain not applied: {tg}" if tg and not grain_ok else None,
                    f"navDebug={json.dumps(navigation)[:400]}",
                )
                if x
            )
            checks.append({"name": "navigation", "pass": False, "detail": detail})
        else:
            tg_s = f" + {tg}" if tg else ""
            checks.append(
                {
                    "name": "navigation",
                    "pass": True,
                    "detail": f"Clicked {' → '.join(nav_steps)}{tg_s}",
                }
            )
    else:
        checks.append({"name": "navigation", "pass": True, "detail": "No nav steps required"})

    fkeys = expectations.get("filterKeys") or []
    if fkeys:

        def filter_ok(key: str) -> bool:
            entry = filters_applied.get(key) if isinstance(filters_applied, dict) else None
            if not entry or not isinstance(entry, dict):
                return False
            if entry.get("ok") is True or entry.get("clicked") is True:
                return True
            return not entry.get("error")

        bad = [k for k in fkeys if not filter_ok(k)]
        if bad:
            checks.append(
                {
                    "name": "filters",
                    "pass": False,
                    "detail": f"Failed filters: {', '.join(bad)}; applied={json.dumps(filters_applied)[:500]}",
                }
            )
        else:
            checks.append(
                {"name": "filters", "pass": True, "detail": f"Applied {', '.join(fkeys)}"}
            )
    else:
        checks.append({"name": "filters", "pass": True, "detail": "No filter keys required"})

    extract = expectations.get("extract") or "kpi"

    def has_kpis(b: dict[str, Any], labels: list[str]) -> bool:
        keys = labels or [
            k
            for k in b
            if not re.match(
                r"^(filters_applied|navigation|ok|error|via|url|extract_via|time_grain|chart_title|extract_debug)$",
                k,
                re.I,
            )
        ]
        hits = 0
        for k in keys:
            v = b.get(k)
            if v is None or isinstance(v, bool):
                continue
            if isinstance(v, (int, float)) and v == v:
                hits += 1
            elif isinstance(v, str) and re.match(r"^-?[\d,.]+%?$", v.strip()):
                hits += 1
        return hits >= min(1, len(keys) or 1)

    extract_pass = False
    extract_detail = ""
    if extract == "kpi":
        extract_pass = has_kpis(block, expectations.get("kpiLabels") or [])
        extract_detail = "KPI values present" if extract_pass else f"Missing KPI values; keys={list(block.keys())}"
    elif extract == "chart_table":
        td = block.get("tableData") or block.get(expectations.get("chartTitle") or "")
        extract_pass = bool(isinstance(td, dict) and td.get("rows"))
        extract_detail = "chart table" if extract_pass else "Missing chart tableData"
    elif extract == "grid":
        g = block.get("grid") or block.get("tableData")
        cols = (g or {}).get("columns") or (g or {}).get("headers") if isinstance(g, dict) else []
        rows = (g or {}).get("rows") or (g or {}).get("data") if isinstance(g, dict) else []
        extract_pass = bool(
            isinstance(cols, list)
            and len(cols) >= 2
            and isinstance(rows, list)
            and len(rows) >= 1
        )
        extract_detail = "Grid present" if extract_pass else "Missing grid extract"
    elif extract == "trend_periods":
        if isinstance(block.get("periods"), list) and len(block["periods"]) >= 2:
            extract_pass = True
        extract_detail = "trend periods" if extract_pass else "Missing trend periods"
    elif extract == "dates":
        labels = expectations.get("dateLabels") or expectations.get("kpiLabels") or []
        keys = labels or list(block.keys())
        extract_pass = any(isinstance(block.get(k), str) and block[k].strip() for k in keys)
        extract_detail = "date strings" if extract_pass else "Missing date strings"

    checks.append({"name": "extraction", "pass": extract_pass, "detail": extract_detail})
    ok = all(c.get("pass") for c in checks)
    failed = [c for c in checks if not c.get("pass")]
    repair = ""
    if not ok:
        repair = "\n".join(
            ["VALIDATION FAILED — fix the Playwright script using these findings:"]
            + [f"- [{c['name']}] {c['detail']}" for c in failed]
        )
    return {
        "ok": ok,
        "checks": checks,
        "summary": (
            "Navigation, filters, and extraction all passed"
            if ok
            else f"Failed: {', '.join(c['name'] for c in failed)}"
        ),
        "repairHints": repair,
    }


REPAIR_SCRIPT_EXCERPT_CHARS = 16_000


def excerpt_script_for_repair(code: str, max_chars: int = REPAIR_SCRIPT_EXCERPT_CHARS) -> dict[str, Any]:
    original = code or ""
    if len(original) <= max_chars:
        return {"text": original, "truncated": False, "original_bytes": len(original)}
    marker = f"\n\n/* … truncated {len(original) - max_chars} chars … */\n\n"
    budget = max(1000, max_chars - len(marker))
    head = budget // 2
    tail = budget - head
    return {
        "text": f"{original[:head]}{marker}{original[-tail:]}",
        "truncated": True,
        "original_bytes": len(original),
    }


def format_validation_for_agent(report: dict[str, Any], previous_code: str) -> str:
    excerpt = excerpt_script_for_repair(previous_code)
    intro = (
        f"Previous script excerpt ({excerpt['original_bytes']} chars; head+tail only — return the COMPLETE fixed script):"
        if excerpt["truncated"]
        else "Previous script (fix this — do not ignore NAV_STEPS / extract path):"
    )
    return "\n".join(
        [
            str(report.get("repairHints") or ""),
            "",
            intro,
            "```javascript",
            excerpt["text"],
            "```",
            "",
            "Return ONLY the corrected complete Playwright script as JSON:",
            '{ "playwright_code": "export default async ({ page }) => { ... }" }',
        ]
    )