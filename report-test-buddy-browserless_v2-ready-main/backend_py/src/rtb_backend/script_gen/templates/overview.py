from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from rtb_backend.script_gen.templates._json_lit import (
    json_lit,
    json_lit_indented_array,
    re_sub_literal,
)
from rtb_backend.script_gen.templates.generated.kpi_skeleton import (
    MARK_KPI,
    MARK_NAV,
    MARK_URL,
    SKELETON as KPI_SKELETON,
)
from rtb_backend.script_gen.templates.nav_parse import parse_nav_steps_from_scenario, scenario_text_blob

DEFAULT_OVERVIEW_KPIS = [
    "NBRx Total",
    "TRx Total",
    "BlinkRx TRx",
    "BlinkRx NBRx",
    "New Writers",
    "Total Writers",
    "Target Writers (%)",
    "Paid Insured Rate",
    "Total HCP Calls",
    "Reach %",
    "My Plan Reach (%)",
    "Calls to Target (%)",
    "Frequency",
    "BAP to PICR %",
    "Calls/Day (HCP)",
    "PA/ME Submission Rate",
    "PA/ME Initiated Volume",
    "Approval Rate",
    "Samples Dropped",
]


def normalize_report_url(raw: str) -> str:
    url = str(raw or "").strip()
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        qs = parse_qs(parsed.query, keep_blank_values=True)
        qs.pop("continue", None)
        flat: list[tuple[str, str]] = []
        for k, vals in qs.items():
            for v in vals:
                flat.append((k, v))
        new_query = urlencode(flat)
        out = urlunparse(
            (parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, parsed.fragment)
        )
        if out.endswith("?") or out.endswith("&"):
            out = out[:-1]
        return out
    except Exception:
        out = re.sub(r"[?&]continue(?:=[^&]*)?", "", url, flags=re.I)
        return re.sub(r"[?&]$", "", out)


def _looks_like_date_kpi_noise(raw: str) -> bool:
    s = str(raw or "").strip()
    if not s:
        return False
    t = s.lower()
    if re.search(r"\brefresh\s*date\b", t):
        return True
    if re.match(r"^(claims me|call activity we)$", s, re.I):
        return True
    if re.search(r"\b(as\s*of|data\s*as\s*of)\b", t):
        return True
    if re.match(r"^sales\s*\(", s, re.I) and re.search(r"\b(nbrx|nrx|trx)\b", s, re.I):
        return True
    return False


def _looks_like_user_kpi_label(raw: str) -> bool:
    s = str(raw or "").strip()
    if not s or len(s) > 80:
        return False
    if _looks_like_date_kpi_noise(s):
        return False
    if re.match(r"^(overview|activity|performance|geography|filters?|navigation|summary)$", s, re.I):
        return False
    if re.search(r"\b(screen|tab|page|report|dashboard|graph|chart|grid|toggle)\b", s, re.I):
        return False
    return bool(
        re.search(
            r"\b(nbrx|nrx|trx|writers|reach|frequency|blink|calls|rate|volume|approval|target|hcp|bap|paid insured|kpi|samples?|dropped)\b",
            s,
            re.I,
        )
    )


def looks_like_overview_kpis(scenario: Any, existing_script: Any | None = None) -> bool:
    labels = parse_kpi_labels(scenario, existing_script, False)
    if not labels:
        return False
    blob = " ".join(labels).lower()
    return bool(
        re.search(r"\b(nbrx|nrx|trx|writers|reach|frequency|blink|calls to target|my plan)\b", blob, re.I)
    )


