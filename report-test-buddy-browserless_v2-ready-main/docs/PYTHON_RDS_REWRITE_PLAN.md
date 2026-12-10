# Python + RDS rewrite plan (auth first)

**Status:** auth design **approved** (2026-12-09); `backend_py/` implementation in progress.  
**Do not apply migration SQL to AWS until explicitly requested.**  
**Do not touch** the existing Deno backend (`backend/`, `supabase/functions/`) or frontend (`src/`) in this module.  
**Date:** 2026-12-09  
**Related:** [`RDS_CUTOVER_PLAN.md`](./RDS_CUTOVER_PLAN.md), [`RDS_DATABASE.md`](./RDS_DATABASE.md)

### Approved deltas (vs initial draft)

- Unique index `users_email_lower_key` on `lower(email)`; app stores lowercase.
- `users.is_active` (default true); inactive → generic 401 + revoke sessions; prefer deactivate over delete.
- `must_change_password` gate: only `/auth/me`, `/auth/change-password`, `/auth/logout` allowed → else 403 `password_change_required`.
- Dummy bcrypt verify for unknown/inactive emails (constant-time-ish).
- Password max 64 chars; reject if UTF-8 byte length > 72.
- `TRUSTED_PROXY_COUNT` (default 1) for client IP.
- Atomic `failed_attempts` / `locked_until` UPDATE … RETURNING.
- Session cleanup on startup + every 30 minutes.
- Alembic `0000_baseline` then `0001_auth_sessions` (.py reads .sql); downgrade SQL included.
- Tests only against local Postgres 18 (not port 5433).

---

## 1. Decisions (locked)

| Topic | Decision |
|---|---|
| Login | **Own email + password** — no Supabase Auth, **no Entra/SSO for now** |
| Backend | **Python (FastAPI)** talking to **AWS RDS** |
| First module | **Auth + admin users + sessions** under new folder `backend_py/` |
| Future SSO | `AuthProvider` interface so Entra can replace password auth later without rewriting routes |
| Deno / FE | Untouched until a later phase wires the SPA to this API |

---

## 2. Auth design

### 2.1 Password policy

- Store **bcrypt** hashes only (`password_hash` on `public.users`), **cost factor 12**.
- Minimum length **12**; reject a built-in **common-password** list (and optionally a short blocklist file).
- Passwords **never** logged, never returned in JSON, never placed in audit detail beyond “changed/reset”.
- Temporary passwords (admin create/reset) set `must_change_password = true`.

### 2.2 Identity & roles

- Canonical user row: `public.users` (existing) + new lockout / must-change columns (migration below).
- Roles: existing `public.user_roles` + `public.app_role` (`admin` | `user`).
- Default role on admin-create: **`user`** (replaces old `handle_new_user` behaviour).
- Dependencies: `require_user` (valid session), `require_admin` (session + `admin` role).

### 2.3 Login

- `POST /api/v1/auth/login` body: `{ "email", "password" }`.
- Normalise email: **trim + lowercase** before lookup.
- On **any** failure (unknown email, bad password, locked): same body  
  `{ "detail": "Invalid email or password" }` and HTTP **401** (except lockout may still use 401 with the **same** message to avoid account enumeration; optional `Retry-After` only if it does not leak — prefer identical 401).
- **Lockout:** after **5** consecutive failures → set `locked_until = now() + 15 minutes`; reset `failed_attempts` on success.
- **Per-IP rate limit:** e.g. 20 login attempts / 15 min / IP (in-process for single-task lower; document multi-task need for shared limiter later).
- Audit: success / failure / lockout lines with **email, time, IP** — no password/hash/token.

### 2.4 Sessions (server-side)

