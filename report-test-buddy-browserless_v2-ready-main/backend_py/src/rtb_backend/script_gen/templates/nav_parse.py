from __future__ import annotations

import re
from typing import Any


def scenario_text_blob(scenario: Any) -> str:
    reports = scenario.get("reports") if isinstance(scenario, dict) else None
    name = (reports or {}).get("name", "") if isinstance(reports, dict) else ""
    title = (scenario or {}).get("title", "") if isinstance(scenario, dict) else ""
    desc = (scenario or {}).get("description", "") if isinstance(scenario, dict) else ""
    return f"{name}\n{title}\n{desc}"


def _clean_step(raw: str) -> str:
    s = str(raw or "")
    s = re.sub(r"^(on|of)\s+(the\s+)?", "", s, flags=re.I)
    s = re.sub(r"^(the|a|an)\s+", "", s, flags=re.I)
    s = re.sub(r"\s+sub$", "", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _is_junk_nav_step(step: str, *, allow_geography: bool = False) -> bool:
    if not step or len(step) < 2:
        return True
    if re.match(r"^(weekly|monthly|quarterly|quaterly|toggle)$", step, re.I):
        return True
    if re.match(r"^(screen|page|dashboard|tab|sub|dossier|report|trend|main)$", step, re.I):
        return True
    if re.match(r"^(to|of|on|vs|after|before|compare)$", step, re.I):
        return True
    if re.match(r"^(tab|sub|screen|page|dashboard|report|of|on|in|to|for|from|and|the|a|an)\b", step, re.I):
        return True
    if re.search(r"\s(?:of|on|in|for|from)\s", step, re.I):
        return True
    if re.match(r"^vs\b", step, re.I):
        return True
    if re.search(r"\b(after|before|navigat|main report)\b", step, re.I):
        return True
    if re.search(r"toggle", step, re.I):
        return True
    if re.search(r"\b(go to|navigate|switch to|then open|open the)\b", step, re.I):
        return True
    if re.search(r"\b(graph|chart|plot|grid)\b", step, re.I) and not re.search(r"geography", step, re.I):
        return True
    if re.search(r"\bgrid\b", step, re.I) and not re.search(r"geography", step, re.I):
        return True
    if not allow_geography and re.match(r"^geography$", step, re.I):
        return True
    if len(step.split()) > 4:
        return True
    return False


def parse_nav_steps_from_scenario(scenario: Any, *, allow_geography: bool = False) -> list[str]:
    blob = scenario_text_blob(scenario)
    report_name = str((scenario or {}).get("reports", {}).get("name", ""))

    report_parts: list[str] = []
    if not re.search(r"\bvs\b", report_name, re.I):
        report_parts = [
            _clean_step(p)
            for p in re.split(r"\s*[-–—]\s*", report_name)
            if p
        ]
        report_parts = [
            p
            for p in report_parts
            if p and not re.match(r"^(graph|chart|grid|kpi|overview|summary)$", p, re.I)
            and not _is_junk_nav_step(p, allow_geography=allow_geography)
        ]
    if len(report_parts) >= 2:
        deduped = [p for i, p in enumerate(report_parts) if i == 0 or p.lower() != report_parts[i - 1].lower()]
        if len(deduped) >= 2:
            return deduped
        if len(deduped) == 1:
            return deduped

    steps: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        step = _clean_step(raw)
        if re.search(r"\s[-–—]\s", step) or re.search(r"[-–—]", step):
            parts = [p.strip() for p in re.split(r"\s*[-–—]\s*", step) if p.strip()]
            if len(parts) >= 2:
                for p in parts:
                    add(p)
                return
        if _is_junk_nav_step(step, allow_geography=allow_geography):
            return
        key = step.lower()
        if key in seen:
            return
        seen.add(key)
        steps.append(step)

    nav_re = re.compile(
        r"(?:go to|open|navigate to|switch to)\s+(?:the\s+)?([A-Za-z][A-Za-z0-9 /&-]{1,40}?)\s+(?:sub[-\s]?tab|tab|screen|page|dashboard)\b",
        re.I,
    )
    for m in nav_re.finditer(blob):
        add(m.group(1))

    sub_re = re.compile(
        r"(?:\bthe\s+)?([A-Za-z][A-Za-z0-9]*(?:\s+[A-Za-z][A-Za-z0-9]*)?)\s+sub[-\s]?tab\b",
        re.I,
    )
    for m in sub_re.finditer(blob):
        add(m.group(1))

    screen_re = re.compile(
        r"(?:\b(?:of|on)\s+)?(?:\bthe\s+)?(\b(?!(?:tab|sub|screen|page|of|on|in|to|for|from|and|the)\b)[A-Za-z][A-Za-z0-9]*(?:\s+[A-Za-z][A-Za-z0-9]*){0,2})\s+(?:screen|page)\b",
        re.I,
    )
    for m in screen_re.finditer(blob):
        idx = m.start()
        after = blob[idx + len(m.group(0)) : idx + len(m.group(0)) + 28]
        if re.search(r"\(\s*(main|reference)\s+url", after, re.I):
            continue
        if re.match(r"^vs\b", m.group(1) or "", re.I):
            continue
        add(m.group(1))

    tab_re = re.compile(
        r"(?:\bthe\s+)?(\b(?!(?:tab|sub|screen|page|of|on|in|to|for|from|and|the)\b)[A-Za-z][A-Za-z0-9 /&-]{1,40}?)\s+tab\b",
        re.I,
    )
    for m in tab_re.finditer(blob):
        full = m.group(0) or ""
        if re.search(r"\bsub[-\s]?tab\b", full, re.I):
            continue
        idx = m.start()
        if re.search(
            r"\bsub\s+tab\b",
            blob[max(0, idx - 4) : idx + len(full)],
            re.I,
        ):
            continue
        if re.search(r"\bsub\s+$", blob[max(0, idx - 4) : idx], re.I):
            continue
        add(m.group(1))

    report_phrase_re = re.compile(
        r"(?:\bon\s+)?(?:\bthe\s+)?([A-Za-z][A-Za-z0-9 /&-]{1,50}?)\s+report\b",
        re.I,
    )
    for m in report_phrase_re.finditer(blob):
        add(m.group(1))

    if not steps and len(report_parts) == 1:
        add(report_parts[0])

    ordered = list(steps)

    def sort_key(a: str, b: str) -> int:
        al, bl = a.lower(), b.lower()
        if bl in al and len(al) < len(bl):
            return -1
        if al in bl and len(bl) < len(al):
            return 1
        return 0

    ordered.sort(
        key=lambda x: (
            next(
                (i for i, o in enumerate(ordered) if o == x),
                0,
            )
        )
    )
    # Parent before child: replicate TS sort comparator
    def pair_cmp(a: str, b: str) -> int:
        al, bl = a.lower(), b.lower()
        if bl in al and len(al) < len(bl):
            return -1
        if al in bl and len(bl) < len(al):
            return 1
        return 0

    from functools import cmp_to_key

    ordered.sort(key=cmp_to_key(pair_cmp))
    return ordered


def _normalize_viz_title(t: str) -> str:
    s = re.sub(r"\s+", " ", str(t or "")).strip()
    if re.match(r"^performance\s+trends$", s, re.I):
        return "Performance Trend"
    return s


def parse_viz_title_from_scenario(scenario: Any, kind: str) -> str:
    blob = scenario_text_blob(scenario)
    desc = str((scenario or {}).get("description", ""))
    title = str((scenario or {}).get("title", ""))
    noun = "grid" if kind == "grid" else "(?:graph|chart|plot)"

    from_desc = [
        re.compile(
            rf'capture\s+(?:the\s+)?["“‘\']?([A-Za-z][A-Za-z0-9 &/-]{{2,60}})["”’\']?\s+{noun}',
            re.I,
        ),
        re.compile(
            rf'(?:compare|displayed on)\s+(?:the\s+)?["“‘\']?([A-Za-z][A-Za-z0-9 &/-]{{2,60}})["”’\']?\s+{noun}',
            re.I,
        ),
        re.compile(
            rf'(?:from|for)\s+(?:the\s+)?["“‘\']?([A-Za-z][A-Za-z0-9 &/-]{{2,60}})["”’\']?\s+{noun}',
            re.I,
        ),
        re.compile(
            rf'(?:that\s+)?(?:the\s+)?["“‘\']([A-Za-z][A-Za-z0-9 &/-]{{2,60}})["”’\']\s+{noun}',
            re.I,
        ),
        re.compile(rf'{noun}\s+(?:titled|called|named|labeled)\s*["“‘\']([^"”’\']{{3,80}})["”’\']', re.I),
        re.compile(rf'["“‘\']([^"”’\']{{3,80}})["”’\']\s+{noun}', re.I),
    ]
    for re_pat in from_desc:
        m = re_pat.search(desc or blob)
        if m and m.group(1) and not re.search(r"\b(reference|prod|pre-?prod|match)\b", m.group(1), re.I):
            if len(m.group(1).strip()) >= 4:
                return _normalize_viz_title(m.group(1))

    title_noun = "Grid" if kind == "grid" else "(?:Graph|Chart|Plot)"
    from_title = re.match(rf"^([\w][\w\s&/-]{{2,60}}?)\s+{title_noun}\b", title, re.I)
    if (
        from_title
        and from_title.group(1)
        and not re.search(r"\b(reference|prod|pre-?prod|match)\b", from_title.group(1), re.I)
        and len(from_title.group(1).strip()) >= 8
    ):
        return _normalize_viz_title(from_title.group(1))

    if kind == "chart":
        if re.search(r"\bactivity\s+trend\b", blob, re.I):
            return "Activity Trend"
        if re.search(r"\bsegment\s+summary\b", blob, re.I):
            return "Segment Summary"
        if re.search(r"\boverall\s+performance\b", blob, re.I):
            return "Overall Performance"
    else:
        if re.search(r"geography\s+details", blob, re.I):
            return "Geography Details"
        if re.search(r"performance[\s\-–—]*trends?\b", blob, re.I) or re.search(
            r"\btrends?\s+grid\b", blob, re.I
        ):
            return "Performance Trend"

    quoted = re.search(r'["“‘\']([^"”’\']{3,80})["”’\']', blob)
    if quoted and quoted.group(1) and not re.search(r"\b(reference|prod|pre-?prod)\b", quoted.group(1), re.I):
        return _normalize_viz_title(quoted.group(1))
    return ""