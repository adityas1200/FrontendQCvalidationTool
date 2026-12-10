# Tests + Runs — simple ACTIONS POC plan (plan only)

**Status:** approved + implemented (2026-12-09). Local `:55432` only.  
**Rules:** local postgres:18 `:55432` / `rtb` + `rtb_test` only; nothing to RDS/AWS; no commit; no secrets.  
**Related:** [`TESTS_AND_RUNS_VIEW_POC_PLAN.md`](./TESTS_AND_RUNS_VIEW_POC_PLAN.md) (VIEW done), [`RDS_CUTOVER_PLAN.md`](./RDS_CUTOVER_PLAN.md) §1.4, [`SCREEN_MIGRATION_ORDER.md`](./SCREEN_MIGRATION_ORDER.md) Batches 2+4, [`db/rds/DRIFT_NOTE.md`](../db/rds/DRIFT_NOTE.md).

Default `VITE_AUTH_MODE=supabase` stays unchanged. RTB keeps supabase mode paths intact.

**In scope ACTIONS:** cancel run, delete run, defer scenario (+ `note_memory`), restore deferred, save RCA/analysis (+ `operator_notes`).  
**Out of scope (stay “Not migrated yet”):** Run / Run combo / Propose fix (`agent-orchestrate`, `agent-heal`).

---

## 1. Routes

| UI | Path | Components |
|---|---|---|
| Tests execution status | `/scenarios` (+ deferred list) | `Scenarios.tsx`, `ScenarioResultCard.tsx` |
| Runs | `/runs` | `Runs.tsx` |
| Run detail | `/runs/:id` | `RunDetail.tsx`, `RunScenarioCard.tsx` |

---

## 2. Every Supabase call today (ACTIONS only) → rows written

No `invokeFunction` for these five. All are browser PostgREST.

### 2.1 Cancel run

| file:line | Call | Rows written |
|---|---|---|
| `Runs.tsx:345–352` | `runs.update({ status, finished_at, summary }).eq("id")` | `runs.status='cancelled'`, `finished_at=now`, `summary` merge `{ in_progress:false, cancelled:true }` (keeps prior keys) |
| `RunDetail.tsx:303–310` | same | same |

- UI only when `status === "running"`; UPDATE has **no** `.eq("status","running")`.
- **Locks:** lock = `runs` with `status='running'` (`useExecutionLocks` / `GET /api/v1/execution-locks`). Cancel flips status → row leaves lock set. No separate lock table.
- Orchestrator polls cancel cooperatively (`supabase/functions/_shared/run-cancellation.ts`); not an FE invoke from these pages.
- Related (Screens, not this batch UI): `Reports.tsx` cancel uses `cancelled_from:"screens_ui"` + `.eq("status","running")`.

### 2.2 Delete run

| file:line | Call | Rows written |
|---|---|---|
| `Runs.tsx:221` | `runs.delete().eq("id")` | DELETE `runs` |
| `RunDetail.tsx:330` | same | same |

- `test_results` (and `operator_notes` via FK) cascade `ON DELETE CASCADE`. FE does not delete children explicitly.
- No delete-preview today (confirm dialog only).

### 2.3 Defer scenario (+ `note_memory`)

| file:line | Call | Rows written |
|---|---|---|
| `ScenarioResultCard.tsx:137` | `scenarios.update({ deferred:true })` | `scenarios.deferred=true` |
| `ScenarioResultCard.tsx:138–144` | `note_memory.insert` | `scenario_id`, `signature:"ignore_future"`, `decision:"ignore_future"`, `reason:"Deferred from results view"`, `weight:2` |
| `RunScenarioCard.tsx:124` | `scenarios.update({ deferred:true })` **only** | **No** `note_memory` (parity gap) |

### 2.4 Restore deferred

| file:line | Call | Rows written |
|---|---|---|
| `Scenarios.tsx:241` | `scenarios.update({ deferred:false })` | `scenarios.deferred=false` |

- Does **not** delete existing `note_memory` rows.

### 2.5 Save RCA / analysis (+ `operator_notes`)

