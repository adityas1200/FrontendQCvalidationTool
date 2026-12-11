from __future__ import annotations

import re

from rtb_backend.script_gen.templates._paths import FILTER_CORE_JS_PATH, read_packaged_text

FILTER_CORE_START = "// @@RTB_FILTER_CORE_START@@"
FILTER_CORE_END = "// @@RTB_FILTER_CORE_END@@"


def load_filter_core_js() -> str:
    return read_packaged_text(FILTER_CORE_JS_PATH)


def inject_filter_core(src: str) -> str:
    start = src.find(FILTER_CORE_START)
    end = src.find(FILTER_CORE_END)
    if start == -1 or end == -1 or end < start:
        return src
    core = load_filter_core_js()
    return src[:start] + core + src[end + len(FILTER_CORE_END) :]


def has_filter_core(code: str) -> bool:
    standard = "__rtbCheckErrorDialog" in code and "FILTER_NOT_APPLIED" in code
    record_frame = (
        "@@RTB_RECORD_COUNT_FRAME_CORE@@" in code
        and "const tryFrame = frame" in code
        and "resultFrame" in code
    )
    return standard or record_frame