def is_kpi_scenario(
    scenario: Any, existing_script: Any | None = None, _is_reference_target: bool = False
) -> bool:
    if str((scenario or {}).get("type", "")).lower() == "trend":
        return False
    blob = scenario_text_blob(scenario).lower()
    if re.search(r"\brefresh\s*dates?\b", blob) or re.search(
        r"\b(claims\s*me|call activity we)\b", blob
    ):
        return False
    if re.search(r"\b(as[\s-]?of\s*date|date\s*validat|date\s*labels?|data\s*as\s*of)\b", blob):
        return False
    if re.search(r"\bactivity\s*trend\b", blob):
        return False
    if re.search(
        r"\b(show\s*data|chart\s*data|geography details|grid data|crosstab|graph|chart|plot)\b", blob
    ):
        return False
    if re.search(r"\bgrid\b", blob) and not re.search(r"\b(overview|kpi|tile|pass\s*value)", blob):
        return False
    if re.search(r"\bperformance\s*trend\b", blob) and not re.search(r"\bkpi\b", blob):
        return False
    configured = parse_kpi_labels(scenario, existing_script, False)
    if configured:
        return True
    if re.search(r"\boverview\b", blob):
        return True
    if re.search(r"\b(kpi|pass\s*values?|kpi\s*tiles?|numeric\s*tiles?)\b", blob):
        return True
    if re.search(r"\bactivity\b", blob) and (
        looks_like_overview_kpis(scenario, existing_script) or re.search(r"\bkpi\b", blob)
    ):
        return True
    return looks_like_overview_kpis(scenario, existing_script)


def parse_kpi_nav_steps(scenario: Any, fallback: list[str] | None = None) -> list[str]:
    fallback = list(fallback or [])
    steps = parse_nav_steps_from_scenario(scenario, allow_geography=False)

    def map_step(s: str) -> str:
        out = str(s or "").strip()
        out = re.sub(r"^(?:after|before|then|and)\s+", "", out, flags=re.I)
        out = re.sub(r"^navigat(?:e|ing)\s+to\s+(?:the\s+)?", "", out, flags=re.I)
        out = re.sub(r"^(?:go|switch)\s+to\s+(?:the\s+)?", "", out, flags=re.I)
        out = re.sub(r"\s+(?:sub[-\s]?tab|tab|screen|page|dashboard)$", "", out, flags=re.I)
        return out.strip()

    steps = [map_step(s) for s in steps]
    steps = [
        s
        for s in steps
        if s
        and not re.match(r"^load\b", s, re.I)
        and not re.match(r"^(overview|summary|main)$", s, re.I)
        and not re.search(r"^vs\b|\bafter\b|\bbefore\b|\bnavigat", s, re.I)
        and not (
            re.search(r"\boverview\b", s, re.I)
            and not re.search(r"\b(activity|performance|geography|hcp)\b", s, re.I)
        )
        and re.search(r"\b(activity|performance|geography|call)\b", s, re.I)
        and len(s.split()) <= 4
    ]

    with_parents: list[str] = []
    for s in steps:
        m = re.search(r"\b(performance|activity|geography)\b\s*$", s, re.I)
        parent = m.group(1) if m else None
        if (
            parent
            and len(s.split()) > 1
            and not any(o.lower() == parent.lower() for o in steps)
            and not any(o.lower() == parent.lower() for o in with_parents)
        ):
            with_parents.append(parent[0].upper() + parent[1:].lower())
        if not any(o.lower() == s.lower() for o in with_parents):
            with_parents.append(s)
    if with_parents:
        return with_parents
    return fallback


