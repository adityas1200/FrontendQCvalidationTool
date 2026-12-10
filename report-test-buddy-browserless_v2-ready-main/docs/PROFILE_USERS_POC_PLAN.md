# Profile + Users — POC plan (plan only)

**Status:** approved + implemented (2026-12-09). Local `:55432` only.  
**Rules:** local postgres:18 `:55432` / `rtb` + `rtb_test` only; nothing to RDS/AWS; no commit; no secrets.  
**Related:** [`SCREEN_MIGRATION_ORDER.md`](./SCREEN_MIGRATION_ORDER.md) Batch 2 (`/profile`) + Batch 6 (`/admin/users`), [`TESTS_AND_RUNS_VIEW_POC_PLAN.md`](./TESTS_AND_RUNS_VIEW_POC_PLAN.md), existing `backend_py` auth (`/api/v1/auth/*`, `/api/v1/users`).

Default `VITE_AUTH_MODE=supabase` stays unchanged. RTB keeps supabase mode paths intact.

---

## 1. Routes confirmed

| UI label (`rtbMigration.ts`) | Path | Page | In this plan? |
|---|---|---|---|
| **Profile** | `/profile` | `src/pages/Profile.tsx` | **Yes** |
| **Users** | `/admin/users` | `src/pages/AdminUsers.tsx` | **Yes** (admin-only) |
| Sign-in / bootstrap | `/auth` | `src/pages/Auth.tsx` | **Partial note only** — already rtb-wired for login; `bootstrap-admin` is supabase-mode only (out of FE migrate scope here; CLI `create-admin` covers local bootstrap) |

Today under `VITE_AUTH_MODE=rtb`: `/profile` → placeholder; `/admin/users` → `NotMigrated` behind `ProtectedRoute adminOnly`.

---

## 2. Every Supabase call / function invoke

### 2.1 `/profile` — `Profile.tsx`

| file:line | Call | Kind |
|---|---|---|
| :27 | `supabase.auth.updateUser({ password })` | **ACTION** (change password) |
| :15–16 | `useAuth()` (`user`, `roles`, `signOut`) | **VIEW** (via AuthContext; no direct PostgREST on this page) |
| :16 | `useTheme()` dark-mode switch | **Local only** (not Supabase) |

No `from(...)`, no Deno invoke on Profile today.

### 2.2 `/admin/users` — `AdminUsers.tsx`

| file:line | Call | Kind | Deno |
|---|---|---|---|
| :3 | `import { supabase }` | unused import | — |
| :21 | `invokeFunction("admin-users", {})` | **VIEW** (list) | **`admin-users`** action `list` |
| :30 | `invokeFunction("admin-users?action=set-role", { user_id, role, enable })` | **ACTION** | **`admin-users`** `set-role` |
| :38 | `invokeFunction("admin-users?action=delete", { user_id })` | **ACTION** | **`admin-users`** `delete` |
| :112 | `invokeFunction("admin-users?action=create", { email, password, role })` | **ACTION** | **`admin-users`** `create` |
| :151 | `invokeFunction("admin-users?action=reset-password", { user_id, password })` | **ACTION** | **`admin-users`** `reset-password` |

Edge map (`supabase/functions/admin-users/index.ts`): list (~:43), create (~:72), set-role (~:93), reset-password (~:109), delete (~:120).

### 2.3 Auth / bootstrap (context for Users; not a new screen)

| file:line | Call | Kind | Notes |
|---|---|---|---|
| `Auth.tsx` :49 | `invokeFunction("bootstrap-admin", { probe: true })` | **VIEW**/probe | **supabase mode only** (`if (rtb) return` at :43) |
| `Auth.tsx` :80 | `invokeFunction("bootstrap-admin", { email, password })` | **ACTION** | supabase mode first-admin |
| `Auth.tsx` :84 | `supabase.auth.signInWithPassword` | **ACTION** | supabase mode |
| `Auth.tsx` :71–75 | `rtbAuth.login` + `refreshRoles` | already migrated | rtb |
| `AuthContext.tsx` :37 | `supabase.from("user_roles").select("role")` | **VIEW** | supabase provider only |
| `AuthContext.tsx` :42–50 | `onAuthStateChange` / `getSession` | session | supabase provider |
| `AuthContext.tsx` :68 | `supabase.auth.signOut` | **ACTION** | supabase provider |
| `AuthContext.tsx` Rtb path | `rtbAuth.me` / `logout` | already migrated | no PostgREST |

**Deno list for this batch:** `admin-users`, `bootstrap-admin` (supabase Auth page only). No other edge functions from Profile/Users.

---

## 3. Reuse existing `backend_py` — only add what's missing

### Already present (reuse; do not fork)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/auth/me` | Profile account fields (`id`, `email`, `roles`, `must_change_password`) |
| POST | `/api/v1/auth/change-password` | Current + new password; clears `must_change_password`; rotates sessions |
| POST | `/api/v1/auth/logout` | Sign out (Profile button) |
| GET | `/api/v1/users` | Admin list (`require_admin`) |
| POST | `/api/v1/users` | Admin create (`temporary_password`, `role`) |
| PATCH | `/api/v1/users/{id}` | Admin patch email / role / `is_active` / `temporary_password` |
| DELETE | `/api/v1/users/{id}` | Admin delete |

