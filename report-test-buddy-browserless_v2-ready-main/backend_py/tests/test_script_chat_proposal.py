from __future__ import annotations

import pytest

from rtb_backend.script_chat.proposal import (
    apply_script_edits,
    build_script_proposal,
    can_apply_script_proposal,
    excerpt_script_for_chat,
    get_script_helper,
    lookup_script_snippets,
    parse_conversation_store,
    write_conversation_store,
)


@pytest.fixture(autouse=True)
def clean_auth_tables() -> None:
    """Override the suite DB fixture; these parity tests are pure unit tests."""


# --- parseConversationStore / writeConversationStore ---


def test_conversation_store_reads_legacy_array_as_main() -> None:
    legacy = [{"role": "user", "content": "hi"}]
    assert parse_conversation_store(legacy) == {"main": legacy, "reference": []}


def test_conversation_store_reads_v2_threads() -> None:
    store = {"v": 2, "threads": {"main": ["m"], "reference": ["r"]}}
    assert parse_conversation_store(store) == {"main": ["m"], "reference": ["r"]}


def test_conversation_store_invalid_thread_shapes_empty() -> None:
    assert parse_conversation_store(None) == {"main": [], "reference": []}
    assert parse_conversation_store({"threads": {"main": "bad"}}) == {
        "main": [],
        "reference": [],
    }
    assert parse_conversation_store({}) == {"main": [], "reference": []}


def test_write_conversation_store_preserves_other_thread() -> None:
    previous = {"v": 2, "threads": {"main": ["old-main"], "reference": ["old-ref"]}}
    assert write_conversation_store(previous, "reference", ["new-ref"]) == {
        "v": 2,
        "threads": {"main": ["old-main"], "reference": ["new-ref"]},
    }
    assert write_conversation_store(previous, "main", ["new-main"]) == {
        "v": 2,
        "threads": {"main": ["new-main"], "reference": ["old-ref"]},
    }


def test_write_conversation_store_from_legacy_updates_main_only() -> None:
    legacy = [{"role": "user", "parts": []}]
    written = write_conversation_store(legacy, "main", [{"role": "assistant"}])
    assert written == {
        "v": 2,
        "threads": {"main": [{"role": "assistant"}], "reference": []},
    }


# --- buildScriptProposal / canApplyScriptProposal ---


def test_build_script_proposal_rejects_empty_code() -> None:
    with pytest.raises(ValueError, match="The proposed script is empty."):
        build_script_proposal("   ", "empty", "base")


def test_build_script_proposal_rejects_no_changes() -> None:
    with pytest.raises(ValueError, match="The proposed script has no changes."):
        build_script_proposal("  base\n", "same", "base")


def test_can_apply_script_proposal_requires_base_code_match() -> None:
    base = "const x = 1;\n"
    proposal = build_script_proposal("const x = 2;\n", "fix", base)
    assert can_apply_script_proposal(proposal, base) is True
    assert can_apply_script_proposal(proposal, "const x = 2;\n") is False
    assert can_apply_script_proposal(proposal, "const x = 1;") is False


# --- applyScriptEdits: matching / happy path ---


def test_apply_script_edits_happy_path_returns_proposal_fields() -> None:
    base = "async function run() {\n  return 1;\n}\n"
    proposal = apply_script_edits(
        base,
        [{"original": "return 1;", "replacement": "return 2;"}],
        "Return the fixed value.",
    )
    assert proposal == {
        "code": "async function run() {\n  return 2;\n}\n",
        "explanation": "Return the fixed value.",
        "baseCode": base,
    }


def test_apply_script_edits_rejects_empty_original() -> None:
    with pytest.raises(ValueError, match="Each correction needs a non-empty original string."):
        apply_script_edits("const x = 1;", [{"original": "", "replacement": "const x = 2;"}], "bad")


