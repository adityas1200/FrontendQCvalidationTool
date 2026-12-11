from __future__ import annotations

from pathlib import Path

SCRIPT_GEN_ROOT = Path(__file__).resolve().parents[1]
FILTER_CORE_JS_PATH = SCRIPT_GEN_ROOT / "filter_core.js"
REFERENCES_DIR = SCRIPT_GEN_ROOT / "references"


def read_packaged_text(path: Path) -> str:
    """Read packaged asset bytes as UTF-8 without newline translation.

    Deno ``readTextFile`` keeps CRLF; Python ``Path.read_text`` would convert
    ``\\r\\n`` → ``\\n`` and accidentally make ``assembleTrendCheckScript`` succeed.
    """
    return path.read_bytes().decode("utf-8")