| file:line | Call | Rows written |
|---|---|---|
| `ScenarioResultCard.tsx:151` | `test_results.update({ analysis: body })` | `test_results.analysis` |
| `ScenarioResultCard.tsx:152–157` | `operator_notes.insert` | `test_result_id`, `scenario_id`, `note_type:"rca_update"`, `body` |
| `RunScenarioCard.tsx:131` | `test_results.update({ analysis })` **only** | **No** `operator_notes` (parity gap) |

### Explicitly NOT this batch

| file:line | Call | Stay |
|---|---|---|
| `ScenarioResultCard.tsx:127` / `RunScenarioCard` | `invokeFunction("agent-heal")` | Not migrated |
| `ScenarioResultCard.tsx:168+` / Run combo | `invokeFunction("agent-orchestrate")` | Not migrated |

---

## 3. Access (§1.4) + CSRF

| Action | Authz | CSRF |
|---|---|---|
| Cancel / delete run | **Any authenticated** (`require_user`) — business table | Required on POST/DELETE |
| Defer / restore | **Any authenticated** | Required on PATCH/POST |
| Save analysis | **Any authenticated** | Required on PATCH/POST |
| Schedules / secrets | admin-only — **out of scope** | — |

Unauth → 401; `must_change_password` → 403 `password_change_required` (existing deps).

---

## 4. Proposed `/api/v1` surface

Reuse where present; extend for preview / note_memory / analysis / parity.

| Method | Path | Purpose | Notes |
|---|---|---|---|
| POST | `/api/v1/runs/{id}/cancel` | Cancel | **Exists** (`screens/writes.cancel_run`). Tighten: only `status IN ('running','queued')` else **409** `not_running`. Summary merge: keep existing keys + `{ cancelled:true, in_progress:false, cancelled_from:"runs_api" }` (parity with list UI `cancelled`/`in_progress`; `cancelled_from` distinguishes API). Response: `id`, `status`, `finished_at`, sanitized `summary`. |
| GET | `/api/v1/runs/{id}/delete-preview` | Preview counts | **New.** `{ run_id, status, can_delete, result_counts:{ pass, fail, pending, total }, blocking_reason? }`. `can_delete=false` when status is `running`/`queued`. |
| DELETE | `/api/v1/runs/{id}` | Delete | **Exists.** Change: reject `running`/`queued` with **409** `run_active`. One DB transaction (DELETE run → cascade). Return 204 or `{deleted:true}` consistently. |
| POST | `/api/v1/scenarios/{id}/defer` | Defer + note_memory | **New** (or extend PATCH). Sets `deferred=true`; inserts `note_memory` row (same fields as Status card). Idempotent last-write-wins on `scenarios.deferred`. |
| POST | `/api/v1/scenarios/{id}/restore` | Restore | **New** (or PATCH `deferred=false`). Does not delete `note_memory`. |
| PATCH | `/api/v1/test-results/{id}/analysis` | Save RCA | **New.** Body `{ analysis }` — trim; max length (e.g. 20k chars); empty → 400. Updates `test_results.analysis` (last-write-wins); inserts `operator_notes` (`note_type=rca_update`). |

Existing `PATCH /api/v1/screens/{report_id}/scenarios/{scenario_id}` can set `deferred` but **without** `note_memory` — Screens editor may keep that; Status/Runs ACTIONS use the dedicated defer/restore endpoints so `note_memory` is always written on defer.

FE: enable buttons in rtb; call thin helpers in `src/api/runs.ts` / `testsStatus.ts` (or `api/runsActions.ts`). Invalidate VIEW query keys. Keep supabase-mode PostgREST paths.

---

## 5. Behaviour rules (implementation)

1. **Cancel** — only `running` or `queued`; else 409. Same terminal status `cancelled` and summary fields as §4. Releases execution locks by status change. CSRF.
2. **Delete** — preview first (UI); running/queued → 409; one transaction + FK cascade; CSRF.
3. **Defer** — input: none beyond scenario id; write `scenarios` + `note_memory` (Status-card shape). **Restore** — `deferred=false` only. **Save analysis** — length limit; last-write-wins on `analysis`; append `operator_notes`.
4. **Audit** — every defer / restore / analysis save / cancel / delete: append `admin_audit_log` (shared audit store) with `actor`, `action`, `target` (run/scenario/test_result id), timestamp, IP; **no** analysis body / passwords in `meta` (store lengths / ids only).
5. **Parity** — Run detail defer/RCA must match Status card (`note_memory` + `operator_notes`), closing today’s gaps.
6. **Out of scope** — orchestrate / heal remain disabled + “Not migrated yet”.

