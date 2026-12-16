"""Job kind ``warehouse_sql`` — run-warehouse-sql (#8).

Exact Deno resolved_sql parity via sql_resolve (no bind rewrite this batch).
Results capped 1 MiB / 100 rows; purge this kind after 1 day (T6).
Never log SQL, rows, account, user, or driver text.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from rtb_backend.auth.rate_limit import SlidingWindowRateLimiter
from rtb_backend.db import session_scope
from rtb_backend.errors import ApiError
from rtb_backend.json_codec import json_dumps, normalize_warehouse_result
from rtb_backend.jobs.payload import assert_payload_ids_only
from rtb_backend.jobs.service import enqueue_job
from rtb_backend.warehouse.probe import (
    classify_snowflake_error,
    _build_connect_params,
    _load_saved_connector,
    _resolve_auth_mode,
)
from rtb_backend.warehouse.sql_resolve import (
    reject_dangerous_filter_values,
    resolve_warehouse_sql,
)

_log = logging.getLogger("rtb.jobs.warehouse_sql")

STATEMENT_TIMEOUT_S = 60.0
RESULT_BYTES_MAX = 1 * 1024 * 1024  # 1 MiB
RESULT_ROWS_MAX = 100
WAREHOUSE_SQL_RETENTION_DAYS = 1

_sql_limiter = SlidingWindowRateLimiter(10, 60)

# Pytest injects a fake — never dial Snowflake in tests.
_SQL_OVERRIDE: Callable[..., dict[str, Any]] | None = None


def clear_warehouse_sql_limiter() -> None:
    _sql_limiter.clear()


def allow_warehouse_sql(actor_key: str) -> bool:
    return _sql_limiter.allow(actor_key)


def set_snowflake_sql_override(fn: Callable[..., dict[str, Any]] | None) -> None:
    global _SQL_OVERRIDE
    _SQL_OVERRIDE = fn


def _fingerprint(parts: dict[str, Any]) -> str:
    blob = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def enqueue_warehouse_sql(
    db: Session,
    *,
    scenario_id: UUID | str,
    created_by: UUID | str,
    sql: str | None = None,
    sql_template_id: str | None = None,
    filters: dict[str, Any] | None = None,
    filter_pairs: list[dict[str, Any]] | None = None,
    where_clause: str | None = None,
    limit: int | None = None,
) -> UUID:
    sid = str(scenario_id)
    row = db.execute(
        text("SELECT id FROM public.scenarios WHERE id = CAST(:id AS uuid)"),
        {"id": sid},
    ).first()
    if not row:
        raise ApiError(404, "not_found")

    top_n = max(1, min(int(limit) if limit is not None else 5, RESULT_ROWS_MAX))
    sql_text = (sql or "").strip()
    tpl_id = str(sql_template_id).strip() if sql_template_id else None

    if not sql_text and not tpl_id:
        raise ApiError(400, "invalid_input")

    # Reject dangerous values at enqueue (before job / network).
    reject_dangerous_filter_values(
        filters=filters, filter_pairs=filter_pairs, where_clause=where_clause
    )

    payload: dict[str, Any] = {
        "scenario_id": sid,
        "limit": top_n,
    }
    if tpl_id:
        payload["sql_template_id"] = tpl_id
    if sql_text:
        # Inline SQL allowed for parity; never log it.
        payload["sql"] = sql_text[:200_000]
    if isinstance(filters, dict) and filters:
        payload["filters"] = filters
    if isinstance(filter_pairs, list) and filter_pairs:
        payload["filter_pairs"] = [
            {
                "be": str(p.get("be") or ""),
                "value": str(p.get("value") if p.get("value") is not None else ""),
            }
            for p in filter_pairs
            if isinstance(p, dict) and p.get("be")
        ]
    if isinstance(where_clause, str) and where_clause.strip():
        payload["where_clause"] = where_clause.strip()[:8_000]

    assert_payload_ids_only(payload)
    fp = _fingerprint(
        {
            "tpl": tpl_id or "",
            "sql": payload.get("sql") or "",
            "filters": payload.get("filters") or {},
            "pairs": payload.get("filter_pairs") or [],
            "where": payload.get("where_clause") or "",
            "limit": top_n,
        }
    )
    return enqueue_job(
        db,
        kind="warehouse_sql",
        payload=payload,
        created_by=created_by,
        dedupe_key=f"warehouse_sql:{sid}:{tpl_id or 'inline'}:{fp}",
    )


def purge_warehouse_sql_jobs(
    db: Session,
    *,
    retention_days: int = WAREHOUSE_SQL_RETENTION_DAYS,
    batch_size: int = 200,
) -> int:
    """T6: purge warehouse_sql terminal jobs after 1 day (separate from 30-day retention)."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    rows = db.execute(
        text(
            """
            DELETE FROM public.worker_jobs
            WHERE id IN (
              SELECT id FROM public.worker_jobs
              WHERE kind = 'warehouse_sql'
                AND status IN ('succeeded', 'failed', 'cancelled', 'failed_interrupted')
                AND finished_at IS NOT NULL
                AND finished_at < CAST(:cutoff AS timestamptz)
              ORDER BY finished_at
              LIMIT :lim
            )
            RETURNING id
            """
        ),
        {"cutoff": cutoff.isoformat(), "lim": batch_size},
    ).fetchall()
    n = len(rows)
    if n:
        _log.info("warehouse_sql_jobs_purged count=%s retention_days=%s", n, retention_days)
    return n


