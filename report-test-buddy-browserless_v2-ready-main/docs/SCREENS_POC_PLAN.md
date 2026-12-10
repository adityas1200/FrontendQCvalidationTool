# Screens POC plan (Parts 3a + 3b + 3c implemented locally)

**Status:** Part **3a** (read-only) + **3b** (edit/cascade writes) + **3c** (SQL template bind/unbind) + sidebar tooltip/dot on local postgres:18 `:55432` / `rtb`+`rtb_test` only. Nothing to RDS/AWS; no commit; no secrets.  
Default `VITE_AUTH_MODE=supabase` stays unchanged.  
**Related:** [`SCREEN_MIGRATION_ORDER.md`](./SCREEN_MIGRATION_ORDER.md) Batch 3, [`RDS_CUTOVER_PLAN.md`](./RDS_CUTOVER_PLAN.md) §1.4, [`SQL_TEMPLATES_POC.md`](./SQL_TEMPLATES_POC.md), [`DASHBOARD_POC_PLAN.md`](./DASHBOARD_POC_PLAN.md).  
**Note:** `docs/MIGRATION_BRIEF.md` is **not present**.

### Concurrency (3b)

**Last-write-wins.** `reports` / `scenarios` / related write tables have no `updated_at` / ETag in the hosted shape. Concurrent PATCH/PUT/DELETE simply overwrite; there is no optimistic concurrency / `If-Match` in 3b. Optional later if columns are added.

### List status vs Dashboard (documented)

| Surface | Semantics |
|---|---|
| **Screens list** (`/reports`) | **Single latest** `test_results` row per scenario (newest `created_at`, then `id`). Bucket via Reports.tsx rules (`pass` / fail-like / else `pending`). Fixture: `backend_py/tests/fixtures/screens_list_status_parity.json` + vitest `screensListStatusParity.test.ts`. |
| **Dashboard** | **Combo overall** via `overallStatusFromComboPairs` / Python `scenario_overall_status` (latest **per combo**). |

These intentionally differ; do not “upgrade” the Screens list to combo overall without a separate approval.

## Target confirmed

| UI | Exact |
|---|---|
| Sidebar label | **Screens** (`rtbMigration.ts` — truncated today as “Scre…” because of badge) |
| List | `/reports` → `src/pages/Reports.tsx` |
| Detail | `/reports/:id` → `src/pages/ReportDetail.tsx` |
| Sub-tabs (detail, local state — not URL) | `scenarios` (default), `prerun`, `runs`, `schedule`, `history` |
| Not this batch | `/scenarios`, `/scenarios/:id` (“Tests execution status” — Batch 4) |

**DB naming:** UI *report* = `workstreams`; UI *screen* = `reports`; UI *test case* = `scenarios`.

**Out of scope (rtb: disable / “Not migrated yet”, zero Supabase):**  
`agent-orchestrate`, `agent-scenarios`, and any path to `playwright-runtime` / `run-warehouse-sql` / `trigger-run` / `headless-trace` (none of the last four are called from Screens today).

**UI polish with Part 3a:** sidebar shows **full label**; replace text badge with a small dot/icon + tooltip “Not migrated yet” (`NavLink.tsx` / `AppLayout.tsx`).

Implement **only Part 3a** after approval; 3b/3c stay plan-only until separately approved.

---

## Trigger findings (`scenarios_snapshot` / `scripts_snapshot`)

From `db/rds/02_schema_from_live.sql` + `db/rds/05_post_load_constraints.sql`:

