"""SQL filter helpers ported from the Deno/FE SQL filter implementation."""

from __future__ import annotations

import re
from typing import NamedTuple


SQL_KEYWORDS = {
    "join",
    "inner",
    "left",
    "right",
    "full",
    "cross",
    "natural",
    "outer",
    "where",
    "group",
    "order",
    "having",
    "qualify",
    "limit",
    "on",
    "using",
    "union",
    "intersect",
    "except",
    "fetch",
    "offset",
    "window",
    "pivot",
    "unpivot",
    "sample",
    "tablesample",
    "asof",
    "match_recognize",
    "start",
    "connect",
    "lateral",
    "apply",
    "values",
    "set",
    "into",
    "select",
    "with",
    "by",
    "and",
    "or",
    "not",
    "null",
    "true",
    "false",
    "case",
    "when",
    "then",
    "else",
    "end",
    "between",
    "like",
    "ilike",
    "in",
    "is",
    "as",
    "over",
    "partition",
    "rows",
    "range",
    "unbounded",
    "preceding",
    "following",
    "current",
    "row",
    "asc",
    "desc",
    "nulls",
    "first",
    "last",
    "distinct",
    "all",
    "recursive",
}

_IDENT_START_RE = re.compile(r"[A-Za-z_]")
_IDENT_BODY_RE = re.compile(r"[A-Za-z0-9_$]")
_ASCII_WORD_RE = re.compile(r"[A-Za-z0-9_]")


class _Ident(NamedTuple):
    raw: str
    unquoted: str
    next: int


def _skip_ws(sql: str, i: int) -> int:
    while i < len(sql) and sql[i].isspace():
        i += 1
    return i


def _is_ascii_word(ch: str | None) -> bool:
    return bool(ch and _ASCII_WORD_RE.fullmatch(ch))


def _is_js_non_word(ch: str | None) -> bool:
    return not _is_ascii_word(ch)


