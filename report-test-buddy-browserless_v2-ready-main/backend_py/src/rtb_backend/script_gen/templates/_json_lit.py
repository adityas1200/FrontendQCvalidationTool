from __future__ import annotations

import json
import re
from typing import Any


def json_lit(value: object) -> str:
    """Match ``JSON.stringify`` for template literals (compact arrays/objects)."""
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def json_lit_indented_array(value: list) -> str:
    """``JSON.stringify(arr, null, 4).replace(/\\n/g, '\\n    ')`` in TS assemblers."""
    return json.dumps(value, indent=4, separators=(",", ":")).replace("\n", "\n    ")


def re_sub_literal(
    pattern: str,
    replacement: str,
    string: str,
    *,
    count: int = 0,
    flags: int = 0,
) -> str:
    """``re.sub`` with a fixed replacement — never treat ``\\u`` / backslashes as templates."""
    return re.sub(pattern, lambda _m: replacement, string, count=count, flags=flags)