```sql
CREATE OR REPLACE FUNCTION public.snapshot_scenario_version()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE next_v int;
BEGIN
  SELECT COALESCE(MAX(version), 0) + 1 INTO next_v
  FROM public.scenario_versions WHERE scenario_id = NEW.id;
  INSERT INTO public.scenario_versions (
    scenario_id, version, title, description, criticality, type, status, deferred
  ) VALUES (
    NEW.id, next_v, NEW.title, NEW.description, NEW.criticality, NEW.type, NEW.status, NEW.deferred
  );
  RETURN NEW;
END;
$fn$;

CREATE OR REPLACE FUNCTION public.snapshot_script_version()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $fn$
DECLARE next_v int;
BEGIN
  SELECT COALESCE(MAX(version), 0) + 1 INTO next_v
  FROM public.script_versions WHERE script_id = NEW.id;
  INSERT INTO public.script_versions (
    script_id, scenario_id, version, playwright_code, assertion_spec, sql_template_id
  ) VALUES (
    NEW.id, NEW.scenario_id, next_v, NEW.playwright_code, NEW.assertion_spec, NEW.sql_template_id
  );
  RETURN NEW;
END;
$fn$;

CREATE TRIGGER scenarios_snapshot AFTER INSERT OR UPDATE ON public.scenarios
  FOR EACH ROW EXECUTE FUNCTION public.snapshot_scenario_version();
CREATE TRIGGER scripts_snapshot AFTER INSERT OR UPDATE ON public.scripts
  FOR EACH ROW EXECUTE FUNCTION public.snapshot_script_version();
```

| Question | Answer |
|---|---|
| Uses `auth.uid()`? | **No** |
| Uses `current_setting('request.jwt…')`? | **No** |
| Other Supabase-only APIs? | **No** (only `SECURITY DEFINER` + `search_path`) |
| Alembic actor / `SET LOCAL rtb.user_id` needed? | **Not for these triggers** (they do not record an actor). Revisit if we later add `created_by` columns. |

Part 3a is read-only → triggers are not exercised. Parts 3b (scenario/script writes) must assert snapshot rows appear after INSERT/UPDATE.

---

# Part 3a — View (read-only) — implement first after approval

### Goal
rtb: Screens list + detail are readable via Python; writes and agent buttons stay disabled / not migrated. Supabase mode unchanged.

### 1. Supabase calls today (read path for 3a)

**List `Reports.tsx`**

| file:line | Call |
|---|---|
| :34 | `workstreams.select("*").order("name")` |
| :35 | `reports.select("*").order("name")` |
| :43-47 | `scenarios.select("id, report_id").eq("deferred", false).limit(5000)` |
| :48-51 | `fetchLatestTestResultsByScenarioIds` → `test_results` (paged chunks) |
| :391-392 | tree re-fetch inside row helpers |
| `exportScreensExcel.ts:34-51` | workstreams/reports/scenarios + `test_results` limit 10000 |
| `useExecutionLocks.ts:14-50` | `runs` (running) + scenarios + reports (for lock badges) |

**Detail `ReportDetail.tsx`**

| file:line | Call |
|---|---|
| :34-36 | `reports` + `workstreams.name` |
| :43 | `scenarios` by `report_id` |
| :48 | `prerun_scripts` by `report_id` |
| :58 | `runs` report \|\| workstream scope |
| :300, :307 | `scenario_versions` / `script_versions` limit 200 |
| :484 | `schedules` (admin-only table §1.4) |

**Not in 3a (writes/invokes — leave disabled in rtb):**  
orchestrate/scenarios invokes; inserts/updates/deletes; deleteEntities / duplicateEntities; ReportDialog writes; schedule writes.

**Status calc note (parity):** list pass/fail today uses **one latest `test_results` row per scenario** (`fetchLatestTestResultsByScenarioIds`), **not** Dashboard’s combo `overallStatusFromComboPairs`. Part 3a will **match current Screens FE** for list aggregates. Detail enrichment (matrix + latest per combo) will reuse the **Dashboard Python combo helper** for per-combo rows / labels.

### 2. Proposed `/api/v1` (authenticated; CSRF not required on GET)

Error shape: `{ "error": "<code>" }`. Authz: **any authenticated** user for business reads. **Schedules:** **admin-only** (§1.4) — non-admin gets empty schedule list or omit tab (403 if they hit the schedules endpoint).

