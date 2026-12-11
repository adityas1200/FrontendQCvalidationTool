"""Script chat proposal guards, ported from Supabase script-agent-chat."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal, TypedDict

ScriptChatTarget = Literal["main", "reference"]


class ScriptProposal(TypedDict):
    code: str
    explanation: str
    baseCode: str


class ConversationStore(TypedDict):
    v: int
    threads: dict[str, list[Any]]


def parse_conversation_store(raw: Any) -> dict[str, list[Any]]:
    """Read main + reference chat threads from the v2 JSON message store."""
    if isinstance(raw, list):
        return {"main": raw, "reference": []}
    if isinstance(raw, Mapping):
        threads = raw.get("threads")
        if isinstance(threads, Mapping):
            main = threads.get("main")
            reference = threads.get("reference")
            return {
                "main": main if isinstance(main, list) else [],
                "reference": reference if isinstance(reference, list) else [],
            }
    return {"main": [], "reference": []}


def write_conversation_store(
    previous: Any,
    target: ScriptChatTarget,
    messages: list[Any],
) -> ConversationStore:
    parsed = parse_conversation_store(previous)
    return {
        "v": 2,
        "threads": {
            "main": messages if target == "main" else parsed["main"],
            "reference": messages if target == "reference" else parsed["reference"],
        },
    }


def build_script_proposal(code: str, explanation: str, base_code: str) -> ScriptProposal:
    if not code.strip():
        raise ValueError("The proposed script is empty.")
    if code.strip() == base_code.strip():
        raise ValueError("The proposed script has no changes.")
    return {"code": code, "explanation": explanation, "baseCode": base_code}


def can_apply_script_proposal(proposal: Mapping[str, Any], current_code: str) -> bool:
    return proposal.get("baseCode") == current_code


def _count_exact(haystack: str, needle: str) -> int:
    if not needle:
        return 0
    return haystack.count(needle)


def _unique_variants(original: str) -> list[str]:
    candidates = [
        original.replace("\r\n", "\n"),
        original.replace("\n", "\r\n"),
        original.strip(),
    ]
    variants: list[str] = []
    for candidate in candidates:
        if candidate and candidate != original and candidate not in variants:
            variants.append(candidate)
    return variants


def _resolve_unique_span(code: str, original: str) -> tuple[int, int]:
    exact = _count_exact(code, original)
    if exact == 1:
        start = code.index(original)
        return start, start + len(original)
    if exact > 1:
        raise ValueError(
            f"Edit matched {exact} places (need exactly 1). Use a longer, more unique "
            "original string copied from the script excerpt."
        )

    for variant in _unique_variants(original):
        count = _count_exact(code, variant)
        if count == 1:
            start = code.index(variant)
            return start, start + len(variant)
        if count > 1:
            raise ValueError(
                f"Edit matched {count} places after whitespace normalization (need exactly 1). "
                "Use a longer unique original string."
            )

    preview = f"{original[:120]}…" if len(original) > 120 else original
    raise ValueError(
        "Edit matched 0 places in the live editor script. Copy original text EXACTLY from "
        "the provided script excerpt (not invented). Failed original starts with: "
        f"{json.dumps(preview)}"
    )


def _read_apply_order_keys(code: str) -> list[str]:
    match = re.search(r"GEO_ORDER\s*=\s*\[([^\]]*)\]", code)
    if not match:
        return []
    return [m.group(1) for m in re.finditer(r"""['"]([^'"]+)['"]""", match.group(1))]


def _filter_key_still_referenced(code: str, key: str) -> bool:
    escaped = re.escape(key)
    return bool(
        re.search(rf"""['"]{escaped}['"]\s*:""", code)
        or re.search(rf"""filters\[['"]{escaped}['"]\]""", code)
    )


