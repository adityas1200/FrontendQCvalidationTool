from __future__ import annotations

import re
from typing import Any, Literal

from rtb_backend.script_gen.templates._json_lit import json_lit, json_lit_indented_array
from rtb_backend.script_gen.templates.generated.grid_skeleton import (
    MARK_COLS,
    MARK_GRAIN,
    MARK_GRID_TITLE,
    MARK_KPI_LABEL,
    MARK_NAV,
    MARK_URL,
    SKELETON as GRID_SKELETON,
)
from rtb_backend.script_gen.templates.nav_parse import parse_nav_steps_from_scenario, parse_viz_title_from_scenario, scenario_text_blob

DEFAULT_GEOGRAPHY_COLUMNS = [
    "Area",
    "Employee Name",
    "NBRx Total",
    "NRx Total",
    "TRx Total",
    "Blink TRx",
    "NBRx New Writers",
    "Total Writers",
    "Total Calls",
    "Total HCP Calls",
    "F2F HCP Calls",
    "Virtual HCP Calls",
    "Reach (%)",
    "NBRx Breadth (%)",
    "NBRx Depth",
    "Calls to Target (%)",
    "Calls/Day HCP",
    "Frequency",
    "Speaker Programs Attended",
]

GRID_COLUMN_PRESETS: dict[str, list[str]] = {
    "geography details": DEFAULT_GEOGRAPHY_COLUMNS,
    "geography comparison": DEFAULT_GEOGRAPHY_COLUMNS,
    "performance trend": DEFAULT_GEOGRAPHY_COLUMNS,
}

GEO_LIKE_RE = re.compile(r"\b(geography|geo|territory|performance\s*trend)\b", re.I)

GRID_NOISE = {
    "extract_via",
    "grid",
    "show_data",
    "showdata",
    "tabledata",
    "table_data",
    "filters_applied",
    "navigation",
    "ok",
    "error",
    "via",
    "metric",
    "time_bucket",
}


def preset_columns_for_grid(grid_title: str) -> list[str]:
    t = str(grid_title or "").lower().replace("  ", " ").strip()
    if not t:
        return []
    for key, cols in GRID_COLUMN_PRESETS.items():
        if t == key or key in t:
            return cols
    if GEO_LIKE_RE.search(t):
        return DEFAULT_GEOGRAPHY_COLUMNS
    return []


def scenario_blob(scenario: Any) -> str:
    return scenario_text_blob(scenario)


def is_grid_scenario(scenario: Any, existing_script: Any | None = None) -> bool:
    if str((scenario or {}).get("type", "")).lower() == "trend":
        return False
    blob = scenario_blob(scenario).lower()
    if re.search(r"\bgeography details\b", blob) and re.search(r"\bgrid\b", blob):
        return True
    if re.search(r"\bperformance\s*trends?\s*grid\b", blob) or (
        re.search(r"\bperformance\s*trend\b", blob) and re.search(r"\bgrid\b", blob)
    ):
        return True
    if re.search(r"\b(grid data|crosstab|xtab grid|on-page grid|all grid columns|grid rows)\b", blob):
        return True
    if (
        re.search(r"\bgrid\b", blob)
        and re.search(r"\b(employee name|area\b|columns?:)\b", blob)
        and not re.search(r"\boverview\b", blob)
    ):
        return True
    if re.search(r"\bgrid\b", blob) and re.search(r"\brecord\s*count\b", blob):
        return True
    if re.search(r"\bgrid\b", blob) and re.search(r"\brow\s*count\b", blob):
        return True
    if re.search(r"\bsub\s*tabs?\b", blob) and re.search(r"\bgrid\b", blob):
        return True
    code = str(
        (existing_script or {}).get("playwright_code")
        or ((existing_script or {}).get("assertion_spec") or {}).get("__reference_playwright_code")
        or ""
    )
    return bool(
        re.search(r"extractOnPageGrid|row\.grid\s*=", code)
        and re.search(r"Geography Details|Employee Name|Performance Trend", code)
    )


def parse_grid_title(scenario: Any) -> str:
    return parse_viz_title_from_scenario(scenario, "grid")


def parse_grid_nav_steps(scenario: Any) -> list[str]:
    return parse_nav_steps_from_scenario(scenario, allow_geography=True)


def parse_grid_time_grain(
    scenario: Any, target: Literal["main", "reference"] = "main"
) -> str | None:
    blob = scenario_blob(scenario).lower().replace("quaterly", "quarterly")
    if not re.search(r"performance\s*trends?", blob):
        return None
    if not re.search(r"\b(weekly|monthly|quarterly)\b", blob):
        return None

    def canon(g: str | None) -> str | None:
        v = str(g or "").lower()
        if v == "weekly":
            return "Weekly"
        if v == "quarterly":
            return "Quarterly"
        if v == "monthly":
            return "Monthly"
        return None

    toggles = [
        m.group(1) for m in re.finditer(r"\b(?:for\s+|on\s+)?(weekly|monthly|quarterly)\s+toggle\b", blob)
    ]
    if toggles:
        return canon(toggles[-1] if target == "reference" else toggles[0])
    all_grains = re.findall(r"\b(weekly|monthly|quarterly)\b", blob)
    return canon(all_grains[-1] if target == "reference" else (all_grains[0] if all_grains else None))


