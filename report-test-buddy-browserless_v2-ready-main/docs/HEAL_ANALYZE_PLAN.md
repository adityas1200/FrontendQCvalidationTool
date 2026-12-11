# Plan: §7 #2 `agent-heal` + #3 `agent-analyze`

**Status:** APPROVED + built (P1–P6; apply/reject rolled back per Q1 / E8).  
**Rules:** local Postgres `:55432` / `rtb` + `rtb_test` only; nothing to RDS/AWS until approved; no commit; never print secrets.

---

## 1. Deno behaviour (reference)

### 1.1 `agent-heal` — `supabase/functions/agent-heal/index.ts`

| Step | Lines | Behaviour |
|---|---|---|
| Auth | L7–9 | `requireAuth` |
| Input | L11 | `{ test_result_id }` |
| Read | L13–15 | `test_results` + scenarios/reports; canonical `scripts` |
| Prompt | L17–19 | heal system + Failure JSON + Current script |
| LLM | L19 | `callAgent({ agentKey: "heal", json: true })` |
| Write | L22–25 | `healing_proposal`, `healing_status = "proposed"` |
| Output | L27 | `{ proposal }` |

### 1.2 `agent-analyze` — `supabase/functions/agent-analyze/index.ts`

| Step | Lines | Behaviour |
|---|---|---|
| Input | L10 | `{ test_result_id }` |
| Read | L12–17 | test_results + scenarios; `note_memory` ignore weights |
| Write | L26–30 | `analysis`, `severity`, `rank_score` |
| Caller | orchestrate ~L2878 | `callFn("agent-analyze", …).catch(() => {})` |

### 1.3 Columns (no 0004)

`analysis`, `severity`, `rank_score`, `healing_proposal`, `healing_status` (today: `none` → `proposed` only on cards).

---

## 2. Shipped API

| Endpoint | Who | Notes |
|---|---|---|
| `POST /api/v1/test-results/{id}/heal` | FE | Server sets `kind=heal`, payload `{test_result_id}`, `dedupe_key=heal:{id}`; CSRF; auth; **10/min** → 429 `rate_limited`; unknown id → 404 |
| `GET /api/v1/jobs/{id}` | FE | Own jobs; admin all; IDOR → 404. **No generic POST** |
| Analyze enqueue | Server only | `enqueue_analyze()` helper for orchestrate/tests — **no public HTTP** |

FE flow: enqueue → poll every **2s** → stop after **10 min** (`job_poll_timeout`) → refresh card; toast **error_code only** on failure; button label **Proposing…** while polling.  
Cards **show the proposal only** (parity with today) — no apply/reject UI in this migration (E8).

### Authz matrix (Q2)

| Call | Case | Expected |
|---|---|---|
| `POST …/heal` | unauthenticated | **401** |
| `POST …/heal` | no CSRF header | **403** `csrf_required` |
| `POST …/heal` | unknown `test_result_id` | **404** |
| `POST …/heal` | 11th enqueue in 60s (same user) | **429** `rate_limited` |
| `GET /api/v1/jobs/{id}` | unauthenticated | **401** |
| `GET /api/v1/jobs/{id}` | owner | **200** |
| `GET /api/v1/jobs/{id}` | another non-admin user | **404** |
| `GET /api/v1/jobs/{id}` | admin (any job) | **200** |
| `POST …/heal` while job `queued`/`running` | second click | **same `job_id`** (dedupe) |

---

## 3. P2 findings (no new apply/reject behaviour)

| Path | Location | Status |
|---|---|---|
| Propose fix | `ScenarioResultCard` / `RunScenarioCard` | RTB jobs (propose only) |
| Display proposal | same cards | Show-only — **unchanged** vs today |
| Approve (heal-**script**) | `ScenarioDetail.tsx` `approveHeal` ~L757–768 | Already Python `PUT …/script` in rtb; §7 #5 |
| Apply/reject card `healing_proposal` | **did not exist today** | **Not built** (E8); see Proposed for Mayank |

---

## 4. Prompt size caps — **intentional difference from Deno (P5)**

Deno sends uncapped expected/actual/diff/analysis/script into the LLM.  
Python applies caps in `jobs/prompt_caps.py` (analysis 8k, failure blob 16k, assertion_spec 16k, playwright head+tail 40k) + secret masker.  
This is an **intentional** hardening delta, not a parity bug.

---

## 5. LLM JSON (P3)

`try_parse_json` mirrors `_shared/llm.ts` `tryParseJson` (L287–298).  
On parse failure (`null`): **write nothing**, job `failed` / `error_code=llm_bad_output`.  
Never store or return raw LLM text.

---

## 6. FE gating

- **Ungated:** Propose fix (enqueue + poll)  
- **Still gated:** orchestrate / heal-script / ScenarioDetail auto-heal  
- Allowlist: **`agent-heal` entries removed** from both cards  

---

## Proposed for Mayank (not built)

**Heal apply / reject for card `healing_proposal`** (new UI + endpoints — deferred; E8 forbids new behaviour during migration).

Suggested design (when product OK):

| Endpoint | Behaviour |
|---|---|
| `POST /api/v1/test-results/{id}/heal/apply` | One txn: `put_canonical_script` from `patched_playwright_code` / `patched_assertion_spec` (G1: preserve `__reference_playwright_code`; snapshot trigger fires); set `healing_status=approved`; audit `script.persist` + `heal.apply` |
| `POST /api/v1/test-results/{id}/heal/reject` | Set `healing_status=rejected`; audit `heal.reject` |

**Guards required:**

1. **Apply only when** `healing_status = 'proposed'` (reject other statuses with 409/`invalid_healing_status`).  
2. **Stale check:** reject apply if the canonical script changed after the proposal was created (e.g. compare script `id`/`created_at` or a hash of `playwright_code`+`assertion_spec` captured on propose / stored on the proposal). Stale → 409/`heal_stale`.  
3. Authz/CSRF same as other writes; IDOR → 404.  
4. FE: Approve & save / Reject buttons only after product sign-off (not in migration batches).  