def assert_extraction_safe_edits(
    base_code: str,
    next_code: str,
    edits: Sequence[Mapping[str, str]],
) -> None:
    for edit in edits:
        original = str(edit.get("original", ""))
        replacement = str(edit.get("replacement", ""))
        invents_core = bool(
            re.search(
                r"@@RTB_FILTER_CORE|applyFiltersVerified|__rtbCheckErrorDialog|__rtbReadFilter",
                replacement,
            )
            and not re.search(
                r"@@RTB_FILTER_CORE|applyFiltersVerified|__rtbCheckErrorDialog|__rtbReadFilter",
                original,
            )
        )
        if invents_core:
            raise ValueError(
                "Rejected edit: do not inject a new filter-core block. Patch the helpers "
                "already present in this script."
            )

    softens_failures = bool(
        (
            re.search(
                r"""label_not_found|verification failed,\s*continuing|skipped:\s*true,\s*reason:\s*['"]label_not_found['"]""",
                next_code,
                re.IGNORECASE,
            )
            and not re.search(
                r"label_not_found|verification failed,\s*continuing",
                base_code,
                re.IGNORECASE,
            )
        )
        or (
            re.search(r"Filter .* not found on page, skipping", next_code, re.IGNORECASE)
            and not re.search(
                r"Filter .* not found on page, skipping",
                base_code,
                re.IGNORECASE,
            )
        )
    )
    if softens_failures:
        raise ValueError(
            "Rejected edit: do not skip Label not found or continue after FILTER_NOT_APPLIED. "
            "Abort scrape on the first failed filter and fix selectByLabel so the chip actually changes."
        )

    strict_abort_re = r"if\s*\(\s*!applied\s*\|\|\s*applied\.ok\s*===\s*false\s*\)"
    had_strict_abort = bool(
        re.search(strict_abort_re, base_code)
        and re.search(r"filterFailed", base_code)
        and re.search(r"break\s*;", base_code)
    )
    still_strict_abort = bool(
        re.search(strict_abort_re, next_code) and re.search(r"filterFailed", next_code)
    )
    if had_strict_abort and not still_strict_abort:
        raise ValueError(
            "Rejected edit: do not remove the strict scrapeOnce abort "
            "(if (!applied || applied.ok === false) break). Failed filters must stop the run."
        )

    before = _read_apply_order_keys(base_code)
    after = _read_apply_order_keys(next_code)
    if before and after:
        still_needed = [
            key
            for key in before
            if key not in after and _filter_key_still_referenced(base_code, key)
        ]
        if still_needed:
            raise ValueError(
                f"Rejected edit: do not remove {', '.join(still_needed)} from GEO_ORDER while "
                "this script still applies those filter keys. Fix apply/verify instead of skipping keys."
            )


def apply_script_edits(
    base_code: str,
    edits: Sequence[Mapping[str, str]],
    explanation: str,
) -> ScriptProposal:
    code = base_code
    for edit in edits:
        original = str(edit.get("original", ""))
        replacement = str(edit.get("replacement", ""))
        if not original:
            raise ValueError("Each correction needs a non-empty original string.")
        start, end = _resolve_unique_span(code, original)
        code = f"{code[:start]}{replacement}{code[end:]}"
    assert_extraction_safe_edits(base_code, code, edits)
    return build_script_proposal(code, explanation, base_code)