---

## 6. Tests (local `rtb_test` `:55432`)

| Case | Assert |
|---|---|
| Authz matrix | Unauth 401; user 2xx on cancel/delete/defer/restore/analysis; admin same; CSRF 403 without header |
| Cancel running | 200, status cancelled, summary keys, lock query empty for that run |
| Cancel completed | 409 `not_running` |
| Delete preview | Counts match `test_results`; `can_delete` false when running |
| Delete running | 409; row still present |
| Delete finished | 204/200; run + results gone (cascade) |
| Defer | `deferred=true` + `note_memory` row; restore flips flag; note_memory retained |
| Analysis | Updates text; `operator_notes` inserted; oversize 400; last write wins |
| Rollback | Failed mid-write leaves no partial defer without note_memory (single txn) |
| Audit | Actions logged; analysis text / secrets absent from meta |
| Secrets | Responses have no `password_hash` / tokens / supabase signed URLs |
| FE rtb | Source tests: pages call `/api/v1` helpers; no `supabase.co` in ACTION paths; orchestrate/heal still gated |

Regression: full pytest + vitest (0 new failures vs known 20). Confirm 0 `*.supabase.co` on `/scenarios`, `/runs`, `/runs/:id` ACTION flows in rtb.

---

## 7. Demo (after implement)

1. Start a running run (or seed `status=running`) → Cancel → disappears from execution locks; status cancelled.
2. Finished run → Delete preview → delete → gone from list.
3. On Tests status: Defer → appears under deferred; Restore.
4. Save RCA on a fail result → analysis shows; operator_notes row present.
5. Network: no `*.supabase.co` on those clicks.

---

## 8. Approval gate

Reply approving this **Tests + Runs simple ACTIONS** plan to implement.  
Orchestrate / heal / Propose fix stay out of this batch.

---

## 9. Implementation notes (amendments applied)

### FK cascade (`db/rds` 02 + 05)
- `test_results_run_id_fkey` → `runs(id)` **ON DELETE CASCADE** (present in `05_post_load_constraints.sql`).
- `operator_notes_test_result_id_fkey` → `test_results(id)` **ON DELETE CASCADE** (present).
- The 8 FKs dropped 4 Dec (`DRIFT_NOTE`) are unrelated (playwright_jobs / versions / prerun / filter_matrix).
- Delete still removes `operator_notes` then `test_results` then `runs` in one transaction so missing FKs cannot leave orphans.

### Cancel
- Active status used today: **`running` only**. Seed/demo has no `queued`.
- Atomic `UPDATE … WHERE id AND status = ANY(active) RETURNING`; 0 rows → 409 `not_running`.
- `cancelled_from`: **`runs_ui`** (Screens path may pass `screens_ui`). `run-cancellation.ts` only reads `runs.status === "cancelled"` — compatible.
- Concurrency: `test_cancel_vs_finish_race`.

### Analysis
- Demo `rtb` max `length(analysis)` observed: **37**. Limit set to **100 KiB** (`ANALYSIS_MAX_CHARS = 102400`).
- Empty/whitespace: FE no-op (`if (!body.trim()) return`); API **400** `invalid_input`.

### Audit
- **`admin_audit_log` already exists** (Alembic `0002_admin_audit_log`). Reused for run/scenario/analysis actions. **RDS:** apply `0002_admin_audit_log` later (not in `db/rds` yet).

### Defer twice
- Status path keeps today’s behaviour: **duplicate `note_memory` rows** on each defer.

### Open product question (do not “fix” in code)
- **Run detail defer/RCA intentionally diverge from Status:** Run detail does **not** write `note_memory` / `operator_notes`. Status does. Documented; no behaviour change this batch.

### Demo
1. Cancel a `running` run → status `cancelled`, off execution locks; Network no `*.supabase.co`.
2. Delete finished run after preview → 0 orphan `test_results` / `operator_notes`.
3. Status: defer twice → 2 `note_memory` rows; restore; save RCA → `operator_notes`.
4. Run detail: defer/RCA without those side tables; Propose fix still “Not migrated yet”.
