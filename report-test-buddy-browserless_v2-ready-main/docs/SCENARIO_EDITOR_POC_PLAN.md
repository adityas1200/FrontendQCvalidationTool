# Scenario editor (`/scenarios/:id`) — POC plan (plan only)

**Status:** plan only — awaiting approval. Local `:55432` only.  
**Rules:** local postgres:18 `:55432` / `rtb` + `rtb_test` only; nothing to RDS/AWS; no commit; no secrets; parameterised SQL with `CAST(:p AS uuid)`; `{error:code}` shape; `X-RTB-Request` CSRF on writes; authz matrix tests; UI parity; **0** `*.supabase.co` in rtb; full pytest + vitest vs known 20.  
**Related:** [`SCREEN_MIGRATION_ORDER.md`](./SCREEN_MIGRATION_ORDER.md) Batch 4 (**L**), [`SETTINGS_POC_PLAN.md`](./SETTINGS_POC_PLAN.md) (secrets / options pattern), Screens writes already cover nested scenario CRUD under `/api/v1/screens/{report_id}/scenarios…`.

Default `VITE_AUTH_MODE=supabase` stays unchanged. RTB keeps supabase mode paths intact until this batch wires them.

---

## 1. Routes, tabs/panels, child components

| Item | Detail |
|---|---|
| Path | `/scenarios/:id` |
| Page | `src/pages/ScenarioDetail.tsx` (~5006 LOC, **L**) |
| RTB today | `App.tsx` RtbRoutes → `<NotMigrated />` / Placeholder; `rtbMigration.ts` explicitly **excludes** `/scenarios/:uuid` (`SCENARIO_DETAIL` → `migrated: false`) |
| Gate | `ProtectedRoute` (any authenticated user; not admin-only) |
| Deep links | From Screens list, Tests status, Runs, ReportDetail |

### Page composition (file:line)

| Region | Lines (approx) | Role |
|---|---|---|
| `ScenarioDetail` (default export) | `:64`–`:2098` | Shell: load scenario/script/templates; tabs; run/heal/SQL ACTIONS; latest result; sync |
| `ScenarioMeta` | `:4167`–`:4226` | Title/description/type/criticality; Defer/Restore; Duplicate; History |
| `ScenarioHistory` | `:4228`–`:4260` | Dialog → `scenario_versions` list + restore into meta |
| `ScriptHistory` | `:4268`–`:4330+` | Dialog → `script_versions` list + load into editor |
| `FilterCombinations` | `:4378`–`~5200` | Filter matrix CRUD + FE↔BE key map CRUD + apply-to-scope |
| `ScriptAgentChat` | `src/components/ScriptAgentChat.tsx` | Sheet chat → `script-agent-chat` (**ACTION**) |
| Inline helpers | `RuntimeBlock`, `ComparisonTable`, `TrendCheckPanel`, `FilterComparisonTable`, KPI/tolerance helpers | Presentational / result math |
| Shared libs | `canonicalScript.ts`, `duplicateEntities.ts`, `resultSync.ts`, `latestTestResults.ts`, `headlessTraceRun.ts` | Script pick/persist, duplicate, result rollup, headless wrapper |

### Tabs (`detailTab` state; `:1431`–`:1437`)

| Tab value | Label | When shown |
|---|---|---|
| `script` | Test script | Always |
| `ref` | Reference script | `type === reference_match` |
| `sql` | Warehouse SQL | Not reference_match and not trend |
| `result` | Latest result | Always |

Above tabs: back-link to screen, `ScenarioMeta`, KPI tolerances editor, `FilterCombinations`.

---

## 2. Every Supabase call / invoke + VIEW / WRITE / ACTION

**ACTION** = Deno `invokeFunction` / streaming function → **Not migrated yet** this batch (disabled + tooltip in rtb).

### VIEW

| file:line | Call |
|---|---|
| `ScenarioDetail.tsx:69` | `scenarios.select(*, reports(…))` by id |
| `:73` | `warehouse_connectors.select(id,name,kind)` |
| `:84–89` | `fetchCanonicalScript` → `scripts` by `scenario_id` (limit 25, order `created_at`) |
| `:98` | `sql_templates.select(id,name,scope,report_id,sql_text)` — **loads all bodies** |
| `:135–138` | `test_results.select(run_id)` latest for scenario |
| `:290` | `credential_profiles.select(id,name,login_url,username)` |
| `:835–837` | filter matrix via `fetchFilterMatrixByScenarioIds` |
| `:845+` | `scenario_filter_key_map` by report |
| `:944+` | `test_results` latest / by run |
| `:960+` | latest state results helper |
| `:978` | `playwright_jobs` last job |
| `:1276` | `runs.select(id,status,summary)` |
| `:4232` | `scenario_versions.select(*)` |
| `:4283` | `script_versions.select(*)` |
| `ScriptAgentChat.tsx:34` | `script_agent_conversations.select(messages)` by script+user |

