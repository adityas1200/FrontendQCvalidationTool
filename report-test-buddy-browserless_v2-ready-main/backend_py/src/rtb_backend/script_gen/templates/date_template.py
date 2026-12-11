from __future__ import annotations

import re
from typing import Any

from rtb_backend.script_gen.templates._json_lit import json_lit, json_lit_indented_array
from rtb_backend.script_gen.templates.generated.date_skeleton import (
    MARK_DATE,
    MARK_NAV,
    MARK_URL,
    SKELETON as DATE_SKELETON,
)
from rtb_backend.script_gen.templates.nav_parse import parse_nav_steps_from_scenario, scenario_text_blob
from rtb_backend.script_gen.templates.overview import normalize_report_url

DEFAULT_DATE_LABELS = [
    "Sales (NBRx)",
    "Sales (NRx & TRx)",
    "Call Activity WE",
    "Claims ME",
    "Refresh Date",
]

DATE_NOISE = {
    "filters_applied",
    "navigation",
    "ok",
    "error",
    "via",
    "results",
    "extract_via",
}


def looks_like_date_label(raw: str) -> bool:
    s = str(raw or "").strip()
    if not s or len(s) > 80:
        return False
    if re.search(r"validations?$", s, re.I):
        return False
    t = s.lower()
    if re.match(r"^(refresh date|claims me|call activity we)$", s, re.I):
        return True
    if re.match(r"^sales\s*\(\s*(nbrx|nrx\s*&\s*trx|nrx|trx)\s*\)$", s, re.I):
        return True
    if re.search(r"\brefresh\s*date\b", t):
        return True
    if re.search(r"\b(as\s*of|data\s*as\s*of)\b", t):
        return True
    if re.search(r"\b(we|me)\b", t) and re.search(r"\b(claim|call|sales|activity)\b", t):
        return True
    if re.search(r"sales\s*\(.*(?:nbrx|nrx|trx)", s, re.I):
        return True
    if re.search(r"\bdate\b", t) and not re.search(r"\b(validat|compare|scenario)\b", t):
        return True
    return False


def _looks_like_numeric_kpi_label(raw: str) -> bool:
    s = str(raw or "").strip()
    if not s or looks_like_date_label(s):
        return False
    return bool(
        re.search(
            r"\b(total|writers|reach\s*%|frequency|rate|volume|approval|calls/day|target\s*\(|blinkrx|bap to|paid insured|nbrx depth|nbrx breadth)\b",
            s,
            re.I,
        )
    )


def _labels_from_code(code: str) -> list[str]:
    m = re.search(r"DATE_LABELS\s*=\s*\[([\s\S]*?)\]", str(code or ""))
    if not m:
        return []
    out: list[str] = []
    for hit in re.finditer(r"['\"]([^'\"]+)['\"]", m.group(1)):
        out.append(hit.group(1).strip())
    return [x for x in out if x]


def is_date_scenario(scenario: Any, existing_script: Any | None = None) -> bool:
    if str((scenario or {}).get("type", "")).lower() == "trend":
        return False
    blob = scenario_text_blob(scenario).lower()
    if re.search(r"\bgeography details\b", blob) and re.search(r"\bgrid\b", blob):
        return False
    if re.search(r"\bperformance\s*trends?\s*grid\b", blob) or (
        re.search(r"\bperformance\s*trend\b", blob) and re.search(r"\bgrid\b", blob)
    ):
        return False
    if re.search(r"\b(grid data|crosstab|on-page grid|all grid columns)\b", blob):
        return False
    if re.search(
        r"\b(show\s*data|chart\s*data|graph\s*data|line chart|bar chart|activity\s*trend|segment\s*summary)\b",
        blob,
    ):
        return False
    if re.search(r"\b(chart|graph|plot)\b", blob) and not re.search(r"\b(refresh\s*date|as[\s-]?of)\b", blob):
        return False
    code = str(
        (existing_script or {}).get("playwright_code")
        or ((existing_script or {}).get("assertion_spec") or {}).get("__reference_playwright_code")
        or ""
    )
    if re.search(r"extractRefreshDate|DATE_LABELS\s*=", code):
        return True
    if re.search(r"\brefresh\s*dates?\b", blob):
        return True
    if re.search(r"\b(as[\s-]?of\s*date|date\s*validat|date\s*labels?|data\s*as\s*of)\b", blob):
        return True
    if re.search(r"\b(claims\s*me|call activity we|sales\s*\(\s*nbrx\s*\)|sales\s*\(\s*nrx)", blob):
        return True
    parsed = parse_date_labels(scenario, existing_script, False)
    return len(parsed) > 0 and all(looks_like_date_label(x) for x in parsed)