| Method | Path | Who | Purpose |
|---|---|---|---|
| GET | `/api/v1/screens/tree` | auth | Workstreams + screens + per-screen status counts + optional `truncated` |
| GET | `/api/v1/screens/{report_id}` | auth | Screen detail: report, workstream, FK display names, default template meta |
| GET | `/api/v1/screens/{report_id}/scenarios` | auth | Scenario list for screen (`q`, `include_deferred`, sort, limit/offset, `truncated`) |
| GET | `/api/v1/screens/{report_id}/scenarios/{scenario_id}/results` | auth | Filter matrix + latest result **per combo** (reuse dashboard `combo.py`) |
| GET | `/api/v1/screens/{report_id}/prerun` | auth | Prerun script rows (code included — needed for view tab) |
| GET | `/api/v1/screens/{report_id}/runs` | auth | Report + parent workstream runs (metadata; not huge blobs unless present) |
| GET | `/api/v1/screens/{report_id}/versions` | auth | Scenario + script versions (limit default 200, max 500, `truncated`) |
| GET | `/api/v1/screens/{report_id}/schedules` | **admin** | Schedule rows for this screen |
| GET | `/api/v1/screens/export` | auth | Same columns as Excel export (optional in 3a; else keep button disabled until ready) |

**Example shapes (abbreviated)**

`GET /screens/tree?q=&workstream_id=&limit_screens=2000`

```json
{
  "workstreams": [{ "id": "uuid", "name": "…" }],
  "screens": [{
    "id": "uuid", "name": "…", "url": "…", "workstream_id": "uuid",
    "pass": 0, "fail": 0, "pending": 0, "total": 0
  }],
  "truncated": false,
  "limit": 2000
}
```

`GET /screens/{id}/scenarios/{sid}/results`

```json
{
  "combos": [{ "id": "uuid", "label": "…", "filters": {} }],
  "latest_by_combo": [{
    "combo_key": "…", "combo_id": "…", "label": "…",
    "result": { "id": "uuid", "status": "pass|fail|pending", "created_at": "…", "analysis": null }
  }],
  "overall_status": "pass|fail|pending"
}
```

Linked SQL templates on detail: include `default_sql_template_id` + `{ id, name }` via LEFT JOIN; list report-scoped template **names** with `GET` already covered by `/api/v1/sql-templates?…` (reuse) — no bind writes in 3a.

### 3. SQL rules
- Parameterised `text()`; **`CAST(:p AS uuid)`** (never `:p::uuid`).
- **LEFT JOIN** reports↔workstreams, reports↔sql_templates (default), credential/warehouse **names** only for the report’s FK ids (do **not** dump admin tables to non-admins).
- No silent row caps: explicit `limit` + **`truncated: bool`**.
- Large text (`playwright_code`, `sql_text`, version blobs): only on endpoints that need them; tree/list omit code.
- Reuse `rtb_backend.dashboard.combo` (`distinct_latest_per_combo`, `scenario_overall_status`, …) — **do not fork**. Prefer extracting to `rtb_backend.results_combo` if Screens + Dashboard both import (same module move, behaviour unchanged) + keep Dashboard vitest/pytest parity green.

### 4. Triggers
N/A for 3a (read-only). Documented above.

### 5. Validation / concurrency
- UUID path params invalid → 400 `invalid_input`.
- `q` LIKE: escape `%` `_`.
- Limits: tree screens default/max **2000**; scenarios page default **500** max **2000**; versions default **200** max **500**.
- Concurrency: read-only.

### 6. Empty DB
200 + empty arrays; detail missing id → 404 `{error:not_found}`; no toasts that look like failures for empty tree.

### 7. Tests (local `:55432` only)
- Auth matrix per GET: 401 / `must_change_password` 403 / CSRF OK on GET / user 200 / schedules 403 for non-admin / 200 admin.
- List status counts match current FE single-latest-status fixture.
- Detail results: combo labels + `overall_status` match shared parity fixture (same as Dashboard).
- Empty DB 200; unknown report 404.
- **Regression:** full `backend_py` pytest + vitest (Dashboard parity, sql-templates, rtbMigration, auth).