def parse_grid_columns(
    scenario: Any, existing_script: Any | None = None, grid_title: str | None = None
) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def add(raw: Any) -> None:
        s = raw.strip() if isinstance(raw, str) else str(raw.get("label") or raw.get("name") or raw.get("kpi") or "").strip()
        if not s or len(s) > 80:
            return
        key = s.lower().replace(" ", "_")
        if key in GRID_NOISE:
            return
        if re.match(r"^(performance\s*trends?\s*grid|overall performance|geography details)$", s, re.I):
            return
        lk = s.lower()
        if lk in seen:
            return
        seen.add(lk)
        out.append(s)

    desc = str((scenario or {}).get("description", ""))
    for line in re.split(r"\r?\n", desc):
        t = re.sub(r"^[-*•\d.)\s]+", "", line).strip()
        if (
            t
            and len(t) <= 60
            and re.search(
                r"nbrx|nrx|trx|writers|calls|reach|frequency|breadth|depth|speaker|employee|area|blink",
                t,
                re.I,
            )
        ):
            add(t)
    spec = (existing_script or {}).get("assertion_spec") if isinstance(existing_script, dict) else None
    if isinstance(spec, dict) and isinstance(spec.get("kpis"), list):
        for k in spec["kpis"]:
            add(k)
    reports = (scenario or {}).get("reports") if isinstance(scenario, dict) else None
    cfg = reports.get("kpi_config") if isinstance(reports, dict) else None
    if isinstance(cfg, list):
        for k in cfg:
            add(k)
    elif isinstance(cfg, dict):
        if isinstance(cfg.get("kpis"), list):
            for k in cfg["kpis"]:
                add(k)
        elif isinstance(cfg.get("labels"), list):
            for k in cfg["labels"]:
                add(k)
        else:
            for k in cfg:
                add(k)
    if len(out) < 8:
        title = str(grid_title or parse_viz_title_from_scenario(scenario, "grid") or "")
        for c in preset_columns_for_grid(title):
            add(c)
    return out


def is_record_count_scenario(scenario: Any) -> bool:
    blob = scenario_blob(scenario).lower()
    asks = bool(
        re.search(r"\b(record|row|rows)\s*count\b", blob)
        or re.search(r"\bcount\s+(?:the\s+)?(?:record|row|rows)s?\b", blob)
    )
    return asks and bool(re.search(r"\b(show\s*data|sub[-\s]?tab|tab|grid|table)\b", blob))


def parse_sub_tabs(scenario: Any) -> list[str]:
    desc = "\n".join(
        s
        for s in [
            str((scenario or {}).get("title", "")).strip(),
            str((scenario or {}).get("description", "")).strip(),
        ]
        if s
    )
    tabs: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r"[''‘’\"\"“”]([^''‘’\"\"“”]{3,80})[''‘’\"\"“”]", desc):
        t = m.group(1).strip()
        if not t or t.lower() in seen:
            continue
        if re.search(r"prod|pre-prod|reference|main|url", t, re.I):
            continue
        seen.add(t.lower())
        tabs.append(t)
    return tabs


def assemble_grid_script(opts: dict[str, Any]) -> str:
    report_url = str(opts.get("reportUrl") or "").strip()
    grid_title = str(opts.get("gridTitle") or "").strip() or "Grid"
    nav_steps = [s for s in (opts.get("navSteps") or []) if isinstance(s, str) and s.strip()]
    expected = [s for s in (opts.get("expectedColumns") or []) if isinstance(s, str) and s.strip()]
    time_grain = str(opts.get("timeGrain") or "").strip() if opts.get("timeGrain") else ""
    kpi_label = str(opts.get("kpiLabel") or grid_title).strip() or grid_title
    cols = expected if expected else preset_columns_for_grid(grid_title)

    from rtb_backend.script_gen.templates._json_lit import re_sub_literal

    code = GRID_SKELETON.replace(json_lit(MARK_URL), json_lit(report_url))
    code = code.replace(json_lit(MARK_GRID_TITLE), json_lit(grid_title))
    code = code.replace(json_lit(MARK_KPI_LABEL), json_lit(kpi_label))
    code = code.replace(json_lit(MARK_GRAIN), json_lit(time_grain))
    code = re_sub_literal(
        r"const NAV_STEPS = \[.*?\];",
        f"const NAV_STEPS = {json_lit_indented_array(nav_steps)};",
        code,
        count=1,
        flags=re.S,
    )
    code = re_sub_literal(
        r"const EXPECTED_COLUMNS = \[.*?\];",
        f"const EXPECTED_COLUMNS = {json_lit_indented_array(cols)};",
        code,
        count=1,
        flags=re.S,
    )
    return code