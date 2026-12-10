# Dashboard POC plan (approved + implemented locally)

**Status:** implemented on local postgres:18 (`:55432`) only. Nothing to RDS/AWS. No indexes added yet.

## 1. Current Supabase calls

| # | file:line | Call | Purpose |
|---|---|---|---|
| 1 | `src/pages/Dashboard.tsx:24-28` | `.from("scenarios").select("id, title, criticality, type, report_id, reports(id, name, workstream_id, workstreams(id, name))").eq("deferred", false).limit(2000)` | Scenario universe |
| 2 | `Dashboard.tsx:30-33` → `latestTestResults.ts:18-24` | `.from("test_results").select(...).in("scenario_id", chunk).order(created_at desc).range` (paged) | Latest results per scenario/combo |
| 3 | `Dashboard.tsx:34` → `latestTestResults.ts:105-107` | `.from("scenario_filter_matrix").select("id, scenario_id, label, filters, created_at").in(...)` | Filter combos for overall status |
| 4 | `Dashboard.tsx:50-55` | `.from("runs").select("id, scope_type, scope_id, started_at").eq("scope_type","report").order(started_at desc).limit(2000)` | Last run id per report |

**Not used:** `.rpc`, `functions.invoke`, storage, realtime.  
**Client-only:** search / workstream / report / criticality filters; pass/fail/pending counts; workstream rollup cards.

---

## 2. Proposed Python endpoints

Authz (§1.4): **any authenticated** user (`require_user`). CSRF not required on GET.  
Error shape: `{ "error": "<code>" }`.

| Method | Path | Who | Response |
|---|---|---|---|
| GET | `/api/v1/dashboard/summary` | authenticated | Aggregated payload below (preferred single round-trip) |

Optional later (only if summary grows too large):

| GET | `/api/v1/dashboard/scenarios` | authenticated | Paginated scenario rows |
| GET | `/api/v1/reports/{id}/last-run` | authenticated | `{ run_id }` |

### `GET /api/v1/dashboard/summary`

**Query (optional filters, server-side):**  
`workstream_id`, `report_id`, `criticality`, `q` (ilike on title/report/workstream), `limit` (default 2000, max 2000).

**Response:**

```json
{
  "counts": {
    "scenarios": 0,
    "passed": 0,
    "failed": 0,
    "pending": 0,
    "ran": 0
  },
  "workstreams": [
    { "id": "uuid", "name": "string", "pass": 0, "fail": 0, "total": 0 }
  ],
  "scenarios": [
    {
      "id": "uuid",
      "title": "string",
      "criticality": "medium",
      "type": "string|null",
      "report_id": "uuid",
      "report_name": "string",
      "workstream_id": "uuid",
      "workstream_name": "string",
      "overall_status": "pass|fail|pending",
      "latest_result_id": "uuid|null",
      "latest_analysis": "string|null",
      "latest_criticality": "string|null"
    }
  ],
  "last_run_by_report": {
    "<report_uuid>": "<run_uuid>"
  }
}
```

`overall_status` mirrors today’s `overallStatusFromComboPairs` (pass if all combos pass; fail if any fail; else pending). Exact parity rules must be copied from `latestTestResults.ts` into a shared Python helper (unit-tested).

---

## 3. SQL (parameterised)

**Indexes (only if EXPLAIN shows seq scans on local/full data):**  
Existing PKs/FKs likely enough for empty/small POC. Candidate revision (create **only if measured**):

```sql
-- alembic revision candidate (do not add until approved + measured)
CREATE INDEX IF NOT EXISTS idx_scenarios_deferred_report
  ON public.scenarios (deferred, report_id);
CREATE INDEX IF NOT EXISTS idx_test_results_scenario_created
  ON public.test_results (scenario_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_scope_started
  ON public.runs (scope_type, started_at DESC);
```

**Scenario list + names:**