### 8. Seed
Extend `seed_dashboard_poc.py` or add `seed_screens_poc.py`: workstream + 2 screens + scenarios + matrix + results + prerun + 1 report run + 1 schedule (for admin tests). Host guard: localhost, refuse `:5433`.

### 9. Impact / FE wiring
- `rtbMigration`: `/reports` (+ prefix `/reports/`) migrated.
- `Reports.tsx` / `ReportDetail.tsx`: `isRtbAuth()` branches; agent/write buttons → disabled + tooltip / Not migrated.
- Sidebar badge fix (full label + dot + tooltip).
- Update `SCREEN_MIGRATION_ORDER.md` Batch 3 / Screens rows.
- Confirm **0** `*.supabase.co` on these routes in rtb (existing guard + manual/network check).

---

# Part 3b — Edit (implemented locally)

### Goal
Create/edit/delete/duplicate workstreams & screens & scenarios; edit criticality/defer; edit filter matrix; edit prerun; cancel/delete runs; schedule CRUD (**admin**). Still no agents.

**Server:** `backend_py/src/rtb_backend/screens/writes.py` — one DB transaction per request (`get_db`). FE uses `src/api/screens.ts` write helpers; delete confirm shows preview counts. Replaces multi-step client `deleteEntities.ts` / `duplicateEntities.ts` in rtb mode (supabase mode still uses those helpers).

### 1. Write-path Supabase calls (representative)

| Area | file:line | Call |
|---|---|---|
| Rename WS | `Reports.tsx:351` | `workstreams.update` |
| Upsert screen | `:530-531` | `reports` update/insert |
| Create WS | `:557-561` | `workstreams.insert` |
| Cancel run | `:143-151` | `runs.update` cancelled |
| Dialog options | `:502-513` | `credential_profiles`, `warehouse_connectors`, `sql_templates` (**admin tables** for first two) |
| Add scenario | `ReportDetail.tsx:350` | `scenarios.insert` → **fires `scenarios_snapshot`** |
| Patch scenario | `:376` | criticality / deferred → snapshot |
| Prerun save | `:429-430` | update/insert |
| Delete run | `:205` | `runs.delete` |
| Schedules | `:505-524` | insert/update/delete (**admin**) |
| Cascade helpers | `deleteEntities.ts` / `duplicateEntities.ts` | see § cascade below |
| Export | write N/A | — |

### 2. Proposed endpoints (CSRF **yes** on mutating)

| Method | Path | Who |
|---|---|---|
| POST/PATCH/DELETE | `/api/v1/workstreams`, `/api/v1/workstreams/{id}` | auth |
| POST/PATCH/DELETE | `/api/v1/screens`, `/api/v1/screens/{id}` | auth |
| POST | `/api/v1/screens/{id}/duplicate` | auth |
| POST | `/api/v1/workstreams/{id}/duplicate` | auth |
| POST/PATCH/DELETE | `/api/v1/screens/{id}/scenarios[/{sid}]` | auth |
| POST | `/api/v1/screens/{id}/scenarios/{sid}/duplicate` | auth |
| PUT | `/api/v1/screens/{id}/scenarios/{sid}/filter-matrix` | auth (replace/set combos) |
| PUT | `/api/v1/screens/{id}/prerun` | auth |
| POST | `/api/v1/runs/{id}/cancel` | auth |
| DELETE | `/api/v1/runs/{id}` | auth |
| CRUD | `/api/v1/screens/{id}/schedules` | **admin** |
| GET | `/api/v1/screens/options/credentials` etc. | **admin** (or redacted) |

**Cascade/duplicate (required for 3b):** implement server-side in **one DB transaction** per operation, fully replacing client `deleteEntities.ts` / `duplicateEntities.ts` (FE must not issue multi-step PostgREST deletes). On any child failure, roll back the whole unit of work.

### 3. Delete / duplicate behaviour (must preserve)

**UI confirms** (`deleteEntities.ts:3-13`): scenario / screen / workstream warning strings (include cascades; workstream “cannot be undone”).