Response shape today (`UserResponse`): `id`, `email`, `roles`, `is_active`, `must_change_password` — **no** `password_hash`, session tokens, `failed_attempts`, `locked_until`.

### Gaps to add (implementation batch only)

| Gap | Why |
|---|---|
| FE `api/auth.ts` lacks `changePassword()` | Profile must call POST `/api/v1/auth/change-password` in rtb (needs `current_password` — UI today only asks for new/confirm; add current-password field for parity with API) |
| FE `api/users.ts` missing | Thin wrappers over `/api/v1/users` CRUD |
| **Self-protection** | Backend today blocks **last** admin demote/deactivate/delete only. Requirement: admin **cannot disable or demote themselves** even if another admin exists — add actor `user_id` checks on PATCH/DELETE |
| Users UI field `last_sign_in_at` | Not in `UserResponse`; either omit in rtb UI or add optional safe field (e.g. max `sessions.created_at`) — **no** raw session tokens |
| Non-admin UI | Today `ProtectedRoute adminOnly` redirects to `/`. Requirement: show a **"No access"** page (API still 403) |
| `must_change_password` UX | API gate exists; Profile/change-password flow should surface banner + force change when flag set (reuse existing tests) |

**Out of scope:** implementing `bootstrap-admin` as an HTTP API (local uses `python -m rtb_backend create-admin` / `recreate_local_admin.py`).

---

## 4. Authorisation & field rules

### Users — admin-only

- API: all `/api/v1/users*` already use `require_admin` → non-admin **403** `{error: admin_required}` (or `password_change_required` first).
- UI (rtb): non-admin hitting `/admin/users` → **"No access"** page (not silent redirect to Dashboard).
- Nav: keep `adminOnly: true` on Users item.

### Never return to clients (esp. non-admins)

| Forbidden | Notes |
|---|---|
| `password_hash` | Never in JSON |
| Session cookie / raw session token | HttpOnly cookie only; not in body |
| Lockout internals | `failed_attempts`, `locked_until` not in `UserResponse` / `/me` |

`/me` stays minimal. Admin list may show `must_change_password` + `is_active` (operational, not lockout counters).

### Self-protection + last admin

| Rule | Today | Plan |
|---|---|---|
| Last active admin cannot be demoted / deactivated / deleted | **Yes** (`service_users.py`) | Keep |
| Admin cannot demote or disable **themselves** | **Missing** | Add: PATCH/DELETE where `target_id == actor_id` and role↓ or `is_active=false` → 403 |
| Create user → `must_change_password=true` | **Yes** | Keep |
| Reset password via PATCH `temporary_password` | **Yes** | Map FE “reset password” to PATCH |

---

## 5. FE impact (after approval)

- Mark `/profile` and `/admin/users` migrated in `rtbMigration.ts`; `isRtbMigratedPath` for those paths.
- `Profile.tsx`: `isRtbAuth()` → `changePassword` API; account from `useAuth` / `/me`; theme stays local; no supabase.
- `AdminUsers.tsx`: rtb → `/api/v1/users` helpers; map create/set-role/reset/delete to POST/PATCH/DELETE; disable or hide self demote/deactivate in UI; drop unused supabase import.
- `ProtectedRoute` or Users route wrapper: non-admin → **No access** component.
- Confirm **0** `*.supabase.co` on `/profile` and `/admin/users` in rtb.

---

## 6. Tests (local `rtb_test` on `:55432` only)

Existing coverage to keep green:

- `test_users_admin.py` — authz matrix (401 / user 403 / admin 200), last-admin demote/delete 403, create + deactivate.
- `test_auth_change_password.py` — `must_change_password` gate + successful change.

**Add in implementation batch:**

| Case | Assert |
|---|---|
| Authorisation matrix (extend) | Unauth 401; user 403 on GET/POST/PATCH/DELETE users; admin 200; CSRF on mutating |
| Self-protection | Admin A cannot PATCH self to `role=user` or `is_active=false`; cannot DELETE self |
| Last admin | Still 403 when only one admin (existing) |
| must_change_password | Create → flag true; blocked routes 403 `password_change_required`; change-password clears flag (existing + Profile FE path) |
| No-secret fields | List/`me` JSON has no `password_hash` / token / `failed_attempts` / `locked_until` |
| FE | rtbMigration marks; optional “No access” render test |

Regression: full `backend_py` pytest + vitest vs known failure list.

---

## 7. Seed / demo (local only)

- Use existing demo admin (e.g. `vaishnavi.local@test.local` via `recreate_local_admin.py`).
- Optional: one non-admin user for 403 / No access demo (`POST /api/v1/users`).
- Never seed real secrets into API-visible columns.

---

## 8. Approval gate

Reply approving this **Profile + Users** plan to implement.  
ACTION/VIEW both in scope for these two screens (password change + admin CRUD are the product). Settings, credential profiles, and supabase `bootstrap-admin` HTTP remain out of this batch.

---

## 9. Implementation status (local `:55432` only — STOP)

Done: 10 approved rules; `test_profile_users.py`; FE Profile/Users/Auth bootstrap gate; NoAccess; audit log; delete preview + `409 in_use`.  
Suites at STOP: pytest **83 passed**; vitest **20 failed / 153 passed** (same known 20; +3 profile/users wiring tests). No commit.