def _labels_from_scenario_text(scenario: Any) -> list[str]:
    title = str((scenario or {}).get("title", ""))
    desc = str((scenario or {}).get("description", ""))
    blob = f"{title}\n{desc}"
    out: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        s = str(raw or "").strip()
        if not s or s.lower() in seen or _looks_like_date_kpi_noise(s):
            return
        seen.add(s.lower())
        out.append(s)

    for defn in DEFAULT_OVERVIEW_KPIS:
        if re.search(re.escape(defn), blob, re.I):
            add(defn)
    quote_class = "[\u201c\u201d\u2018\u2019\"']"
    for m in re.finditer(rf"{quote_class}([^{quote_class}]{{2,80}}){quote_class}", blob):
        if _looks_like_user_kpi_label(m.group(1)):
            add(m.group(1).strip())
    for line in re.split(r"\r?\n", desc):
        t = re.sub(r"^[-*•\d.)\s]+", "", line).strip()
        t = re.sub(r'^["\']|["\']$', "", t)
        if t and _looks_like_user_kpi_label(t):
            add(t)
        if "," in t:
            for seg in t.split(","):
                s = seg.strip().strip("\"'")
                if s and len(s) <= 50 and _looks_like_user_kpi_label(s):
                    add(s)
    if not out:
        verb_re = re.compile(
            r"(?:capture|extract|check|scrape|fetch|read|compare|verify|validate|match|displayed|showing|shows?)\s+(?:the\s+)?(?:displayed\s+|corresponding\s+|current\s+|expected\s+)?([A-Z][A-Za-z\s/()%]{1,50}?)\s+(?:values?|figures?|numbers?|metrics?|kpis?|tiles?|data\b)",
            re.I,
        )
        for m in verb_re.finditer(blob):
            candidate = m.group(1).strip()
            if candidate and _looks_like_user_kpi_label(candidate):
                add(candidate)
    if not out:
        words = [
            re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9%()]+$", "", w)
            for w in blob.split()
        ]
        words = [w for w in words if w]
        for length in range(4, 0, -1):
            for i in range(0, len(words) - length + 1):
                phrase = " ".join(words[i : i + length])
                if len(phrase) > 50:
                    continue
                if _looks_like_user_kpi_label(phrase):
                    add(phrase)
    return out


def parse_kpi_labels(scenario: Any, existing_script: Any | None = None, use_default: bool = False) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()

    def add(raw: Any) -> None:
        if isinstance(raw, str):
            s = raw.strip()
        else:
            s = str(raw.get("label") or raw.get("name") or raw.get("kpi") or "").strip()
        if not s or s.lower() in seen or _looks_like_date_kpi_noise(s):
            return
        seen.add(s.lower())
        out.append(s)

    spec = (existing_script or {}).get("assertion_spec") if isinstance(existing_script, dict) else None
    if isinstance(spec, dict):
        kpis = spec.get("kpis")
        if isinstance(kpis, list):
            for k in kpis:
                add(k)
        elif isinstance(kpis, dict):
            for k in kpis:
                add(k)
        tol = spec.get("kpi_tolerances")
        if isinstance(tol, dict):
            for k in tol:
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
    if out:
        return out
    from_text = _labels_from_scenario_text(scenario)
    if from_text:
        return from_text
    return list(DEFAULT_OVERVIEW_KPIS) if use_default else []


def assemble_kpi_script(opts: dict[str, Any]) -> str:
    report_url = normalize_report_url(str(opts.get("reportUrl") or ""))
    labels = [k.strip() for k in (opts.get("kpiLabels") or []) if isinstance(k, str) and k.strip()]
    nav_steps = [
        s.strip()
        for s in (opts.get("navSteps") or [])
        if isinstance(s, str) and s.strip() and not re.match(r"^(weekly|monthly|quarterly)$", s, re.I)
    ]
    code = KPI_SKELETON.replace(json_lit(MARK_URL), json_lit(report_url))
    code = re_sub_literal(
        r"const NAV_STEPS = \[.*?\];",
        f"const NAV_STEPS = {json_lit(nav_steps)};",
        code,
        count=1,
        flags=re.S,
    )
    kpi_lit = json_lit_indented_array(labels)
    code = re_sub_literal(
        r"const KPI_LABELS = \[.*?\];",
        f"const KPI_LABELS = {kpi_lit};",
        code,
        count=1,
        flags=re.S,
    )
    if not labels:
        code = code.replace(
            f"const KPI_LABELS = {kpi_lit};",
            f"const KPI_LABELS = {kpi_lit};\n  // KPI_LABELS empty — set labels via Add/Remove KPIs or assertion_spec. Generate validation should fail until then.\n",
        )
    return code