### WRITE

| file:line | Call |
|---|---|
| `:79` | `reports.update(warehouse_connector_id)` |
| `:224` | `reports.update(reference_url)` |
| `:273` | `scripts.update(assertion_spec)` (KPI tolerances etc.) |
| `:301` | `scripts.update` credential override fields |
| `:318–324` | Apply cred to report + all scripts in report |
| `:347–364` | Delete execution log (`test_results` / maybe `runs`) |
| `:997` | `sql_templates.update(sql_text)` |
| `persistCanonicalScript` (via save paths) | `scripts.update` or `insert` |
| `:3157–3247` | Headless persist: `runs.insert` + `test_results.insert` + `runs.update` |
| `:3265–3314`, `:3332–3393` | Sync expected/actual into stored results + run summary |
| `:4172` | `scenarios.update` meta / defer / history restore |
| `:4345` | `sql_templates.insert` (new template) |
| `:4513`, `:4881` | `scenario_filter_matrix.insert` |
| `:4527` | `scenario_filter_matrix.delete` |
| `:5056`, `:5129` | `scenario_filter_key_map.insert` |
| `:5157` | `scenario_filter_key_map.delete` |
| `duplicateEntities.duplicateScenario` | `scenarios.insert` + clone script + clone matrix |

### ACTION (stay gated)

| file:line | Function |
|---|---|
| `:397`, `:436` | `agent-scripts` (main / reference) |
| `:572`, `:672` | `agent-heal-script` |
| `:623`, `:726` (+ `headlessTraceRun`) | `playwright-runtime` (+ optional `headless-trace`) |
| `:807`, `:889` | `run-warehouse-sql` |
| `ScriptAgentChat` transport | `script-agent-chat` (stream) |

---

## 3. Access

### Today (Supabase)

- Business tables (`scenarios`, `scripts`, `test_results`, `runs`, filter matrix/key map, versions, sql_templates) historically had RLS `FOR ALL USING (true)` for authenticated (and earlier “public_all”).
- Local RTB Postgres: **RLS off** on these tables; BFF enforces auth via cookie session.
- Admin-only §1.4 tables: `credential_profiles`, `warehouse_connectors`, … — ScenarioDetail currently reads **sanitized columns only** for bind dropdowns; must switch to `GET /api/v1/screens/options` (already secret-free).

### Proposed RTB

| Who | Can |
|---|---|
| Unauthenticated | 401 |
| Authenticated user | VIEW + WRITE scenario editor surfaces (parity with Screens scenario patch / duplicate) |
| Admin | Same + Settings for creating creds/warehouses |
| Non-admin | Bind dropdowns via `/screens/options` only — never raw admin-table secret columns |

`script_agent_conversations` is per `(script_id, user_id)` — when ACTION migrates later, keep user-scoped; this batch: Not migrated.

---

## 4. Scripts: versioning, active row, credentials

### Active / canonical script (today)

`canonicalScript.ts`:

- Load up to 25 `scripts` rows for `scenario_id`, order by `created_at` desc (no `updated_at` on hosted/RDS path).
- **Canonical** = newest row with non-empty `playwright_code`, else newest stub.
- **Persist** (`persistCanonicalScript`): update that coded row (or preferred/fallback id); **insert only if no row exists**. Does **not** insert a second coded row when one already has code.
- Reference Playwright lives in `assertion_spec.__reference_playwright_code` (same row), not a second scripts table.

### Version history (today)

- Trigger `scripts_snapshot` AFTER INSERT OR UPDATE → `script_versions` (+1 version) with `playwright_code`, `assertion_spec`, `sql_template_id`.
- UI History loads versions and “Load into editor”; **Save** persists via canonical update (another snapshot).
- Scenario meta trigger `scenarios_snapshot` → `scenario_versions` (title/description/type/criticality/status/deferred).

There is **no** “deactivate old row” flag — versioning is append-only snapshots; live row is the `scripts` table.

### Credential override

