# Worker foundation plan (plan only)

**Status:** plan only — awaiting approval. No implementation in this pass.  
**Rules:** local Postgres `:55432` / `rtb` + `rtb_test` only; nothing to RDS/AWS until approved; no commit; never print secrets.  
**Python auth:** cookie + `DATABASE_URL` only — **no** `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` in the Python worker/BFF.

This doc is **batch #0** before Deno ACTION ports in `MIGRATION_INVENTORY.md` §7.

---

## a. LLM client (`callAgent` port)

Port `supabase/functions/_shared/llm.ts` → `backend_py` module (e.g. `rtb_backend/llm/`), used by heal/analyze/scenarios/scripts/chat.

| Concern | Today (Deno) | Python plan |
|---|---|---|
| Config lookup | `agent_model_config` by `agent_key` (model, temperature, system_instruction); skip on error → defaults | Same table via SQLAlchemy/`DATABASE_URL`; same fallback |
| Key / URL | `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL` (default Magentic host), `CLAUDE_MODEL` / `ANTHROPIC_MODEL` | Same **env names**; resolve model via `resolveClaudeModel` parity |
| HTTP | Messages API; top-level `system`; `max_tokens` default 8192 (scripts 16000); timeout default 240s; 3 attempts + 2s backoff on timeout/network | `httpx`/`aiohttp` with same caps; honour `HTTP(S)_PROXY` / `NO_PROXY` |
| Logging | Logs agent key, model, URL, body_bytes — **must not** log prompts, API keys, or message content | Structured logs: agent_key, model, duration_ms, status, byte size only; secret masker on all log lines |
| Errors | Surface Anthropic status + truncated body | Map to `{error:code}`; never echo raw upstream bodies to FE |

**Out of scope for #0:** Bedrock swap; streaming (needed later for `#7 script-agent-chat` SSE).

**Tests:** fake HTTP transport; assert no prompt/secret in log captures; config miss → defaults.

---

## b. Credentials (MSTR + Snowflake)

**Keep today’s DB resolution — Secrets Manager is optional later, not required for cutover.**

| Source | Usage |
|---|---|
| `credential_profiles` | MSTR login (username + secret ref or literal per existing columns) inside Browserless-executed Playwright |
| `warehouse_connectors` | Snowflake account/host/role/warehouse + `password_secret_ref` / `token_secret_ref` / key-pair fields / authenticator |

Resolution parity with `_shared/snowflake-auth.ts` `resolveSnowflakeSecret`:

- If ref matches `^[A-Z][A-Z0-9_]*$` → read **process env** of that name.
- Else treat as **literal** (legacy inline) for password kind only.

Python reads the same rows over `DATABASE_URL`. No new secret columns in #0 unless product requires; if a new column appears → Alembic **0003**.

---

## c. Long-running jobs

### Options

| Option | Pros | Cons |
|---|---|---|
| **A. FastAPI `BackgroundTasks`** | Simple; same process | Dies on worker restart; poor cancel; no multi-instance; ties up uvicorn workers |
| **B. Postgres job table + worker (`SELECT … FOR UPDATE SKIP LOCKED`)** | Durable; cancel via row status; multi-worker safe; fits existing Postgres; no new infra | Need worker process/loop; schema (Alembic 0003) |
| **C. External queue (SQS/Redis)** | Scale / isolation | New AWS/runtime dependency; overkill for current concurrency |

### Recommendation: **B — Postgres job table + worker process**

Aligns with local-only rules, execution-lock semantics, and cancel/timeout needs without SQS.

**Sketch (Alembic 0003):** `worker_jobs` (name TBD):

- `id uuid PK`, `kind text`, `payload jsonb`, `status` (`queued|running|succeeded|failed|cancelled`), `run_id uuid null`, `created_by`, `created_at`, `started_at`, `finished_at`, `error_code text`, `attempt int`, `locked_at`, `locked_by`
- Worker loop: `UPDATE … SET status='running', locked_by=:worker WHERE id=(SELECT id FROM … WHERE status='queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *`
- Concurrency: worker pool size capped by `ORCHESTRATE_CONCURRENCY` / `BROWSERLESS_CONCURRENT` (env names preserved)
- **Cancel:** FE already calls `POST /api/v1/runs/{id}/cancel` → set run cancelled **and** job `cancelled`; worker checks flag between steps / before Browserless call
- **Timeouts:** per-kind deadline; mark failed; release Browserless slot
- **Retries:** bounded `attempt`; only retryable kinds (LLM network); never auto-retry orchestrate mid-suite without product OK
- **Execution locks:** keep existing “active runs” / `useExecutionLocks` behaviour (running rows in `runs`); job row references `run_id`
- **Container restart mid-run:** on startup, reclaim `running` jobs older than lease / mark failed-interrupted; do not leave zombie `runs.status=running` (reconcile like cancel)

**Not** BackgroundTasks for orchestrate/runtime. BackgroundTasks OK only for tiny fire-and-forget (audit fan-out) if ever needed.

Deploy shape (Mayank — §8): same ECS task sidecar loop vs separate worker service.

---

## d. Screenshots / artifacts (S3)

| Topic | Plan |
|---|---|
| Replace | Supabase Storage → **S3** (prod) |
| Layout | `s3://{bucket}/runs/{run_id}/scenarios/{scenario_id}/{artifact_id}.{png\|json}` |
| Access | Presigned GET (short TTL) for UI; worker uses IAM role / local keys |
| Retention | Lifecycle rule (e.g. 30–90d) — confirm with Mayank |
| Local dev | Filesystem under `backend_py/.data/artifacts/` **or** MinIO on localhost; same key layout |
| DB | Store object key (not bytes) on `test_results.screenshot_url` / equivalent; migrate URL shape when runtime ports |

