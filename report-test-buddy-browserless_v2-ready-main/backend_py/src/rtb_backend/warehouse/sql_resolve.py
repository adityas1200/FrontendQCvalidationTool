"""Resolve warehouse SQL filters with Deno parity.

This batch intentionally does not rewrite Lovable-style templates to bind
parameters. The real production protection remains a read-only Snowflake role;
these helpers add local read-only and filter-value rejection before execution.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from rtb_backend.errors import ApiError
from rtb_backend.warehouse.sql_filter import (
    apply_filter_predicate,
    extract_first_table_alias,
    qualify_column,
    strip_sql_comments,
)

_DANGEROUS_FILTER_TOKENS = (";", "--", "/*")


def _json_stringify(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _js_string(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _contains_dangerous_token(value: str) -> bool:
    return any(token in value for token in _DANGEROUS_FILTER_TOKENS)


def _raise_sql_rejected() -> None:
    raise ApiError(400, "sql_rejected")


def _reject_value(value: Any) -> None:
    if value is None:
        return
    if isinstance(value, str):
        if _contains_dangerous_token(value):
            _raise_sql_rejected()
        return
    if isinstance(value, Mapping):
        for child in value.values():
            _reject_value(child)
        return
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for child in value:
            _reject_value(child)
        return
    if _contains_dangerous_token(str(value)):
        _raise_sql_rejected()


def reject_dangerous_filter_values(
    *,
    filters: Mapping[str, Any] | None = None,
    filter_pairs: Any = None,
    where_clause: Any = None,
) -> None:
    """Reject filter/where inputs that can introduce extra SQL syntax."""
    if isinstance(filters, Mapping):
        for value in filters.values():
            _reject_value(value)

    if isinstance(filter_pairs, list):
        for pair in filter_pairs:
            if isinstance(pair, Mapping):
                _reject_value(_js_string(pair.get("value")))

    if isinstance(where_clause, str) and where_clause and _contains_dangerous_token(where_clause):
        _raise_sql_rejected()


def _has_extra_statement_after_semicolon(sql: str, semicolon_index: int) -> bool:
    return bool(sql[semicolon_index + 1 :].strip())


def _reject_non_trailing_semicolon(cleaned_sql: str) -> None:
    in_single = False
    in_double = False
    i = 0
    while i < len(cleaned_sql):
        ch = cleaned_sql[i]
        nxt = cleaned_sql[i + 1] if i + 1 < len(cleaned_sql) else ""
        if in_single:
            if ch == "'" and nxt == "'":
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == '"' and nxt == '"':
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
        if ch == ";":
            if _has_extra_statement_after_semicolon(cleaned_sql, i):
                _raise_sql_rejected()
            return
        i += 1


def assert_readonly_sql(sql: str) -> None:
    """Reject non-read-only SQL and multiple statements before execution."""
    cleaned = strip_sql_comments(sql or "")
    stripped = cleaned.lstrip()
    match = re.match(r"([A-Za-z_][A-Za-z0-9_$]*)", stripped)
    if not match or match.group(1).lower() not in {"select", "with"}:
        _raise_sql_rejected()
    _reject_non_trailing_semicolon(cleaned)


def _top_level_tail_split(body: str) -> tuple[str, str]:
    tail_keywords = ["group by", "order by", "having", "qualify", "limit"]
    lower = body.lower()
    depth = 0
    split_idx = -1
    for i, ch in enumerate(body):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            prev = " " if i == 0 else body[i - 1]
            if not re.match(r"[A-Za-z0-9_]", prev):
                for kw in tail_keywords:
                    if lower.startswith(kw, i):
                        after_i = i + len(kw)
                        after = body[after_i] if after_i < len(body) else None
                        if after is None or not re.match(r"[A-Za-z0-9_]", after):
                            split_idx = i
                            break
                if split_idx >= 0:
                    break
    if split_idx >= 0:
        return body[:split_idx], body[split_idx:]
    return body, ""


def _has_top_level_where(head: str) -> bool:
    depth = 0
    lower = head.lower()
    for i, ch in enumerate(head):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and lower.startswith("where", i):
            prev = " " if i == 0 else head[i - 1]
            after_i = i + 5
            after = head[after_i] if after_i < len(head) else None
            if not re.match(r"[A-Za-z0-9_]", prev) and (
                after is None or not re.match(r"[A-Za-z0-9_]", after)
            ):
                return True
    return False


def _qualify_legacy_where(extra: str, alias: str | None, legacy_wc: str) -> str:
    if not alias or not legacy_wc:
        return extra
    legacy_re = re.compile(
        r'(?<![.A-Za-z0-9_"])("?)([A-Za-z_][A-Za-z0-9_$]*)\1'
        r"(\s*(?:=|<>|!=)\s*'[^']*')",
        re.IGNORECASE,
    )
    return legacy_re.sub(lambda m: f"{qualify_column(m.group(2), alias)}{m.group(3)}", extra)


def resolve_warehouse_sql(
    sql_text: str,
    *,
    filters: Mapping[str, Any] | None = None,
    filter_pairs: Any = None,
    where_clause: str | None = None,
) -> dict[str, str | None]:
    """Resolve ``:name`` substitutions, filter pairs, and legacy where clauses."""
    assert_readonly_sql(sql_text)
    reject_dangerous_filter_values(
        filters=filters,
        filter_pairs=filter_pairs,
        where_clause=where_clause,
    )

    resolved_sql = sql_text
    if isinstance(filters, Mapping) and filters:
        for key, value in filters.items():
            resolved_sql = resolved_sql.replace(f":{key}", _json_stringify(value))

    first_alias = extract_first_table_alias(resolved_sql)

    pairs = filter_pairs if isinstance(filter_pairs, list) else []
    to_append: list[str] = []
    for pair in pairs:
        if not isinstance(pair, Mapping) or not pair.get("be"):
            continue
        applied = apply_filter_predicate(
            resolved_sql,
            str(pair["be"]),
            _js_string(pair.get("value")),
            first_alias,
        )
        resolved_sql = str(applied["sql"])
        if applied["append"]:
            to_append.append(str(applied["append"]))

    legacy_wc = (
        where_clause.strip()
        if not pairs and isinstance(where_clause, str) and where_clause.strip()
        else ""
    )
    if to_append or legacy_wc:
        extra = " AND ".join(part for part in (" AND ".join(to_append), legacy_wc) if part)
        extra = _qualify_legacy_where(extra, first_alias, legacy_wc)

        body = re.sub(r";\s*$", "", resolved_sql.strip())
        head, tail = _top_level_tail_split(body)
        new_head = (
            re.sub(r"\s*$", "", head) + f" AND ({extra}) "
            if _has_top_level_where(head)
            else re.sub(r"\s*$", "", head) + f" WHERE {extra} "
        )
        resolved_sql = new_head + tail

    assert_readonly_sql(resolved_sql)
    return {"resolved_sql": resolved_sql, "filter_table_alias": first_alias}


__all__ = [
    "assert_readonly_sql",
    "reject_dangerous_filter_values",
    "resolve_warehouse_sql",
]