- `scripts.credential_profile_id` / `scripts.reference_credential_profile_id` (FK SET NULL).
- UI: “Use report default” = null; else override. “Apply to all in report” updates report + every script in that report.
- **API response:** return ids only (or resolve names via options). **Never** return `password_secret_ref` / secrets. Reuse `GET /api/v1/screens/options`.

---

## 5. Transactions, delete/duplicate, FKs, delete-preview

### Writes that should be one transaction

| Flow | Steps |
|---|---|
| Duplicate scenario | Insert scenario + clone canonical script + clone filter matrix (today sequential client calls — BFF should do one txn; Screens `duplicate_scenario` already exists) |
| Persist script | Single UPDATE/INSERT (trigger snapshots) |
| Apply cred to report | Update report + all scripts (today multi-call — one txn) |
| Filter matrix replace | Screens already `PUT …/filter-matrix` (delete+insert); editor uses piecemeal insert/delete — align or keep parity with matrix component |
| Headless result persist | Insert run + many test_results + finalize run (ACTION-driven; out of scope until workers) |

### Delete / duplicate behaviour

| Action | Today | Plan |
|---|---|---|
| Duplicate | `duplicateScenario` client helper | Reuse existing `POST /api/v1/screens/{report_id}/scenarios/{id}/duplicate` (or thin `/api/v1/scenarios/{id}/duplicate`) |
| Delete scenario | Not on ScenarioDetail UI (delete lives on Screens) | If exposed later: reuse `DELETE …/scenarios/{id}` + `delete-preview` already implemented |
| Delete execution log | `:344` confirm + delete test_results / orphan run | Optional WRITE in results sub-batch; need delete-preview if cascading |

### FK / ON DELETE (tables this page touches)

| Child | Parent | ON DELETE |
|---|---|---|
| `scripts` | `scenarios` | **CASCADE** |
| `test_results` | `scenarios` | **CASCADE** |
| `test_results` | `runs` | **CASCADE** |
| `note_memory` | `scenarios` | **CASCADE** |
| `operator_notes` | `scenarios` | **SET NULL** |
| `script_agent_conversations` | `scripts` | **CASCADE** |
| `scripts.*_credential_profile_id` | `credential_profiles` | **SET NULL** |
| `scripts.sql_template_id` | `sql_templates` | **SET NULL** |
| `scenario_filter_key_map` | `reports` | **CASCADE** |
| `scenario_filter_matrix.scenario_id` | *(no FK in `05_post_load`)* | App deletes manually (`_delete_scenario_children`) |
| `scenario_versions` / `script_versions` | *(no FK)* | App deletes manually on scenario delete |

**delete-preview:** already on Screens for scenario delete (scripts, script_versions, filter_matrix, test_results, …). Editor batch should reuse those counts if Delete is added; otherwise document only.

---

## 6. Large text (size limits + selective body load)

| Asset | Today | Plan |
|---|---|---|
| `scripts.playwright_code` | Full body on canonical fetch | Keep for selected scenario’s canonical script only |
| `script_versions` list | `select(*)` includes full code | **List:** id, version, created_at, has_code / lengths only; **GET one version** returns body for restore |
| `sql_templates` list | Includes `sql_text` for all | **List:** id, name, scope, report_id; **GET** `/sql-templates/{id}` or nested fetch for selected only |
| `test_results.actual/expected/diff/analysis` | Loaded for latest run / sync | Bound queries; prefer selected run; size cap on write (propose 1–2 MiB JSON) |
| `assertion_spec` jsonb | On script | Cap e.g. 256 KiB |
| Playwright code write | Unbounded | Cap e.g. 512 KiB (align with Deno practical limits) |

---

## 7. Snapshot / audit triggers

| Trigger | Table | Function | Side effects |
|---|---|---|---|
| `scenarios_snapshot` | `scenarios` AFTER INSERT/UPDATE | `snapshot_scenario_version()` | Inserts `scenario_versions` row only |
| `scripts_snapshot` | `scripts` AFTER INSERT/UPDATE | `snapshot_script_version()` | Inserts `script_versions` row only |

Both are plain PL/pgSQL `SECURITY DEFINER` with `search_path = public` — **no** `http`, dblink, or Supabase-only calls. Safe on local RTB.

Supabase once had `scripts.updated_at` trigger; **RDS/local schema used by RTB does not rely on it** (`canonicalScript` strips `updated_at`). Prefer no Alembic to add it.

App-level audit for RTB writes: `admin_audit_log` only when admin actions warrant it; scenario editor writes are user-facing — propose audit for destructive deletes / “apply cred to all” / duplicate, not every keystroke blur.