def test_apply_script_edits_rejects_zero_matches() -> None:
    with pytest.raises(ValueError, match="Edit matched 0 places in the live editor script"):
        apply_script_edits(
            "const x = 1;",
            [{"original": "const y = 1;", "replacement": "const y = 2;"}],
            "bad",
        )


def test_apply_script_edits_rejects_multiple_matches() -> None:
    with pytest.raises(ValueError, match="Edit matched 2 places \\(need exactly 1\\)"):
        apply_script_edits(
            "const x = 1;\nconst x = 1;",
            [{"original": "const x = 1;", "replacement": "const x = 2;"}],
            "bad",
        )


def test_apply_script_edits_crlf_lf_variant_single_match() -> None:
    base = "line one\r\nline two\r\n"
    proposal = apply_script_edits(
        base,
        [{"original": "line one\nline two", "replacement": "line one\r\nline TWO"}],
        "normalize",
    )
    assert proposal["code"] == "line one\r\nline TWO\r\n"
    assert proposal["baseCode"] == base


# --- assertExtractionSafeEdits via applyScriptEdits ---


@pytest.mark.parametrize(
    "token",
    [
        "@@RTB_FILTER_CORE",
        "applyFiltersVerified",
        "__rtbCheckErrorDialog",
        "__rtbReadFilter",
    ],
)
def test_apply_script_edits_rejects_invented_filter_core(token: str) -> None:
    with pytest.raises(
        ValueError,
        match="Rejected edit: do not inject a new filter-core block",
    ):
        apply_script_edits(
            "const marker = 1;",
            [{"original": "const marker = 1;", "replacement": f"const marker = 1; {token}();"}],
            "bad",
        )


@pytest.mark.parametrize(
    "replacement",
    [
        "return { skipped: true, reason: 'label_not_found' };",
        "console.warn('verification failed, continuing');",
        "console.warn('Filter Team not found on page, skipping');",
    ],
)
def test_apply_script_edits_rejects_softened_filter_failures(replacement: str) -> None:
    with pytest.raises(
        ValueError,
        match="Rejected edit: do not skip Label not found or continue after FILTER_NOT_APPLIED",
    ):
        apply_script_edits(
            "function selectByLabel() {\n  throw new Error('missing');\n}",
            [{"original": "throw new Error('missing');", "replacement": replacement}],
            "bad",
        )


def test_apply_script_edits_does_not_reject_soft_skip_when_already_in_base() -> None:
    base = "console.warn('verification failed, continuing');\nconst x = 1;\n"
    proposal = apply_script_edits(
        base,
        [{"original": "const x = 1;", "replacement": "const x = 2;"}],
        "ok",
    )
    assert "verification failed, continuing" in proposal["code"]


def test_apply_script_edits_rejects_removed_strict_scrape_once_abort() -> None:
    base = """
async function scrapeOnce() {
  const applied = await applyOne();
  let filterFailed = false;
  if (!applied || applied.ok === false) {
    filterFailed = true;
    break;
  }
}
"""
    replacement = """
async function scrapeOnce() {
  const applied = await applyOne();
  console.log(applied);
}
"""
    with pytest.raises(
        ValueError,
        match="Rejected edit: do not remove the strict scrapeOnce abort",
    ):
        apply_script_edits(
            base,
            [{"original": base.strip(), "replacement": replacement.strip()}],
            "bad",
        )


def test_apply_script_edits_rejects_removed_referenced_geo_order_key() -> None:
    base = """
const GEO_ORDER = ['team', 'territory', 'brand'];
const FILTERS = {
  'territory': 'North',
};
await apply(filters['territory']);
"""
    next_code = """
const GEO_ORDER = ['team', 'brand'];
const FILTERS = {
  'territory': 'North',
};
await apply(filters['territory']);
"""
    with pytest.raises(
        ValueError,
        match=(
            "Rejected edit: do not remove territory from GEO_ORDER while "
            "this script still applies those filter keys"
        ),
    ):
        apply_script_edits(
            base,
            [{"original": base.strip(), "replacement": next_code.strip()}],
            "bad",
        )


