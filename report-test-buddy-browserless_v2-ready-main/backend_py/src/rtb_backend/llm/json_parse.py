"""JSON extract — parity with supabase/functions/_shared/llm.ts tryParseJson."""

from __future__ import annotations

import json
import re
from typing import Any


def try_parse_json(s: str | None) -> Any | None:
    """Port of tryParseJson (llm.ts L287–298). Returns None on failure (never raw text)."""
    if s is None:
        return None
    text = str(s)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"```json\s*([\s\S]*?)```", text) or re.search(
        r"```\s*([\s\S]*?)```", text
    )
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    start = text.find("{")
    arr = text.find("[")
    if start == -1:
        i = arr
    elif arr == -1:
        i = start
    else:
        i = min(start, arr)
    if i >= 0:
        try:
            return json.loads(text[i:])
        except json.JSONDecodeError:
            pass
    return None