---

## 8. Proposed `/api/v1` surface

Prefer **scenario-id-first** routes for the editor URL (resolve `report_id` server-side). Reuse Screens nested implementations where they already exist (no duplicate business logic).

### Core (authenticated)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/scenarios/{id}` | Scenario + report summary (no secret refs); allowlisted columns |
| PATCH | `/api/v1/scenarios/{id}` | title, description, type, criticality, status, deferred |
| POST | `/api/v1/scenarios/{id}/duplicate` | Thin wrapper → existing duplicate |
| GET | `/api/v1/scenarios/{id}/delete-preview` | Wrapper → existing preview |
| DELETE | `/api/v1/scenarios/{id}` | Wrapper → existing delete (if UI adds Delete) |
| GET | `/api/v1/scenarios/{id}/script` | Canonical script (code + assertion_spec + sql_template_id + cred ids) |
| PUT | `/api/v1/scenarios/{id}/script` | Persist canonical (update-or-insert semantics matching today) |
| GET | `/api/v1/scenarios/{id}/scenario-versions` | Meta only |
| GET | `/api/v1/scenarios/{id}/script-versions` | Meta only (`has_code`, lengths) |
| GET | `/api/v1/scenarios/{id}/script-versions/{version_id}` | Full body for restore |
| GET/POST/DELETE | `/api/v1/scenarios/{id}/filter-matrix[/{combo_id}]` | Or reuse `PUT …/screens/{rid}/scenarios/{sid}/filter-matrix` |
| GET/POST/DELETE | `/api/v1/screens/{report_id}/filter-key-map[/{id}]` | Report-scoped FE↔BE map |
| PATCH | `/api/v1/screens/{report_id}` | Bind warehouse / reference_url / default creds (already exists) |
| GET | `/api/v1/screens/options` | Creds + warehouses + templates (**reuse**) |
| GET | `/api/v1/sql-templates/{id}` | Body for selected template (if not already) |
| PATCH | `/api/v1/sql-templates/{id}` | Edit `sql_text` (admin or authenticated — match today: any auth) |
| GET | `/api/v1/scenarios/{id}/latest-results` | Bound latest results + run summary |
| PATCH | `/api/v1/scenarios/{id}/results/sync` | Sync UI-derived expected/actual into stored rows (parity with Sync button) |

### Explicitly out (ACTION)

`agent-scripts`, `agent-heal-script`, `playwright-runtime`, `headless-trace`, `run-warehouse-sql`, `script-agent-chat`, orchestrate/heal from result cards.

### Validation limits (proposed)

| Field | Limit |
|---|---|
| title | required; trim; max 500 |
| description | max 32 KiB |
| type / criticality | allowlists matching UI |
| status | **No CHECK** on `scenarios.status` in `db/rds` (free text, default `'active'`). FE writes only via history restore / duplicate (`active` in seeds). Accept any non-empty ≤ 100 chars so legacy restore does not 400. **Re-check distinct `status` values in the Lovable backup before data load.** |
| playwright_code | max 512 KiB |
| assertion_spec JSON | **768 KiB** (includes `__reference_playwright_code`) **or** reference code 512 KiB + remainder 256 KiB |
| sql_text | max 256 KiB |
| filter label / map labels | max 200 |
| filters jsonb | max 32 KiB |
| result actual/expected/diff/analysis | **≤ 2 MiB** per field on sync write |

**Data-load check (before Lovable/backup import):** re-check that the largest existing `playwright_code`, `assertion_spec`, and `sql_text` values in the Lovable backup fit under every cap above. **Also re-check distinct `scenarios.status` values in the Lovable backup before data load (G2).**

### Audit (`admin_audit_log`) — E7

`target_type` = **table name**. Actions (meta: ids/lengths/flags only — **never** code, SQL bodies, or secrets):

| action | target_type |
|---|---|
| `scenario.duplicate` | `scenarios` |
| `scenario.delete` | `scenarios` |
| `script.persist` | `scripts` |
| `script.credential_override` | `scripts` |
| `report.apply_credentials` | `reports` |
| `report.binds` | `reports` |
| `filter_matrix.apply` / `filter_matrix.apply_all` | `scenario_filter_matrix` |
| `filter_key_map.push_workstream` | `scenario_filter_key_map` |
| `results.sync` | `test_results` |
| `results.delete_log` | `test_results` |

Skip blur-level title patches.

---

## 9. Tests, empty-DB, seed