No Supabase storage client in Python.

**Open item (batch #0):** old Supabase Storage screenshots are **NOT migrated** by this batch.

---

## e. Browserless + Playwright scripts

- **Keep scripts as JavaScript** (canonical `scripts` / versions tables).
- Python worker sends code to Browserless **`/function`** exactly as `playwright-runtime` does today — **no rewrite to Python Playwright**.
- **MSTR login** stays inside the Browserless function using `credential_profiles` (env-or-literal secret resolution).
- `headless-trace` callbacks: worker exposes equivalent callback base URL or folds step timing into runtime response (decide in #10).

Env (names only): `BROWSERLESS_HOST`, `BROWSERLESS_TOKEN`, `BROWSERLESS_TIMEOUT_MS`, optional `BROWSERLESS_CONCURRENT`.

---

## f. Snowflake auth modes

From `_shared/snowflake-auth.ts` modes: **`password`**, **`token`**, **`keypair`**, **`sso` / `externalbrowser`**.

| Mode | ECS headless? | Plan |
|---|---|---|
| password | yes | Supported via `password_secret_ref` → env/literal |
| token (OAuth/PAT) | yes | Supported via `token_secret_ref` |
| keypair (JWT) | yes | Supported via key material refs already on connector |
| **SSO / externalbrowser** | **no** | Cannot open a browser on ECS |

**SSO flag:** inventory connectors with `authenticator` in (`sso`, `externalbrowser`) or SSO URL — report count/ids to Mayank (no secrets).  
**Proposed alternative:** service auth (password, key-pair, or token) for automation; keep SSO only for interactive Settings “Test connection” on a developer machine / bastion — or a small SSO sidecar is **not** assumed for ECS.

---

## g. `GET /api/v1/admin/connectivity` (admin only)

One admin-gated probe (CSRF not required for GET; still authz + audit optional):

| Check | How | Response field |
|---|---|---|
| Anthropic | Minimal Messages call via LLM client (or models list if cheaper) | `ok` / `failed`, `duration_ms` |
| Snowflake | Use one configured connector in **non-SSO** mode only; `SELECT 1` | same |
| Browserless | Health endpoint used today (`browserless-health`) | same |
| MSTR | Browserless `/function` tiny login+goto using a chosen credential profile + URL | same |

**Never** return secrets, tokens, HTML, LLM text, or warehouse rows — only `{ checks: [{ name, ok, duration_ms, error_code? }] }`.

Distinct from `#1 db-smoke` → `GET /api/v1/health/db` (DB only, ECS health).

---

## h. ECS task settings (env names only)

**Required for worker/API (no Supabase service role):**

- `DATABASE_URL`
- `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL`, optional `CLAUDE_MODEL`, `ANTHROPIC_FETCH_TIMEOUT_MS`
- `BROWSERLESS_HOST`, `BROWSERLESS_TOKEN`, optional `BROWSERLESS_TIMEOUT_MS`, `BROWSERLESS_CONCURRENT` / `ORCHESTRATE_CONCURRENCY`
- Cookie/session secrets already used by BFF (existing names)

**Artifact store (S3) — set identically on API and worker tasks:**

| Env var | ECS value | Notes |
|---|---|---|
| `ARTIFACT_BACKEND` | `s3` | Default `filesystem` (local only — disk is not shared on ECS) |
| `ARTIFACT_S3_BUCKET` | `<your-artifact-bucket>` | **Required** — API/worker refuse to start without it |
| `ARTIFACT_S3_REGION` | `<aws-region>` | Default `us-east-1` |
| `ARTIFACT_S3_ENDPOINT` | *unset* | Unset → real AWS regional endpoint. Set only for local S3 emulators |
| `ARTIFACT_S3_ACCESS_KEY` / `ARTIFACT_S3_SECRET_KEY` | *unset* | Unset → default credential chain (**ECS task role**). Set both or neither |

In `s3` mode there are no MinIO fallbacks (`MINIO_*`, `127.0.0.1:9000`, `minioadmin`, `rtb-artifacts`). Startup logs only `backend`, `bucket`, `region`.
Key prefixes written: `runs/` (screenshots) and `job-code/` (ephemeral script bodies) — must match the bucket's 1-day lifecycle rules.
Task role needs `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject` on `arn:aws:s3:::<bucket>/runs/*` and `/job-code/*` (+ `kms:GenerateDataKey`/`kms:Decrypt` if SSE-KMS).

**Proxy / TLS (Bayer):** `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` (include Magentic + Browserless hosts as needed); mount **Bayer root CA** / `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` if corp TLS inspection applies.

Do **not** set `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` on Python tasks.

---

## i. Logging + tests

- Logger: JSON lines with `request_id`, `job_id`, `run_id`, `user_id` (no email in hot path if avoidable).
- Reuse/extend existing secret masker (passwords, JWTs, `sk-`, Bearer, Snowflake keys).
- **Pytest:** inject fakes for Anthropic, Snowflake, Browserless — **zero** real outbound calls in CI/local pytest.
- Vitest: keep J1 static scan; no live connectivity in unit tests.

---

## Suggested #0 delivery slices (when approved)

1. LLM client + fakes + masker tests  
2. Credential resolution helpers (MSTR/Snowflake) reading DB only  
3. Alembic **0003** `worker_jobs` + worker loop skeleton (no Browserless yet)  
4. Artifact store filesystem/MinIO adapter + key layout  
5. `GET /api/v1/health/db` + `GET /api/v1/admin/connectivity` stubs/fakes  

Then proceed §7 `#1`… with foundation imported by each ACTION port.