def get_script_helper(
    code: str,
    helper_name: str,
    max_chars: int = 20_000,
) -> dict[str, Any]:
    """Return one top-level helper from a live script, including the body when possible."""
    name = str(helper_name or "").strip()
    original = code or ""
    if not name or len(name) < 2:
        return {
            "helper": "",
            "found": False,
            "start": -1,
            "end": -1,
            "truncated": False,
            "message": "helper name required",
        }

    escaped = re.escape(name)
    patterns = [
        rf"(?:export\s+)?(?:async\s+)?function\s+{escaped}\s*\(",
        rf"(?:const|let|var)\s+{escaped}\s*=\s*async\s*\(",
        rf"(?:const|let|var)\s+{escaped}\s*=\s*async\s+function\s*\(",
        rf"(?:const|let|var)\s+{escaped}\s*=\s*function\s*\(",
        rf"(?:const|let|var)\s+{escaped}\s*=\s*\(",
    ]

    start = -1
    for pattern in patterns:
        match = re.search(pattern, original, re.MULTILINE)
        if match:
            start = match.start()
            break

    if start < 0:
        return {
            "helper": "",
            "found": False,
            "start": -1,
            "end": -1,
            "truncated": False,
            "message": f'Helper "{name}" not found. Try lookupScript with a short unique query.',
        }

    brace_at = original.find("{", start)
    if brace_at < 0:
        return {
            "helper": "",
            "found": False,
            "start": start,
            "end": -1,
            "truncated": False,
            "message": "No function body `{` after helper name.",
        }

    depth = 0
    end = -1
    for index in range(brace_at, len(original)):
        char = original[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                end = index + 1
                if end < len(original) and original[end] == ";":
                    end += 1
                break

    if end < 0:
        return {
            "helper": original[start : min(len(original), start + max_chars)],
            "found": True,
            "start": start,
            "end": -1,
            "truncated": True,
            "message": "Unbalanced braces; returning a truncated slice.",
        }

    block = original[start:end]
    if len(block) <= max_chars:
        return {
            "helper": block,
            "found": True,
            "start": start,
            "end": end,
            "truncated": False,
        }
    return {
        "helper": block[:max_chars],
        "found": True,
        "start": start,
        "end": end,
        "truncated": True,
        "message": f"Helper is {len(block)} chars; returned first {max_chars}. Use lookupScript for the remainder.",
    }


def lookup_script_snippets(
    code: str,
    query: str,
    max_hits: int = 3,
    window_chars: int = 1_200,
) -> dict[str, Any]:
    """Return exact live-script snippets around a query for proposal edits."""
    q = str(query or "").strip()
    original = code or ""
    if not q or len(q) < 2:
        return {"query": q, "hits": []}

    wide = bool(
        re.search(
            r"selectByLabel|pickInFrame|scrapeOnce|GEO_ORDER|filters_applied|FILTER_NOT_APPLIED",
            q,
            re.IGNORECASE,
        )
    )
    win = max(window_chars, 4_500) if wide else window_chars
    hits: list[dict[str, Any]] = []
    start_from = 0
    while len(hits) < max_hits:
        index = original.find(q, start_from)
        if index < 0:
            break
        start = max(0, index - win // 5)
        end = min(len(original), index + len(q) + (win * 4) // 5)
        hits.append({"index": index, "snippet": original[start:end]})
        start_from = index + max(1, len(q))

    if not hits:
        lower = original.lower()
        q_lower = q.lower()
        start_from = 0
        while len(hits) < max_hits:
            index = lower.find(q_lower, start_from)
            if index < 0:
                break
            start = max(0, index - win // 5)
            end = min(len(original), index + len(q) + (win * 4) // 5)
            hits.append({"index": index, "snippet": original[start:end]})
            start_from = index + max(1, len(q))

    return {"query": q, "hits": hits}


PINNED_EXCERPT_HINTS = [
    "SUB_TABS",
    "NAV_STEPS",
    "clickByText",
    "scrapeOnce",
    "selectByLabel",
    "GEO_ORDER",
    "waitForTargetGridStable",
    "openShowData",
    "extractShowDataRowCount",
    "applyFiltersVerified",
]


def excerpt_script_for_chat(
    code: str,
    hints: list[str] | None = None,
    max_chars: int = 12_000,
) -> dict[str, Any]:
    """Head + tail + keyword windows for proposeScript without sending the full script."""
    original = code or ""
    if len(original) <= max_chars:
        return {"text": original, "truncated": False, "original_bytes": len(original)}

    hint_list = hints if hints is not None else []

    class _Win:
        __slots__ = ("start", "end", "label")

        def __init__(self, start: int, end: int, label: str) -> None:
            self.start = start
            self.end = end
            self.label = label

    windows: list[_Win] = []
    head_len = max_chars * 22 // 100
    tail_len = max_chars * 22 // 100
    windows.append(_Win(0, head_len, "head"))
    windows.append(
        _Win(max(0, len(original) - tail_len), len(original), "tail"),
    )

    cleaned_hints: list[str] = []
    seen_lower: set[str] = set()
    for h in [*PINNED_EXCERPT_HINTS, *hint_list]:
        text = str(h or "").strip()
        if len(text) < 4:
            continue
        key = text.lower()
        if key in seen_lower:
            continue
        seen_lower.add(key)
        cleaned_hints.append(text)
        if len(cleaned_hints) >= 20:
            break

    for hint in cleaned_hints:
        from_idx = 0
        hits = 0
        wide_hint = bool(
            re.search(
                r"selectByLabel|scrapeOnce|GEO_ORDER|applyFiltersVerified",
                hint,
                re.IGNORECASE,
            )
        )
        before = 200 if wide_hint else 700
        after = 3_500 if wide_hint else 1_400
        while hits < 2:
            idx = original.find(hint, from_idx)
            if idx < 0:
                break
            windows.append(
                _Win(
                    max(0, idx - before),
                    min(len(original), idx + len(hint) + after),
                    f"match:{hint[:40]}",
                )
            )
            from_idx = idx + max(1, len(hint))
            hits += 1

    windows.sort(key=lambda w: (w.start, w.end))
    merged: list[_Win] = []
    for w in windows:
        last = merged[-1] if merged else None
        if not last or w.start > last.end + 80:
            merged.append(_Win(w.start, w.end, w.label))
        else:
            last.end = max(last.end, w.end)
            if w.label not in last.label:
                last.label = f"{last.label}+{w.label}"

    used = 0
    chunks: list[str] = []
    for w in merged:
        slice_text = original[w.start : w.end]
        if used + len(slice_text) > max_chars:
            remain = max_chars - used
            if remain > 400:
                chunks.append(
                    f"/* … lines ~{w.start}-{w.start + remain} ({w.label}, truncated) … */\n"
                    f"{original[w.start : w.start + remain]}"
                )
            break
        gap_note = ""
        if chunks:
            prev_end = merged[len(chunks) - 1].end if len(chunks) - 1 < len(merged) else 0
            gap_note = f"\n\n/* … omitted {w.start - prev_end} chars … */\n\n"
        chunks.append(
            f"{gap_note}/* … lines ~{w.start}-{w.end} ({w.label}) … */\n{slice_text}"
        )
        used += len(slice_text) + len(gap_note)

    return {
        "text": "".join(chunks),
        "truncated": True,
        "original_bytes": len(original),
    }