def _load_sql_template(db: Session, template_id: str) -> tuple[str, str | None]:
    row = db.execute(
        text(
            """
            SELECT name, sql_text FROM public.sql_templates
            WHERE id = CAST(:id AS uuid)
            """
        ),
        {"id": template_id},
    ).mappings().first()
    if not row:
        raise ApiError(404, "not_found")
    return str(row["sql_text"] or ""), row.get("name")


def _resolve_connector(db: Session, scenario_id: str) -> dict[str, Any] | None:
    """Prefer report's warehouse_connector_id; else latest connector (parity + Mayank risk T5)."""
    sc = db.execute(
        text(
            """
            SELECT r.warehouse_connector_id
            FROM public.scenarios s
            JOIN public.reports r ON r.id = s.report_id
            WHERE s.id = CAST(:sid AS uuid)
            """
        ),
        {"sid": scenario_id},
    ).mappings().first()
    conn_id = sc.get("warehouse_connector_id") if sc else None
    if conn_id:
        try:
            return _load_saved_connector(db, conn_id)
        except ApiError:
            pass
    latest = db.execute(
        text(
            """
            SELECT id FROM public.warehouse_connectors
            ORDER BY created_at DESC NULLS LAST
            LIMIT 1
            """
        )
    ).first()
    if not latest:
        return None
    try:
        return _load_saved_connector(db, latest[0])
    except ApiError:
        return None


def _cap_result(result: dict[str, Any]) -> dict[str, Any]:
    rows = result.get("rows")
    if isinstance(rows, list) and len(rows) > RESULT_ROWS_MAX:
        result = {**result, "rows": rows[:RESULT_ROWS_MAX], "row_count": min(
            int(result.get("row_count") or len(rows)), RESULT_ROWS_MAX
        )}
    blob = json_dumps(result, separators=(",", ":"))
    if len(blob.encode("utf-8")) <= RESULT_BYTES_MAX:
        return result
    # Drop rows until under cap; keep meta.
    slim = {k: v for k, v in result.items() if k != "rows"}
    slim["rows"] = []
    slim["truncated"] = True
    kept: list[Any] = []
    src_rows = result.get("rows") if isinstance(result.get("rows"), list) else []
    for row in src_rows:
        trial = {**slim, "rows": kept + [row]}
        if len(json_dumps(trial, separators=(",", ":")).encode("utf-8")) > RESULT_BYTES_MAX:
            break
        kept.append(row)
    slim["rows"] = kept
    slim["row_count"] = len(kept)
    return slim