### Tests (`rtb_test`)

| Case | Assert |
|---|---|
| Authz | Unauth 401; user 2xx on scenario GET/PATCH/script; CSRF on writes |
| No secrets | Options + scenario detail never contain `password_secret_ref` / PEM |
| Canonical script | Empty DB → GET script null; PUT insert once; second PUT updates same id; snapshot row appears |
| Versions list | No full `playwright_code` in list; single-version GET has body |
| Filter matrix | CRUD / replace; scenario delete-preview counts matrix |
| Duplicate | New scenario id; script cloned; matrix cloned; mappings stay on report |
| SQL templates | List without bodies; GET selected has `sql_text` |
| FE source | rtb ScenarioDetail uses `/api/v1/scenarios`; ACTIONS disabled with “Not migrated yet” |
| Regression | Full pytest + vitest; 0 new vs known 20 |

### Empty-DB / missing scenario

| State | Behaviour |
|---|---|
| Unknown id | 404 `{error:not_found}` |
| Scenario, no script | Editor empty; Generate Script button **disabled** (ACTION) |
| No filter combos | Empty list under Add (parity) |
| No templates | SQL tab empty bind |

### Local seed (fake only)

- One workstream + screen + 1–2 scenarios (warehouse_match + reference_match).
- One script with short fake Playwright; assertion_spec KPI stub; no real passwords.
- One filter combo; one FE↔BE map; one report-scoped SQL template with `SELECT 1`.
- Optional `test_results`/`runs` for Latest result VIEW.
- Never commit secrets.

---

## 10. Alembic `0003`

**Prefer none.** Snapshot triggers already on local schema.  
`scenario_filter_matrix` lacks FK to `scenarios` in `05_post_load` — app already deletes manually. Adding FK would be a **0003** (call out explicitly if desired; not required for editor migrate).

Do **not** reintroduce `scripts.updated_at` unless product insists (would be 0003 + FE order change).

---

## 11. Suggested sub-batches (size L → split)

| Sub-batch | Scope | Est. | Status |
|---|---|---|---|
| **7a — Shell VIEW + meta** | Route on; GET scenario; ScenarioMeta PATCH; History list/restore; Duplicate (+ delete API wrappers, **no** new Delete UI); options for binds; gate all ACTIONS | M | **accepted** (F1–F4 fixed) |
| **7b — Script + filters + SQL bind** | Canonical script GET/PUT (parity + FOR UPDATE); ScriptHistory; FilterCombinations + key map; **reuse** `/api/v1/sql-templates` (+ usage before save); warehouse/reference_url binds | L | **accepted** (G1–G5 then 7c) |
| **7c — Latest result VIEW + sync WRITEs** | Latest results; sync (shape/size + scenario-scoped); delete execution log (scenario results only; run iff empty; preview+txn); still no ACTIONS | M | **done — awaiting approval** |

Stop after each sub-batch for approval.

---

## 12. Amendments (approved) — apply to 7a/7b/7c

| ID | Rule |
|---|---|
| **E1** | Ownership: every nested id must belong to its parent (`version_id`→scenario, `combo_id`→scenario, key-map→report, template/cred/warehouse must exist). Mismatch → **404** `{error:"not_found"}` (not 403). **IDOR test per nested route.** |
| **E2** | `assertion_spec` cap **768 KiB** (or ref code 512 + rest 256). Re-check Lovable backup maxes before data load. |
| **E3** | Canonical script (7b): port `canonicalScript.ts` exactly; PUT in one txn with `SELECT … FOR UPDATE` on scenario; concurrent first-save test; last-write-wins otherwise. |
| **E4** | SQL templates (7b): reuse existing `/api/v1/sql-templates`; show “used by N scenarios” before save of shared templates. |
| **E5** | Delete execution log (7c): only this scenario’s `test_results`; delete run only if no remaining results; one txn; delete-preview first. |
| **E6** | Results sync (7c): validate shape/size; only touch `test_results` for this scenario’s runs. |
| **E7** | Audit actions as in §8 (table `target_type`); no code/SQL/secrets in meta. |
| **E8** | No new UI controls (e.g. **no** Delete on ScenarioDetail). Leave `note_memory` / `operator_notes` behaviour unchanged (open question for Mayank). |

---

## 13. Approval gate

**7a approved** with E1–E8. Implement 7a only; STOP for pytest + vitest vs known 20.  
**Out of 7a:** script/filters/SQL bodies, results sync, all Deno ACTIONS, workers, AWS/RDS.