# --- getScriptHelper ---


def test_get_script_helper_found_const_async() -> None:
    code = """
const selectByLabel = async (label) => {
  return { label };
};

function scrapeOnce() {
  return selectByLabel('Team');
}
"""
    helper = get_script_helper(code, "selectByLabel")
    assert helper["found"] is True
    assert helper["truncated"] is False
    assert helper["helper"].startswith("const selectByLabel")
    assert helper["helper"].endswith("};")
    assert helper["start"] >= 0
    assert helper["end"] > helper["start"]


def test_get_script_helper_not_found() -> None:
    result = get_script_helper("const x = 1;", "missingHelper")
    assert result["found"] is False
    assert result["helper"] == ""
    assert 'Helper "missingHelper" not found' in result["message"]


def test_get_script_helper_name_required() -> None:
    result = get_script_helper("const x = 1;", " ")
    assert result["found"] is False
    assert result["message"] == "helper name required"


def test_get_script_helper_truncated_when_block_exceeds_max_chars() -> None:
    body = "x" * 500
    code = f"function bigHelper() {{\n  return '{body}';\n}}\n"
    result = get_script_helper(code, "bigHelper", max_chars=80)
    assert result["found"] is True
    assert result["truncated"] is True
    assert len(result["helper"]) == 80
    assert "returned first 80" in result["message"]


def test_get_script_helper_unbalanced_braces_truncated_slice() -> None:
    code = "function broken() {\n  if (true) {\n"
    result = get_script_helper(code, "broken", max_chars=200)
    assert result["found"] is True
    assert result["truncated"] is True
    assert result["end"] == -1
    assert result["message"] == "Unbalanced braces; returning a truncated slice."


# --- lookupScriptSnippets ---


def test_lookup_script_snippets_case_insensitive_fallback() -> None:
    code = "function scrapeOnce() {}\n"
    hits = lookup_script_snippets(code, "SCRAPEONCE")
    assert hits["query"] == "SCRAPEONCE"
    assert len(hits["hits"]) == 1
    assert hits["hits"][0]["index"] == code.index("scrapeOnce")
    assert "function scrapeOnce" in hits["hits"][0]["snippet"]


def test_lookup_script_snippets_respects_max_hits() -> None:
    code = "aa aa aa aa"
    hits = lookup_script_snippets(code, "aa", max_hits=2)
    assert len(hits["hits"]) == 2


def test_lookup_script_snippets_short_query_returns_empty() -> None:
    assert lookup_script_snippets("hello", "a") == {"query": "a", "hits": []}


def test_lookup_script_snippets_wide_window_for_select_by_label() -> None:
    pad = " " * 3000
    marker = "selectByLabel"
    code = f"{pad}markerxy{pad}{marker}{pad}"
    narrow = lookup_script_snippets(code, "markerxy", window_chars=1_200, max_hits=1)
    wide = lookup_script_snippets(code, "selectByLabel", window_chars=1_200, max_hits=1)
    narrow_len = len(narrow["hits"][0]["snippet"])
    wide_len = len(wide["hits"][0]["snippet"])
    assert narrow_len < wide_len
    assert wide_len >= 3_800
    assert narrow_len <= 1_500


# --- excerptScriptForChat ---


def test_excerpt_script_for_chat_short_not_truncated() -> None:
    code = "export default async () => {};\n"
    out = excerpt_script_for_chat(code, max_chars=12_000)
    assert out == {"text": code, "truncated": False, "original_bytes": len(code)}


def test_excerpt_script_for_chat_long_is_truncated() -> None:
    filler = "z" * 20_000
    code = f"head-{filler}-selectByLabel-{filler}-tail"
    out = excerpt_script_for_chat(code, max_chars=12_000)
    assert out["truncated"] is True
    assert out["original_bytes"] == len(code)
    assert len(out["text"]) <= 12_000 + 500  # comment wrappers may add a little
    assert "head-" in out["text"]
    assert "selectByLabel" in out["text"]