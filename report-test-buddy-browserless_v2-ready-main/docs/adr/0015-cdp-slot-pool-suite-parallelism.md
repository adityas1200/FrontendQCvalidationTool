# ADR 0015 — CDP slot pool for brand-suite headless parallelism

## Status

Accepted

## Context

Brand-suite headless PCC runs use `prefer_cdp: true` so each scrape gets an isolated Playwright `browser.newContext()`. The zip codebase serialized **all** CDP jobs with a global `withCdpLock`, which was safe but slow (~6T for 3 scenarios × main+ref). We need bounded parallelism without shared cookies, contexts, pages, or live-trace hooks.

## Decision

1. Replace the global single-job lock with a **process-local CDP slot pool** (`browserless-cdp-slots.ts`) sized to `BROWSERLESS_CONCURRENT` (default 3, cap 10).
2. Every CDP job: acquire slot → `connectOverCDP` → `newContext()` → run wrapped script → close context/browser → release slot in `finally`.
3. `SUITE_MAIN_REF_PARALLEL` (default **false**): when true, main and reference of the same scenario run concurrently in separate slots.
4. Slot wait timeout defaults to `CDP_SLOT_WAIT_MS=120000`. On timeout, suite/`prefer_cdp` runs fail with `cdp_slot_wait_timeout` and **do not** fall back to `/chromium/function`.
5. Cold MSTR logins (missing, empty, expired cookies, or loginPage evidence) are serialized per credential profile; warm sessions stay parallel.

## Process model (important)

Local / Docker / VDI use [`backend/server.ts`](../../backend/server.ts): **one long-lived Deno process** hosts all edge functions, including `playwright-runtime`. In that deployment the in-memory slot pool **does** cap concurrent CDP jobs across concurrent HTTP requests.

If `playwright-runtime` were ever run as **hosted Supabase Edge isolates** (one isolate per request, or multiple backend replicas), the in-memory pool would **not** be a global cap. In that case **Browserless `CONCURRENT` / `QUEUED`** is the real cluster-wide limit. Prefer the long-lived backend for suite runs (already the documented local path).

## Mode B risk (`SUITE_MAIN_REF_PARALLEL=true`)

Main and reference can reuse the **same MicroStrategy Library session cookies at the same time** in two contexts. That can stress server-side session affinity or mutual logout. Keep the default **false**; enable Mode B only with warm sessions and after validating brand suites.

## Consequences

- Mode A (`SUITE_MAIN_REF_PARALLEL=false`, concurrency 3): up to 3 browsers; wall time ~2T for 3 scenarios with main→ref.
- Mode B: jobs fill free slots (still ≤ `BROWSERLESS_CONCURRENT`); faster when warm sessions exist; higher session-contention risk.
- Slot release is guaranteed on script failure/timeout via `finally`.
