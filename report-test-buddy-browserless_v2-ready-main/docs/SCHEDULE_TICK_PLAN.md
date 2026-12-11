# §7 #12 `schedule-tick` (scheduled runs)

**Status:** **#12a BUILT** (full ticker). Decisions 1–4, 6 + R1–R6 locked.  
**Constraints:** Local only; no commit; no RDS/AWS; no secrets. **#9 paused.**  
**Baselines:** Vitest **18**; Pytest **421**.

---

## Decisions (approved)

| # | Decision |
|---|---|
| 1 | Scheduler loop **inside the worker** (`SCHEDULER_ENABLED` / `SCHEDULER_INTERVAL_S`). Optional standalone `python -m rtb_backend scheduler` shares the same code; **ECS default = inside worker**. |
| 2 | **409 busy → slot spent** (CAS already done); log; no retry until next cron window. |
| 3 | **`next_run_at` untouched.** |
| 4 | **No HTTP tick endpoint.** |
| 6 | **`created_by=NULL`** (Deno has no owner on scheduled runs). |

### R1–R6

| ID | Requirement | Done |
|---|---|---|
| R1 | Cron parity via goldens from **real** `cron-parser@4.9.0` (`scripts/gen-schedule-tick-cron-fixtures.mjs`); ≥25 cases incl. DST; pytest | **28** fixtures |
| R2 | `SCHEDULER_ENABLED` default **false**; one log line at worker start | `.env.example` + `start_scheduler_thread` |
| R3 | CAS `last_run_at IS NOT DISTINCT FROM old`; two concurrent ticks → one orchestrate | pytest |
| R4 | Deno ticker cannot hit RTB/Python DB (cite below); cutover: disable Deno ticker + Supabase pg_cron | this doc + RDS checklist |
| R5 | After Lovable/data load: `UPDATE schedules SET last_run_at = now() WHERE enabled` (operator runs) | checklist text |
| R6 | Remove rtb “nothing fires” banner | `Settings.tsx` |

---

## 1. Deno parity (cite)

**Source:** `supabase/functions/schedule-tick/index.ts`.

| Topic | Lines | Behaviour |
|---|---|---|
| Load | **L29** | `enabled = true` |
| Baseline | **L36** | `last_run_at` else `created_at` |
| TZ + cron | **L37–41** | `timezone \|\| "UTC"`; `cron-parser` `prev()` |
| Due | **L69** | `prev > baseline` |
| Claim | **L74–86** | CAS `last_run_at = now` **before** fire |
| Fire | **L6–14** | `trigger_source: "schedule"` + `schedule_id` |
| 409 | **L15** | `ok: false`; claim kept |
| Missed | **L41+L69** | **Catch up once** (single `prev`) |

**Trigger today:** `backend/server.ts` `startScheduleTicker()` **L160–247** (~60s). Live Supabase `pg_cron` also exists (not in repo) — dual-driver risk.

### R4 — Deno ticker vs RTB/Python DB

Deno `schedule-tick` uses **only** `getSupabase()` → PostgREST (`llm.ts` **L272–284** requires `SUPABASE_URL` + key). It does **not** call `withRdsSql` / `DATABASE_URL` (`db.ts` / `pg.ts`, gated by `DB_BACKEND=rds`).

Local RTB/Python schedules live on **`DATABASE_URL`** (Postgres `:55432`). There is **no shared write path**: the Deno in-process ticker cannot mutate the Python schedules table unless someone pointed `SUPABASE_URL` at a PostgREST that fronts that same DB (not the local RTB setup).

**Cutover / deploy checklist:**

1. Set Python `SCHEDULER_ENABLED=true` on the worker task when ready to fire.  
2. Set Deno `SCHEDULE_TICK_ENABLED=false` (or stop the Deno gateway ticker).  
3. Disable Supabase `pg_cron` jobs (`schedule-tick-every-minute` / `schedule-tick-managed`) so nothing double-fires against a shared `schedules` table.  
4. Prefer **one** driver only.

### R5 — Data-load burst guard (operator SQL — you run it)

After loading a Lovable / Supabase backup into the RTB DB, **before** enabling the scheduler:

```sql
UPDATE public.schedules
   SET last_run_at = now()
 WHERE enabled = true;
```

This spends the “due” window so the first tick does not catch-up-fire every historical schedule. (`next_run_at` left alone.)

---

## 2. Python (#12a)

| Piece | Location |
|---|---|
| Cron prev/due | `jobs/schedule_cron.py` (`croniter` + DST wall-clock; goldens) |
| Tick + CAS + enqueue | `jobs/schedule_tick.py` → `enqueue_orchestrate(..., trigger_source="schedule", created_by=None)` |
| Worker embed | `jobs/worker.py` → `start_scheduler_thread()` |
| Standalone | `python -m rtb_backend scheduler` |
| Fixtures | `tests/fixtures/schedule_tick_cron.json` (28) |
| Generator | `scripts/gen-schedule-tick-cron-fixtures.mjs` |

Env: `SCHEDULER_ENABLED` (default false), `SCHEDULER_INTERVAL_S` (default 60, floor 15).

---

## 3. FE (E8 / R6)

Removed rtb-only banner in `Settings.tsx` Schedules tab. Supabase mode unchanged. No new UI.

---

## 4. STOP

**#12a complete — awaiting approval for any follow-up.** #9 remains paused.