def parse_date_nav_steps(scenario: Any, fallback: list[str] | None = None) -> list[str]:
    fallback = list(fallback or [])
    steps = parse_nav_steps_from_scenario(scenario, allow_geography=False)
    steps = [
        s
        for s in steps
        if not re.match(r"^load\b", s, re.I)
        and not re.match(r"^(overview|summary)$", s, re.I)
        and not (
            re.search(r"\boverview\b", s, re.I)
            and not re.search(r"\b(activity|performance|geography|hcp)\b", s, re.I)
        )
    ]
    return steps if steps else fallback


def parse_date_labels(
    scenario: Any, existing_script: Any | None = None, use_default: bool = True
) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def add(raw: Any) -> None:
        if isinstance(raw, str):
            s = raw.strip()
        else:
            s = str(raw.get("label") or raw.get("name") or raw.get("kpi") or raw.get("date") or "").strip()
        if not s or len(s) > 80:
            return
        if s.lower().replace(" ", "_") in DATE_NOISE:
            return
        if re.search(r"validations?$", s, re.I):
            return
        if _looks_like_numeric_kpi_label(s):
            return
        key = s.lower()
        if key in seen:
            return
        seen.add(key)
        out.append(s)

    spec = (existing_script or {}).get("assertion_spec") if isinstance(existing_script, dict) else None
    if isinstance(spec, dict):
        if isinstance(spec.get("date_labels"), list):
            for x in spec["date_labels"]:
                add(x)
        kpis = spec.get("kpis")
        if isinstance(kpis, list):
            for x in kpis:
                add(x)
        elif isinstance(kpis, dict):
            for x in kpis:
                add(x)
        tol = spec.get("kpi_tolerances")
        if isinstance(tol, dict):
            for x in tol:
                add(x)

    reports = (scenario or {}).get("reports") if isinstance(scenario, dict) else None
    cfg = reports.get("kpi_config") if isinstance(reports, dict) else None
    if isinstance(cfg, list):
        for x in cfg:
            add(x)
    elif isinstance(cfg, dict):
        if isinstance(cfg.get("date_labels"), list):
            for x in cfg["date_labels"]:
                add(x)
        if isinstance(cfg.get("kpis"), list):
            for x in cfg["kpis"]:
                add(x)
        elif isinstance(cfg.get("labels"), list):
            for x in cfg["labels"]:
                add(x)

    desc = str((scenario or {}).get("description", ""))
    for line in re.split(r"\r?\n", desc):
        t = re.sub(r"^[-*•\d.)\s]+", "", line).strip().strip("\"'")
        if t and looks_like_date_label(t):
            add(t)
    for defn in DEFAULT_DATE_LABELS:
        pat = defn.replace("(", r"\(").replace(")", r"\)").replace("&", r"\&")
        if re.search(pat, desc, re.I) or re.search(pat, str((scenario or {}).get("title", "")), re.I):
            add(defn)

    for x in _labels_from_code(
        str(
            (existing_script or {}).get("playwright_code")
            or ((existing_script or {}).get("assertion_spec") or {}).get("__reference_playwright_code")
            or ""
        )
    ):
        add(x)

    dated = [x for x in out if looks_like_date_label(x)]
    if dated:
        return dated
    if out:
        return out
    return list(DEFAULT_DATE_LABELS) if use_default else []


def assemble_date_script(opts: dict[str, Any]) -> str:
    report_url = normalize_report_url(str(opts.get("reportUrl") or ""))
    date_labels = [k.strip() for k in (opts.get("dateLabels") or []) if isinstance(k, str) and k.strip()]
    labels = date_labels if date_labels else list(DEFAULT_DATE_LABELS)
    nav_steps = [
        s.strip()
        for s in (opts.get("navSteps") or [])
        if isinstance(s, str) and s.strip() and not re.match(r"^(weekly|monthly|quarterly)$", s, re.I)
    ]
    from rtb_backend.script_gen.templates._json_lit import re_sub_literal

    code = DATE_SKELETON.replace(json_lit(MARK_URL), json_lit(report_url))
    code = re_sub_literal(
        r"const NAV_STEPS = \[.*?\];",
        f"const NAV_STEPS = {json_lit(nav_steps)};",
        code,
        count=1,
        flags=re.S,
    )
    code = re_sub_literal(
        r"const DATE_LABELS = \[.*?\];",
        f"const DATE_LABELS = {json_lit_indented_array(labels)};",
        code,
        count=1,
        flags=re.S,
    )
    return code