def _real_snowflake_query(*, params: dict[str, Any], sql: str, limit: int) -> dict[str, Any]:
    """Execute read-only SQL. Sets MULTI_STATEMENT_COUNT=1. Never logs SQL/rows."""
    import snowflake.connector

    temp_path: str | None = None
    connect_kwargs = dict(params)
    pem = connect_kwargs.pop("private_key_pem", None)
    passphrase = connect_kwargs.pop("private_key_passphrase", None)
    # Session param: single statement only (T4).
    session_params = dict(connect_kwargs.pop("session_parameters", {}) or {})
    session_params["MULTI_STATEMENT_COUNT"] = 1
    connect_kwargs["session_parameters"] = session_params
    conn = None
    cur = None
    try:
        if pem:
            fd, temp_path = tempfile.mkstemp(suffix=".p8", prefix="rtb_sf_")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(pem)
            connect_kwargs["private_key_file"] = temp_path
            if passphrase:
                connect_kwargs["private_key_file_pwd"] = passphrase

        conn = snowflake.connector.connect(**connect_kwargs)
        cur = conn.cursor()
        # Defense in depth: also set on cursor session if supported.
        try:
            cur.execute("ALTER SESSION SET MULTI_STATEMENT_COUNT = 1")
        except Exception:
            pass
        cur.execute(sql)
        colnames = [d[0] for d in (cur.description or [])]
        fetched = cur.fetchmany(limit)
        # Snowflake connector values (Decimal/date/datetime) differ from Deno REST
        # rowset JSON. Normalize at the connector boundary before any result path sees them.
        rows = [normalize_warehouse_result(dict(zip(colnames, r))) for r in fetched]
        scalar = None
        if len(rows) == 1 and len(colnames) == 1:
            scalar = rows[0].get(colnames[0])
        return normalize_warehouse_result({
            "ok": True,
            "columns": colnames,
            "rows": rows,
            "row_count": len(rows),
            "scalar": scalar,
        })
    except Exception as exc:
        code = classify_snowflake_error(exc)
        _log.info("warehouse_sql_query_failed error=%s", code)
        return {"ok": False, "error": code}
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def _execute_sql(params: dict[str, Any], sql: str, limit: int) -> dict[str, Any]:
    if _SQL_OVERRIDE is not None:
        return _SQL_OVERRIDE(params=params, sql=sql, limit=limit)
    return _real_snowflake_query(params=params, sql=sql, limit=limit)


