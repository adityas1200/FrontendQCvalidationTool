# Plan: §7 #6 `agent-scenarios` + #8 `run-warehouse-sql`

**Status:** BUILT (T1–T8 amendments applied).  
**Rules:** local Postgres `:55432` / `rtb` + `rtb_test` only; nothing to RDS/AWS until approved; no commit; never print secrets.  
**E8:** Generate scenarios + Run SQL ungated; Run suite / orchestrate / other ACTIONS stay gated.

---

## Amendments vs original plan

| ID | Amendment |
|---|---|
| **T1** | Not whole-batch reject. Validate each AI row; invalid → `skipped[{title, error_code}]`; valid rows insert in **one** transaction. Result `{inserted, generated, skipped, generated_titles}`. Cap 8. |
| **T2** | Exact Deno SQL parity via `_shared/resolve-warehouse-sql.ts` + `sql-filter.ts` (fixture gen imports those — no re-impl). **30** golden fixtures. **No bind rewrite this batch** — later step needs Lovable backup templates. |
| **T3** | Reject filter values / `where_clause` containing `;` / `--` / `/*` → `sql_rejected`; quote escape `'` → `''` unchanged. |
| **T4** | Read-only: single statement (`MULTI_STATEMENT_COUNT=1`) + first keyword `SELECT`/`WITH` before network. **Mayank:** real protection = read-only Snowflake role per connector. |
| **T5** | Keep “no report connector → latest connector” fallback for parity. **Mayank risk:** cross-report connector bleed. |
| **T6** | Cap results 1 MiB / 100 rows on job; purge `warehouse_sql` jobs after **1 day** (separate from 30-day retention). Never log SQL/rows. |
| **T7** | `persistWarehouseExpected` was supabase (`ScenarioDetail.tsx`); now RTB path uses `GET …/run-results` + `POST …/results/sync`. |
| **T8** | `run_warehouse_sql(db, …)` callable by orchestrate (#11) with no HTTP hop. |

---

## Endpoints

| Method | Path | Kind |
|---|---|---|
| `POST` | `/api/v1/reports/{report_id}/generate-scenarios` | enqueue `scenarios` |
| `POST` | `/api/v1/scenarios/{id}/run-sql` | enqueue `warehouse_sql` |
| `GET` | `/api/v1/scenarios/{id}/run-results?run_id=` | T7 list for persist |
| `GET` | `/api/v1/jobs/{id}` | poll (existing) |

---

## Files

| Area | Paths |
|---|---|
| SQL parity | `warehouse/sql_filter.py`, `warehouse/sql_resolve.py`, `tests/fixtures/sql_resolve_parity.json`, `scripts/gen-sql-resolve-fixtures.mjs`, `tests/test_sql_resolve_parity.py` |
| #6 | `jobs/scenarios_gen.py`, screens route generate-scenarios, `tests/test_scenarios_gen.py` |
| #8 | `jobs/warehouse_sql.py` (`run_warehouse_sql`, purge 1d), scenarios route run-sql, `tests/test_warehouse_sql.py` |
| Worker | `jobs/worker.py` dispatch + purge_warehouse_sql_jobs |
| FE | `ReportDetail.tsx`, `ScenarioDetail.tsx`, `api/screens.ts`, `api/scenarios.ts`, `pages/scenariosSql.rtb.test.ts` |

---

## Questions for Mayank

1. #8: keep **latest-connector** fallback (T5 risk) or require report bind?
2. Confirm read-only Snowflake **role** on each connector (T4).
3. Bind-parameter rewrite after Lovable template inventory (T2 follow-up).

---

## STOP checklist

Endpoints, files, parity test count, T7 finding, matrix, pytest + vitest vs known 20 — see build STOP reply.