**App cascade (RDS lacks some child FKs — keep explicit deletes):**  
scenario → script_versions → scripts → scenario_versions → filter_matrix → test_results → playwright_jobs → scenario.  
screen → all scenarios’ children → scenarios → filter_key_map → prerun → SET NULL `default_sql_template_id` then delete report-scoped `sql_templates` → report-scoped runs/schedules → report.  
workstream → each screen delete → workstream runs/schedules → workstream.  
**Keep** shared credential/warehouse rows.

**Duplicate:** copies templates (remap default), key map, preruns, scenarios+scripts+matrix; **does not** copy schedules/runs/results; workstream also copies brands.

### 4. Triggers
Scenario/script INSERT/UPDATE must create `scenario_versions` / `script_versions`. Tests assert version bumps. No `auth.uid` fix required.

### 5. Validation / concurrency
- Name/title lengths (e.g. 1–200); prerun `playwright_code` size cap (align with sql_text order of magnitude, e.g. ≤ 500 KB); criticality enum; cron/timezone validation for schedules.
- **Last-write-wins** (no `updated_at` on reports/scenarios in RDS shape). Optional later: `If-Match` / `updated_at` if columns added — **out of 3b default**.

### 6–9
Empty: creates still work. Tests: authz matrix + CSRF 403 on POST without header; delete/duplicate integration; snapshot on update; full suite regression; seed with matrix rows for edit tests. Impact: Dashboard counts change after deletes — existing dashboard tests + new screens tests.

---

# Part 3c — SQL template links (implemented locally)

### Goal
Bind/unbind report **default** SQL template; keep Sql Templates page `sql-templates-bind` query invalidation working in rtb.

**Server:** `PATCH /api/v1/screens/{id}` with `default_sql_template_id` or `clear_default_sql_template` — validates project scope or matching report-scoped template (`writes.validate_default_sql_template`). FE dialog filters bindable templates; Sql Templates CRUD also invalidates `screen-options` / `report-tree`.

### 1. Calls today
| file:line | Call |
|---|---|
| `Reports.tsx:513,530` | list templates; set `default_sql_template_id` on insert/update |
| `SqlTemplates.tsx` | invalidates `["sql-templates-bind"]` after CRUD (`:120`, `:161`) |
| ScenarioDetail bind UI | **out of Screens** (Batch 4) — only note dependency |

FK: `reports.default_sql_template_id` **ON DELETE SET NULL**; report-scoped templates **ON DELETE CASCADE** with report.

### 2. Endpoints
| Method | Path | Who |
|---|---|---|
| PATCH | `/api/v1/screens/{id}` field `default_sql_template_id` (null to unbind) | auth |
| Reuse | `GET /api/v1/sql-templates`, `GET /api/v1/reports/options` | auth |

Validate template exists and is `scope=project` **or** `scope=report` with matching `report_id`.

### 3–9
SQL: `CAST(:id AS uuid)`; clear or set default in one UPDATE. Tests: bind/unbind; delete template → screen default null; Sql Templates + Screens regression. Seed: one default-bound screen.

---

## Cross-cutting risks

1. **Status semantics drift:** Screens list ≠ Dashboard combo overall — document + fixture both behaviours; do not silently “upgrade” list without approval.
2. **Admin tables:** `schedules`, `credential_profiles`, `warehouse_connectors` must not leak full lists to role `user` (§1.4).
3. **FK drift:** matrix/prerun/versions CASCADE missing on live/RDS — delete path must stay application-cascaded until an approved Alembic adds FKs.
4. **Polymorphic** `runs` / `schedules` (`scope_type`+`scope_id`) — no DB FK; app deletes only.
5. **Export / execution locks / Run buttons:** locks readable in 3a; Run/Generate stay not migrated.
6. **Large payloads:** prerun + version history — explicit limits + `truncated`.
7. **Shared combo module move** can break Dashboard if careless — require green Dashboard parity tests before merge of 3a.

## Approval gate

Reply approving **Part 3a** (and the sidebar tooltip/dot fix) to implement. Parts **3b** and **3c** remain plan-only until separately approved.