def run_warehouse_sql(
    db: Session,
    *,
    scenario_id: UUID | str | None = None,
    sql: str | None = None,
    sql_template_id: str | None = None,
    filters: dict[str, Any] | None = None,
    filter_pairs: list[dict[str, Any]] | None = None,
    where_clause: str | None = None,
    limit: int | None = None,
    connector: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """T8: direct helper for orchestrate (#11) — no HTTP hop.

    Returns Deno-shaped soft result: {ok, ...} or {ok:false, error:<code>}.
    Never raises Snowflake driver text; may raise ApiError for authz/not_found.
    """
    top_n = max(1, min(int(limit) if limit is not None else 5, RESULT_ROWS_MAX))

    template_name: str | None = None
    sql_text = (sql or "").strip()
    if not sql_text and sql_template_id:
        sql_text, template_name = _load_sql_template(db, str(sql_template_id))
    if not sql_text:
        return {"ok": False, "error": "invalid_input"}

    # Resolve filters → exact Deno SQL (T2); readonly + value hardening raise sql_rejected (T3/T4).
    try:
        resolved = resolve_warehouse_sql(
            sql_text,
            filters=filters,
            filter_pairs=filter_pairs,
            where_clause=where_clause,
        )
    except ApiError as e:
        return {"ok": False, "error": e.error}
    resolved_sql = resolved["resolved_sql"]
    first_alias = resolved.get("filter_table_alias")

    conn = connector
    if conn is None and scenario_id:
        conn = _resolve_connector(db, str(scenario_id))
    if not conn:
        return {
            "ok": False,
            "error": "no_connector",
            "resolved_sql": resolved_sql,
            "filter_table_alias": first_alias,
        }

    auth_mode = _resolve_auth_mode(conn)
    built = _build_connect_params(conn, auth_mode=auth_mode)
    if built.get("ok") is False:
        return {
            **built,
            "resolved_sql": resolved_sql,
            "filter_table_alias": first_alias,
            "connector": conn.get("name"),
            "template_name": template_name,
            "auth_mode": built.get("auth_mode") or auth_mode,
        }

    params = built["_params"]
    auth_mode = built["_auth_mode"]

    def _call() -> dict[str, Any]:
        try:
            return _execute_sql(params, resolved_sql, top_n)
        except Exception:
            _log.info("warehouse_sql_execute_failed")
            return {"ok": False, "error": "network_failed"}

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        fut = pool.submit(_call)
        try:
            qres = fut.result(timeout=STATEMENT_TIMEOUT_S)
        except FuturesTimeout:
            qres = {"ok": False, "error": "timeout"}
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        params.clear()

    if not qres.get("ok"):
        return {
            "ok": False,
            "error": qres.get("error") or "network_failed",
            "source": "snowflake",
            "auth_mode": auth_mode,
            "connector": conn.get("name"),
            "template_name": template_name,
            "resolved_sql": resolved_sql,
            "filter_table_alias": first_alias,
        }

    out = {
        "ok": True,
        "source": "snowflake",
        "auth_mode": auth_mode,
        "connector": conn.get("name"),
        "template_name": template_name,
        "resolved_sql": resolved_sql,
        "filter_table_alias": first_alias,
        "columns": qres.get("columns") or [],
        "row_count": qres.get("row_count") if qres.get("row_count") is not None else 0,
        "rows": qres.get("rows") or [],
        "scalar": qres.get("scalar"),
    }
    # Overrides used by tests/manual paths can also carry connector-native values.
    return _cap_result(normalize_warehouse_result(out))


def handle_warehouse_sql(job: dict) -> tuple[str, str | None, str | None]:
    payload = job.get("payload") or {}
    sid = payload.get("scenario_id")
    if not sid:
        return "failed", None, "invalid_job_payload"
    try:
        assert_payload_ids_only(payload)
    except ApiError:
        return "failed", None, "job_payload_secret_key"

    db = session_scope()
    try:
        try:
            result = run_warehouse_sql(
                db,
                scenario_id=sid,
                sql=payload.get("sql") if isinstance(payload.get("sql"), str) else None,
                sql_template_id=payload.get("sql_template_id"),
                filters=payload.get("filters") if isinstance(payload.get("filters"), dict) else None,
                filter_pairs=payload.get("filter_pairs")
                if isinstance(payload.get("filter_pairs"), list)
                else None,
                where_clause=payload.get("where_clause")
                if isinstance(payload.get("where_clause"), str)
                else None,
                limit=payload.get("limit"),
            )
        except ApiError as e:
            # Hard reject codes (sql_rejected, not_found, …)
            return "failed", None, e.error

        # Soft warehouse shape lives on the job result (never log contents).
        ref = json_dumps(result, separators=(",", ":"))
        if len(ref.encode("utf-8")) > RESULT_BYTES_MAX:
            result = _cap_result(result)
            ref = json_dumps(result, separators=(",", ":"))
            if len(ref.encode("utf-8")) > RESULT_BYTES_MAX:
                ref = json.dumps(
                    {
                        "ok": bool(result.get("ok")),
                        "error": result.get("error") or "result_too_large",
                        "truncated": True,
                    },
                    separators=(",", ":"),
                )
        # Soft-fail connector/auth still "succeeded" so FE can read ok:false (Deno HTTP 200).
        if result.get("ok") is False and result.get("error") == "sql_rejected":
            return "failed", None, "sql_rejected"
        return "succeeded", ref, None
    except Exception:
        _log.exception("handle_warehouse_sql_failed")
        try:
            db.rollback()
        except Exception:
            pass
        return "failed", None, "warehouse_sql_handler_error"
    finally:
        db.close()