- Table `public.sessions` (see SQL).
- Issue **256-bit** random token → set cookie; store **only SHA-256(token)** in DB.
- Cookie: name `rtb_session`; **HttpOnly**; **Secure**; **SameSite=Lax**; **Path=/**.
- Expiry: **idle 8h** (`last_seen_at`); **absolute 12h** (`created_at`). Sliding idle update on authenticated requests.
- `POST /api/v1/auth/logout` — delete session row + clear cookie.
- `GET /api/v1/auth/me` — `{ id, email, roles: ["admin"|"user", ...] }` (no password fields).

### 2.5 CSRF

- Cookie is SameSite=Lax (mitigates many CSRF cases).
- Additionally, **mutating** methods (`POST`/`PATCH`/`PUT`/`DELETE`) require header  
  **`X-RTB-Request: 1`**. Missing/wrong → **403**.
- Safe methods (`GET`/`HEAD`/`OPTIONS`) do not require the header.

### 2.6 Password change

- `POST /api/v1/auth/change-password` `{ "current_password", "new_password" }` (authenticated).
- Verify current; apply password policy to new; update hash; set `must_change_password = false`.
- **Revoke all other sessions** for that user (keep current session or rotate — prefer **rotate**: delete all including current, issue new session cookie).

### 2.7 Admin users API (admin only)

| Method | Path | Behaviour |
|---|---|---|
| GET | `/api/v1/users` | List users + roles (no hashes) |
| POST | `/api/v1/users` | Create user: email + temporary password; `must_change_password=true`; insert `user_roles` default **`user`** (optional role override only if explicitly allowed — default stays `user`) |
| PATCH | `/api/v1/users/{id}` | Update email/role/active flags as designed; **admin reset password** path: new temporary password + `must_change_password=true` + **revoke all sessions** |
| DELETE | `/api/v1/users/{id}` | Delete user (+ cascade roles/sessions) |

**Last-admin protection:** cannot **delete** or **demote** the last remaining `admin` (403 with clear message).

### 2.8 Bootstrap (CLI only)

- `python -m rtb_backend.cli create-admin`
- Reads email/password from env (`RTB_BOOTSTRAP_ADMIN_EMAIL`, `RTB_BOOTSTRAP_ADMIN_PASSWORD`) **or** AWS Secrets Manager secret (name from env).
- **Refuses** if any `user_roles.role = 'admin'` already exists.
- **No HTTP** bootstrap endpoint.

### 2.9 AuthProvider (SSO later)

```text
AuthProvider
  authenticate_password(email, password) -> User | None   # current
  validate_session(token_hash) -> User | None             # cookie sessions
  # future Entra:
  # exchange_oidc_code(...) / validate_bearer_jwt(...)
```

Routes depend on the interface; password implementation is the first concrete provider.

### 2.10 Database access

- `DATABASE_URL` from env / Secrets Manager.
- TLS: load AWS RDS CA bundle (`RDS_CA_BUNDLE` or baked path); **full verify** normally; for **localhost / 127.0.0.1** (SSM tunnel) verify CA but **skip hostname check**; never `sslmode=disable` / reject-unauthorized false.
- Small pool (e.g. SQLAlchemy `pool_size=3`, `max_overflow=2`) — fit `db.t4g.micro` limits.

### 2.11 Audit log format (stdout / structured logger)

Examples (no secrets):

```text
event=auth.login.success email=user@example.com ip=10.0.0.1 ts=...
event=auth.login.failure email=user@example.com ip=10.0.0.1 ts=...
event=auth.login.lockout email=user@example.com ip=10.0.0.1 ts=...
```

---

## 3. Proposed first Alembic migration SQL

**Baseline:** current RDS schema (`public.users`, `public.user_roles`, `app_role`, …).  
**Revision id (proposed):** `0001_auth_sessions`  
**Not applied** until you approve and explicitly ask to run it.

Final SQL lives in `backend_py/alembic/versions/0001_auth_sessions.sql` (upgrade) and
`0001_auth_sessions_downgrade.sql` (downgrade). See that file for the applied-in-repo source of truth
(**not** applied to AWS RDS yet).

Notes:

- `expires_at` = idle deadline (updated on activity); `absolute_expires_at` = created_at + 12h (immutable).
- Session valid only if `now() < expires_at AND now() < absolute_expires_at` and user not locked.
- No RLS on these tables (API is sole client; role `rtb_app`).

---

## 4. File list to create (first module) — **awaiting approval**

Nothing below will be created until you approve this list.

```text
docs/PYTHON_RDS_REWRITE_PLAN.md          # this file (created)

backend_py/
  README.md
  pyproject.toml                         # FastAPI, uvicorn, SQLAlchemy/asyncpg or psycopg, bcrypt, alembic, httpx, pytest, …
  .env.example                           # DATABASE_URL, RDS_CA_BUNDLE, cookie flags, bootstrap env names (empty)
  alembic.ini
  alembic/env.py
  alembic/versions/0001_auth_sessions.py # embeds / loads SQL from §3
  alembic/versions/0001_auth_sessions.sql

  src/rtb_backend/
    __init__.py
    __main__.py                          # python -m rtb_backend
    main.py                              # FastAPI app factory
    config.py                            # settings from env
    db.py                                # engine, pool, TLS (CA / localhost skip-hostname)
    logging_audit.py                     # audit helpers (no secrets)

    auth/
      __init__.py
      provider.py                        # AuthProvider Protocol + PasswordAuthProvider
      passwords.py                       # bcrypt-12, policy, common-password reject
      sessions.py                        # create/validate/revoke; token hash
      csrf.py                            # X-RTB-Request middleware/dependency
      deps.py                            # require_user, require_admin
      rate_limit.py                      # per-IP login limiter
      schemas.py                         # Pydantic request/response (no password out)
      routes_auth.py                     # /api/v1/auth/*
      routes_users.py                    # /api/v1/users (admin)
      service_users.py                   # create/reset/delete + last-admin guards

    cli/
      __init__.py
      create_admin.py                    # create-admin command

  tests/
    conftest.py                          # test DB or transactional fixtures
    test_auth_login.py
    test_auth_lockout.py
    test_auth_session_expiry.py
    test_auth_logout.py
    test_auth_csrf.py
    test_auth_change_password.py
    test_users_admin.py                  # 401 / 403 / 200 + last-admin
```

**Explicitly out of this module:** Deno files, `src/` React, ECS task def changes, applying migration to RDS, Entra implementation.

---

## 5. HTTP surface (this module)

| Method | Path | Auth | CSRF header |
|---|---|---|---|
| POST | `/api/v1/auth/login` | public | required |
| POST | `/api/v1/auth/logout` | session | required |
| GET | `/api/v1/auth/me` | session | no |
| POST | `/api/v1/auth/change-password` | session | required |
| GET/POST | `/api/v1/users` | admin | POST yes |
| PATCH/DELETE | `/api/v1/users/{id}` | admin | yes |

Health (minimal): `GET /healthz` → `{ "ok": true }` (no auth).

---

## 6. Test checklist (automated)

| Case | Expect |
|---|---|
| Login ok | 200/204 + Set-Cookie; `/me` returns user |
| Login fail (bad password / unknown email) | 401 same message; no cookie |
| Lockout after 5 failures | further logins fail until 15m; audit lockout |
| Idle / absolute expiry | `/me` 401 after expiry |
| Logout | cookie cleared; session row gone; `/me` 401 |
| CSRF missing on POST | 403 |
| Change password | hash updated; other sessions revoked; `must_change_password` false |
| Users API no login | 401 |
| Users API as `user` | 403 |
| Users API as `admin` | 200 |
| Delete/demote last admin | 403 |
| Bootstrap CLI | creates first admin; second run refuses |

---

## 7. Approval gate

Reply with approval of:

1. This auth design, and  
2. The **file list** in §4, and  
3. The **migration SQL** in §3 (still not applied to AWS until you separately say to apply).

Then implementation of `backend_py/` will proceed as the first Python module only.