```sql
SELECT s.id, s.title, s.criticality, s.type, s.report_id,
       r.name AS report_name, r.workstream_id,
       w.name AS workstream_name
FROM public.scenarios s
JOIN public.reports r ON r.id = s.report_id
JOIN public.workstreams w ON w.id = r.workstream_id
WHERE s.deferred = false
  AND (:workstream_id::uuid IS NULL OR r.workstream_id = :workstream_id)
  AND (:report_id::uuid IS NULL OR s.report_id = :report_id)
ORDER BY w.name, r.name, s.title
LIMIT :limit;
```

**Latest result rows (efficient on empty = zero rows):**  
Use `DISTINCT ON (scenario_id, combo_key)` or fetch newest N per scenario in a lateral join. For POC parity with combo logic, prefer:

1. Load scenario ids from step 1.  
2. `SELECT … FROM test_results WHERE scenario_id = ANY(:ids) ORDER BY created_at DESC` with a **bounded** cap (e.g. 50k) or per-scenario lateral `LIMIT 50`.  
3. Load `scenario_filter_matrix` for those ids.  
4. Compute overall status in Python (same as FE).

**Last run per report:**

```sql
SELECT DISTINCT ON (scope_id) id, scope_id
FROM public.runs
WHERE scope_type = 'report'
ORDER BY scope_id, started_at DESC NULLS LAST;
```

All binds via SQLAlchemy `text()` parameters — never string-concat filters.

---

## 4. Empty RDS / empty local DB

| Data | UI |
|---|---|
| No scenarios | counts all 0; empty workstream list; message “No scenarios yet” (no toast errors) |
| Scenarios, no results | all `pending`; `ran=0` |
| No report-scoped runs | `last_run_by_report` `{}`; report links disabled or omit run navigation |

API returns 200 with empty arrays/zeros — never 500 on empty tables.

---

## 5. Tests (local container only)

| Case | Expect |
|---|---|
| No cookie | `GET /dashboard/summary` → 401 `{error:unauthorized}` |
| `must_change_password` | 403 `{error:password_change_required}` |
| Missing CSRF on GET | OK (no CSRF) |
| Normal user | 200 + shape |
| Seeded counts | match SQL fixture expectations |
| Empty DB | 200 zeros / `[]` |
| Refuse :5433 in harness | existing guard |

---

## 6. Seed additions (local 55432 only)

Extend `seed_sql_templates_poc.py` or add `seed_dashboard_poc.py` (same host guard):

- 1–2 workstreams, 2–3 reports (already partially present)  
- 4–6 non-deferred scenarios across reports  
- 1 deferred scenario (must **not** appear)  
- `scenario_filter_matrix` rows (0–2 combos)  
- `test_results` mix of pass/fail/pending  
- 1–2 `runs` with `scope_type='report'`  

Refuses non-localhost / port 5433.

---

## 7. Dependencies on non-migrated screens

| Need | Handling in Dashboard POC |
|---|---|
| Links to `/scenarios/:id`, `/runs/:id` | Keep links; in rtb mode those routes are placeholders (“Not migrated yet”) until Batch 2–4 |
| Filter matrix / combo status parity | Implement in Python; no FE call to matrix tables |
| Execution locks / orchestrate | **Out of scope** for Dashboard (read-only) |

---

## Approval gate

Approved with deltas: LEFT JOIN reports/workstreams; `(No workstream)`; no `test_results` row cap; latest-per-combo via exact `comboKey` (DISTINCT ON semantics in Python — `filterSignature` not expressible in SQL without drift); `CAST(:p AS uuid)`; FE↔Python parity fixture; escape `%`/`_` in `q`; `truncated` + UI notice; indexes deferred.

### EXPLAIN note (seeded local data, no new indexes)

Captured via `explain_test_results_access` on seeded scenario ids (see `tests/test_dashboard.py::test_explain_note`). Typical plan on empty/small POC data is a **Seq Scan** on `public.test_results` (or index scan on PK/FK if present) plus sort — candidate indexes in §3 remain optional until measured on fuller data.