def strip_sql_comments(sql: str) -> str:
    """Remove ``--`` line comments and ``/* */`` block comments outside strings."""
    out: list[str] = []
    i = 0
    in_single = False
    in_double = False
    while i < len(sql):
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < len(sql) else ""
        if in_single:
            out.append(ch)
            if ch == "'" and nxt == "'":
                out.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            out.append(ch)
            if ch == '"' and nxt == '"':
                out.append(nxt)
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            out.append(ch)
            i += 1
            continue
        if ch == "-" and nxt == "-":
            i += 2
            while i < len(sql) and sql[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i < len(sql) and not (sql[i] == "*" and i + 1 < len(sql) and sql[i + 1] == "/"):
                i += 1
            i += 2
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _read_ident(sql: str, i: int) -> _Ident | None:
    i = _skip_ws(sql, i)
    if i >= len(sql):
        return None
    if sql[i] == '"':
        j = i + 1
        raw = ['"']
        unquoted: list[str] = []
        while j < len(sql):
            if sql[j] == '"' and j + 1 < len(sql) and sql[j + 1] == '"':
                raw.append('""')
                unquoted.append('"')
                j += 2
                continue
            if sql[j] == '"':
                raw.append('"')
                return _Ident("".join(raw), "".join(unquoted), j + 1)
            raw.append(sql[j])
            unquoted.append(sql[j])
            j += 1
        return None
    if _IDENT_START_RE.fullmatch(sql[i]):
        j = i + 1
        while j < len(sql) and _IDENT_BODY_RE.fullmatch(sql[j]):
            j += 1
        unquoted = sql[i:j]
        return _Ident(unquoted, unquoted, j)
    return None


def find_top_level_keyword(sql: str, keyword: str, from_index: int = 0) -> int:
    lower = sql.lower()
    kw = keyword.lower()
    depth = 0
    in_single = False
    in_double = False
    i = from_index
    while i < len(sql):
        ch = sql[i]
        if in_single:
            if ch == "'" and i + 1 < len(sql) and sql[i + 1] == "'":
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == '"' and i + 1 < len(sql) and sql[i + 1] == '"':
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "(":
            depth += 1
            i += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            i += 1
            continue
        if depth != 0:
            i += 1
            continue
        prev = " " if i == 0 else sql[i - 1]
        if not _is_js_non_word(prev):
            i += 1
            continue
        if not lower.startswith(kw, i):
            i += 1
            continue
        after_i = i + len(kw)
        after = sql[after_i] if after_i < len(sql) else None
        if after is not None and not _is_js_non_word(after):
            i += 1
            continue
        return i
    return -1


def _skip_subquery(sql: str, i: int) -> int:
    i = _skip_ws(sql, i)
    if i >= len(sql) or sql[i] != "(":
        return i
    depth = 0
    in_single = False
    in_double = False
    while i < len(sql):
        ch = sql[i]
        if in_single:
            if ch == "'" and i + 1 < len(sql) and sql[i + 1] == "'":
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == '"' and i + 1 < len(sql) and sql[i + 1] == '"':
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(sql)


def _parse_relation_alias(sql: str, start: int) -> tuple[str | None, int]:
    i = _skip_ws(sql, start)
    table_name: str | None = None

    if i < len(sql) and sql[i] == "(":
        i = _skip_subquery(sql, i)
    else:
        first = _read_ident(sql, i)
        if not first:
            return None, i
        i = first.next
        table_name = first.unquoted
        while True:
            j = _skip_ws(sql, i)
            if j >= len(sql) or sql[j] != ".":
                break
            nxt = _read_ident(sql, j + 1)
            if not nxt:
                break
            i = nxt.next
            table_name = nxt.unquoted

    i = _skip_ws(sql, i)
    as_tok = _read_ident(sql, i)
    if as_tok and as_tok.unquoted.lower() == "as":
        alias = _read_ident(sql, as_tok.next)
        if alias:
            return alias.unquoted, alias.next
        return table_name, as_tok.next
    if as_tok and as_tok.unquoted.lower() not in SQL_KEYWORDS:
        return as_tok.unquoted, as_tok.next
    return table_name, i


def extract_first_table_alias(sql: str) -> str | None:
    """Return the alias or bare table name of the first top-level FROM relation."""
    cleaned = strip_sql_comments(sql)
    from_pos = -1
    with_pos = find_top_level_keyword(cleaned, "with")
    starts_with_with = with_pos >= 0 and _skip_ws(cleaned, 0) == with_pos
    if starts_with_with:
        sel = -1
        idx = 0
        while True:
            p = find_top_level_keyword(cleaned, "select", idx)
            if p < 0:
                break
            sel = p
            idx = p + 6
        if sel >= 0:
            from_pos = find_top_level_keyword(cleaned, "from", sel + 6)
    else:
        from_pos = find_top_level_keyword(cleaned, "from")
    if from_pos < 0:
        from_pos = find_top_level_keyword(cleaned, "from")
    if from_pos < 0:
        return None

    alias, _next = _parse_relation_alias(cleaned, from_pos + 4)
    return alias


def has_multiple_tables(sql: str) -> bool:
    """Return true when the top-level FROM clearly references more than one relation."""
    cleaned = strip_sql_comments(sql)
    from_pos = find_top_level_keyword(cleaned, "from")
    if from_pos < 0:
        return False
    sql_slice = cleaned[from_pos:]
    end = len(sql_slice)
    for kw in (
        "where",
        "group",
        "order",
        "having",
        "qualify",
        "limit",
        "union",
        "intersect",
        "except",
    ):
        p = find_top_level_keyword(sql_slice, kw, 4)
        if p >= 0 and p < end:
            end = p
    from_clause = sql_slice[:end]
    if re.search(r"\bjoin\b", from_clause.lower()):
        return True

    depth = 0
    in_single = False
    in_double = False
    i = 4
    while i < len(from_clause):
        ch = from_clause[i]
        if in_single:
            if ch == "'" and i + 1 < len(from_clause) and from_clause[i + 1] == "'":
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == '"' and i + 1 < len(from_clause) and from_clause[i + 1] == '"':
                i += 2
                continue
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and ch == ",":
            return True
        i += 1
    return False


def is_already_qualified(be: str) -> bool:
    s = be.strip()
    if "." not in s:
        return False
    return bool(
        re.fullmatch(
            r'(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*)\s*\.\s*(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*)',
            s,
        )
    )


def _unquote_identifier(value: str) -> str:
    return re.sub(r'^"|"$', "", value).replace('""', '"')


def _quote_identifier(value: str) -> str:
    return f'"{value.replace(chr(34), chr(34) + chr(34))}"'


def qualify_column(be: str, alias: str | None) -> str:
    col = (be or "").strip()
    if not col:
        return col
    if is_already_qualified(col):
        return col
    c = _unquote_identifier(col)
    if not alias:
        return _quote_identifier(c)
    a = _unquote_identifier(alias)
    return f"{_quote_identifier(a)}.{_quote_identifier(c)}"


def _ends_with_as_keyword(prefix: str) -> bool:
    return bool(re.search(r"(^|[\s(,])as\s*$", prefix, re.IGNORECASE))


def qualify_bare_column_refs(sql: str, column: str, alias: str) -> str:
    """Qualify top-level bare refs to ``column`` while skipping literals/aliases."""
    col = _unquote_identifier(column)
    if not col or not alias:
        return sql
    replacement = qualify_column(col, alias)

    out: list[str] = []
    i = 0
    depth = 0
    in_single = False

    while i < len(sql):
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < len(sql) else ""

        if in_single:
            out.append(ch)
            if ch == "'" and nxt == "'":
                out.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue

        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
            continue
        if ch == "(":
            depth += 1
            out.append(ch)
            i += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            out.append(ch)
            i += 1
            continue

        if ch == '"' and depth == 0:
            j = i + 1
            unquoted: list[str] = []
            while j < len(sql):
                if sql[j] == '"' and j + 1 < len(sql) and sql[j + 1] == '"':
                    unquoted.append('"')
                    j += 2
                    continue
                if sql[j] == '"':
                    break
                unquoted.append(sql[j])
                j += 1
            if j < len(sql) and "".join(unquoted).lower() == col.lower():
                prev = out[-1] if out else " "
                if prev != "." and not _ends_with_as_keyword("".join(out)):
                    out.append(replacement)
                    i = j + 1
                    continue
            out.append(sql[i : j + 1])
            i = j + 1
            continue
        if ch == '"':
            out.append(ch)
            i += 1
            while i < len(sql):
                out.append(sql[i])
                if sql[i] == '"' and i + 1 < len(sql) and sql[i + 1] == '"':
                    out.append(sql[i + 1])
                    i += 2
                    continue
                if sql[i] == '"':
                    i += 1
                    break
                i += 1
            continue

        if depth == 0 and _IDENT_START_RE.fullmatch(ch):
            j = i + 1
            while j < len(sql) and _IDENT_BODY_RE.fullmatch(sql[j]):
                j += 1
            word = sql[i:j]
            if word.lower() == col.lower():
                prev = out[-1] if out else " "
                if (
                    prev != "."
                    and not _is_ascii_word(prev)
                    and not _ends_with_as_keyword("".join(out))
                ):
                    out.append(replacement)
                    i = j
                    continue
            out.append(word)
            i = j
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def apply_filter_predicate(
    sql: str,
    be: str,
    value: str,
    alias: str | None,
) -> dict[str, str | None]:
    """Apply a filter value and return updated SQL plus a predicate to append."""

    def esc_sql(s: str) -> str:
        return str(s).replace("'", "''")

    be_s = str(be)
    if "." in be_s:
        bare_col = re.sub(r"^.*\.", "", be_s)
        bare_col = re.sub(r'^"|"$', "", bare_col)
    else:
        bare_col = re.sub(r'^"|"$', "", be_s)
    qualified = qualify_column(be_s, alias)

    escaped_col = re.escape(bare_col)
    pred_re = re.compile(
        rf'(?<![.A-Za-z0-9_])(?:"{escaped_col}"|(?<![A-Za-z0-9_]){escaped_col}(?![A-Za-z0-9_]))'
        rf"(\s*(?:=|<>|!=)\s*)'([^']*)'",
        re.IGNORECASE,
    )
    replaced = False

    def repl(match: re.Match[str]) -> str:
        nonlocal replaced
        replaced = True
        return f"{qualified}{match.group(1)}'{esc_sql(value)}'"

    next_sql = pred_re.sub(repl, sql)

    if alias and (has_multiple_tables(next_sql) or has_multiple_tables(sql)):
        next_sql = qualify_bare_column_refs(next_sql, bare_col, alias)

    return {
        "sql": next_sql,
        "append": None if replaced else f"{qualified} = '{esc_sql(value)}'",
    }


# JS-style aliases ease direct parity checks against the source names.
stripSqlComments = strip_sql_comments
findTopLevelKeyword = find_top_level_keyword
extractFirstTableAlias = extract_first_table_alias
hasMultipleTables = has_multiple_tables
isAlreadyQualified = is_already_qualified
qualifyColumn = qualify_column
qualifyBareColumnRefs = qualify_bare_column_refs
applyFilterPredicate = apply_filter_predicate


__all__ = [
    "apply_filter_predicate",
    "applyFilterPredicate",
    "extract_first_table_alias",
    "extractFirstTableAlias",
    "find_top_level_keyword",
    "findTopLevelKeyword",
    "has_multiple_tables",
    "hasMultipleTables",
    "is_already_qualified",
    "isAlreadyQualified",
    "qualify_bare_column_refs",
    "qualifyBareColumnRefs",
    "qualify_column",
    "qualifyColumn",
    "strip_sql_comments",
    "stripSqlComments",
]
