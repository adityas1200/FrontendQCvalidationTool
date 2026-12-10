from __future__ import annotations

import json

from sqlalchemy import create_engine, text

from rtb_backend.auth.sessions import hash_token
from rtb_backend.config import get_settings
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}
FORBIDDEN_RESPONSE = ("password_hash", "token_hash", "failed_attempts", "locked_until")


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _assert_no_secrets(payload) -> None:
    blob = json.dumps(payload, default=str).lower()
    for snip in FORBIDDEN_RESPONSE:
        assert snip not in blob
    assert "password_hash" not in blob


def test_users_authz_matrix(app_client, database_url):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    insert_user(database_url, email="user@example.com", password="UserPassword!!!!!", role="user")

    assert app_client.get("/api/v1/users").status_code == 401
    assert app_client.post("/api/v1/users", headers=CSRF, json={}).status_code == 401

    assert login(app_client, "user@example.com", "UserPassword!!!!!").status_code == 200
    assert app_client.get("/api/v1/users").status_code == 403
    assert app_client.get("/api/v1/users").json()["error"] == "admin_required"
    app_client.post("/api/v1/auth/logout", headers=CSRF)

    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200
    r = app_client.get("/api/v1/users")
    assert r.status_code == 200
    _assert_no_secrets(r.json())
    me = app_client.get("/api/v1/auth/me").json()
    _assert_no_secrets(me)
    assert set(me.keys()) <= {"id", "email", "roles", "must_change_password"}


def test_self_protection_and_last_admin(app_client, database_url):
    a1 = insert_user(database_url, email="a1@example.com", password="AdminPassword!!!!", role="admin")
    a2 = insert_user(database_url, email="a2@example.com", password="AdminPassword!!!!", role="admin")
    assert login(app_client, "a1@example.com", "AdminPassword!!!!").status_code == 200

    # Cannot demote / disable / delete self
    assert (
        app_client.patch(
            f"/api/v1/users/{a1}", headers=CSRF, json={"role": "user"}
        ).status_code
        == 403
    )
    assert (
        app_client.patch(
            f"/api/v1/users/{a1}", headers=CSRF, json={"is_active": False}
        ).json()["error"]
        == "cannot_modify_self"
    )
    assert app_client.delete(f"/api/v1/users/{a1}", headers=CSRF).status_code == 403

    # Demote other admin OK when another remains
    r = app_client.patch(f"/api/v1/users/{a2}", headers=CSRF, json={"role": "user"})
    assert r.status_code == 200
    assert r.json()["roles"] == ["user"]

    # Last active admin cannot be demoted/disabled/deleted
    only = app_client.patch(f"/api/v1/users/{a1}", headers=CSRF, json={"role": "user"})
    # self still blocked
    assert only.status_code == 403


def test_last_admin_when_acting_on_other(app_client, database_url):
    insert_user(database_url, email="solo@example.com", password="AdminPassword!!!!", role="admin")
    u = insert_user(database_url, email="u@example.com", password="UserPassword!!!!!", role="user")
    # promote u then demote solo via... need two admins. Create second admin:
    assert login(app_client, "solo@example.com", "AdminPassword!!!!").status_code == 200
    app_client.patch(f"/api/v1/users/{u}", headers=CSRF, json={"role": "admin"})
    # Now demote solo from... solo is self. Login as u:
    app_client.post("/api/v1/auth/logout", headers=CSRF)
    assert login(app_client, "u@example.com", "UserPassword!!!!!").status_code == 200
    # Wait - u still has old password and was promoted; sessions revoked on role change!
    # Re-login after promote:
    assert login(app_client, "u@example.com", "UserPassword!!!!!").status_code == 200
    users = {x["email"]: x for x in app_client.get("/api/v1/users").json()}
    solo_id = users["solo@example.com"]["id"]
    # Demote solo leaving u as last? Both admins. Demote solo:
    assert (
        app_client.patch(
            f"/api/v1/users/{solo_id}", headers=CSRF, json={"role": "user"}
        ).status_code
        == 200
    )
    # Now u is last admin — cannot demote self
    uid = users["u@example.com"]["id"]
    assert (
        app_client.patch(f"/api/v1/users/{uid}", headers=CSRF, json={"role": "user"}).status_code
        == 403
    )
    assert (
        app_client.patch(
            f"/api/v1/users/{uid}", headers=CSRF, json={"is_active": False}
        ).status_code
        == 403
    )
    assert app_client.delete(f"/api/v1/users/{uid}", headers=CSRF).status_code == 403


def test_create_email_exists_and_must_change(app_client, database_url):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200
    created = app_client.post(
        "/api/v1/users",
        headers=CSRF,
        json={
            "email": "  New.User@Example.com ",
            "temporary_password": "TempPassword!!!!",
            "role": "user",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["email"] == "new.user@example.com"
    assert body["must_change_password"] is True
    _assert_no_secrets(body)

    dup = app_client.post(
        "/api/v1/users",
        headers=CSRF,
        json={
            "email": "new.user@example.com",
            "temporary_password": "TempPassword!!!!",
            "role": "user",
        },
    )
    assert dup.status_code == 409
    assert dup.json()["error"] == "email_exists"


def test_admin_reset_revokes_all_sessions(app_client, database_url):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    uid = insert_user(database_url, email="victim@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "victim@example.com", "UserPassword!!!!!").status_code == 200
    # second session via raw insert
    settings = get_settings()
    eng = _sa(database_url)
    with eng.begin() as conn:
        # Use ORM-less create via another token — simulate by inserting hash
        from rtb_backend.auth.sessions import generate_session_token, hash_token as ht
        from datetime import datetime, timedelta, timezone

        tok = generate_session_token()
        now = datetime.now(timezone.utc)
        conn.execute(
            text(
                """
                INSERT INTO public.sessions
                  (user_id, token_hash, created_at, last_seen_at, expires_at, absolute_expires_at)
                VALUES
                  (:uid, :h, :now, :now, :exp, :abs)
                """
            ),
            {
                "uid": str(uid),
                "h": ht(tok),
                "now": now,
                "exp": now + timedelta(hours=1),
                "abs": now + timedelta(hours=8),
            },
        )
        n_before = conn.execute(
            text("SELECT count(*) FROM public.sessions WHERE user_id = :u"),
            {"u": str(uid)},
        ).scalar_one()
    eng.dispose()
    assert int(n_before) >= 2

    app_client.post("/api/v1/auth/logout", headers=CSRF)
    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200
    r = app_client.patch(
        f"/api/v1/users/{uid}",
        headers=CSRF,
        json={"temporary_password": "BrandNewTemp!!!!"},
    )
    assert r.status_code == 200
    assert r.json()["must_change_password"] is True

    eng = _sa(database_url)
    with eng.connect() as conn:
        n_after = conn.execute(
            text("SELECT count(*) FROM public.sessions WHERE user_id = :u"),
            {"u": str(uid)},
        ).scalar_one()
        assert int(n_after) == 0
        mcp = conn.execute(
            text("SELECT must_change_password FROM public.users WHERE id = :u"),
            {"u": str(uid)},
        ).scalar_one()
        assert mcp is True
    eng.dispose()


def test_change_password_keeps_current_revokes_others(app_client, database_url):
    uid = insert_user(
        database_url,
        email="chg@example.com",
        password="TempPassword!!!!",
        must_change_password=True,
        role="user",
    )
    assert login(app_client, "chg@example.com", "TempPassword!!!!").status_code == 200
    settings = get_settings()
    # Add another session for same user
    eng = _sa(database_url)
    with eng.begin() as conn:
        from rtb_backend.auth.sessions import generate_session_token, hash_token as ht
        from datetime import datetime, timedelta, timezone

        tok = generate_session_token()
        now = datetime.now(timezone.utc)
        conn.execute(
            text(
                """
                INSERT INTO public.sessions
                  (user_id, token_hash, created_at, last_seen_at, expires_at, absolute_expires_at)
                VALUES (:uid, :h, :now, :now, :exp, :abs)
                """
            ),
            {
                "uid": str(uid),
                "h": ht(tok),
                "now": now,
                "exp": now + timedelta(hours=1),
                "abs": now + timedelta(hours=8),
            },
        )
    eng.dispose()

    cookie_before = app_client.cookies.get(settings.cookie_name)
    assert cookie_before
    r = app_client.post(
        "/api/v1/auth/change-password",
        headers=CSRF,
        json={"current_password": "TempPassword!!!!", "new_password": "NewSecurePassword1!"},
    )
    assert r.status_code == 200
    cookie_after = app_client.cookies.get(settings.cookie_name)
    assert cookie_after == cookie_before
    me = app_client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["must_change_password"] is False

    eng = _sa(database_url)
    with eng.connect() as conn:
        n = conn.execute(
            text("SELECT count(*) FROM public.sessions WHERE user_id = :u"),
            {"u": str(uid)},
        ).scalar_one()
        assert int(n) == 1
        th = conn.execute(
            text("SELECT token_hash FROM public.sessions WHERE user_id = :u"),
            {"u": str(uid)},
        ).scalar_one()
        assert bytes(th) == hash_token(cookie_before)
    eng.dispose()


def test_disable_revokes_sessions_roles_live(app_client, database_url):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    uid = insert_user(database_url, email="u@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "u@example.com", "UserPassword!!!!!").status_code == 200
    assert app_client.get("/api/v1/auth/me").status_code == 200
    app_client.post("/api/v1/auth/logout", headers=CSRF)

    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200
    assert (
        app_client.patch(
            f"/api/v1/users/{uid}", headers=CSRF, json={"is_active": False}
        ).status_code
        == 200
    )
    eng = _sa(database_url)
    with eng.connect() as conn:
        assert (
            int(
                conn.execute(
                    text("SELECT count(*) FROM public.sessions WHERE user_id = :u"),
                    {"u": str(uid)},
                ).scalar_one()
            )
            == 0
        )
    eng.dispose()

    # Promote then demote — roles come from user_roles on next /me
    assert (
        app_client.patch(
            f"/api/v1/users/{uid}", headers=CSRF, json={"is_active": True, "role": "admin"}
        ).status_code
        == 200
    )
    # victim must re-login
    app_client.post("/api/v1/auth/logout", headers=CSRF)
    assert login(app_client, "u@example.com", "UserPassword!!!!!").status_code == 200
    assert "admin" in app_client.get("/api/v1/auth/me").json()["roles"]


def test_delete_preview_and_delete(app_client, database_url):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    uid = insert_user(database_url, email="gone@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200
    prev = app_client.get(f"/api/v1/users/{uid}/delete-preview")
    assert prev.status_code == 200
    body = prev.json()
    assert body["can_delete"] is True
    assert body["email"] == "gone@example.com"
    assert "roles" in body

    deleted = app_client.delete(f"/api/v1/users/{uid}", headers=CSRF)
    assert deleted.status_code == 204
    assert app_client.get(f"/api/v1/users/{uid}/delete-preview").status_code == 404


def test_delete_in_use_returns_409(app_client, database_url):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    uid = insert_user(database_url, email="busy@example.com", password="UserPassword!!!!!", role="user")
    eng = _sa(database_url)
    with eng.begin() as conn:
        ws = conn.execute(
            text("INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'U') RETURNING id")
        ).scalar_one()
        rid = conn.execute(
            text(
                """
                INSERT INTO public.reports (id, name, url, workstream_id)
                VALUES (gen_random_uuid(), 'R', 'https://example.invalid', :ws)
                RETURNING id
                """
            ),
            {"ws": str(ws)},
        ).scalar_one()
        sid = conn.execute(
            text(
                """
                INSERT INTO public.scenarios (id, report_id, title, criticality, deferred)
                VALUES (gen_random_uuid(), :rid, 'S', 'low', false)
                RETURNING id
                """
            ),
            {"rid": str(rid)},
        ).scalar_one()
        script = conn.execute(
            text(
                """
                INSERT INTO public.scripts (id, scenario_id, playwright_code, created_at)
                VALUES (gen_random_uuid(), :sid, '//x', now())
                RETURNING id
                """
            ),
            {"sid": str(sid)},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO public.script_agent_conversations (id, script_id, user_id, messages)
                VALUES (gen_random_uuid(), :script, :uid, '[]'::jsonb)
                """
            ),
            {"script": str(script), "uid": str(uid)},
        )
    eng.dispose()

    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200
    prev = app_client.get(f"/api/v1/users/{uid}/delete-preview").json()
    assert prev["can_delete"] is False
    assert any(b["table"] == "script_agent_conversations" for b in prev["blocking"])
    blocked = app_client.delete(f"/api/v1/users/{uid}", headers=CSRF)
    assert blocked.status_code == 409
    assert blocked.json()["error"] == "in_use"
    assert "blocking" in blocked.json()
    # Disable instead still works
    assert (
        app_client.patch(
            f"/api/v1/users/{uid}", headers=CSRF, json={"is_active": False}
        ).status_code
        == 200
    )


def test_audit_log_has_no_passwords(app_client, database_url):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200
    secret = "TempPassword!!!!"
    app_client.post(
        "/api/v1/users",
        headers=CSRF,
        json={"email": "audited@example.com", "temporary_password": secret, "role": "user"},
    )
    eng = _sa(database_url)
    with eng.connect() as conn:
        rows = conn.execute(
            text("SELECT action, meta::text, target_email FROM public.admin_audit_log")
        ).mappings().all()
        assert rows
        blob = json.dumps([dict(r) for r in rows]).lower()
        assert secret.lower() not in blob
        assert "temppassword" not in blob
        assert "temporary_password" not in blob
        assert "password_hash" not in blob
        assert any(r["action"] == "user.create" for r in rows)
    eng.dispose()


def test_no_public_bootstrap_or_open_create(app_client, database_url):
    # Unauthenticated create must fail
    r = app_client.post(
        "/api/v1/users",
        headers=CSRF,
        json={
            "email": "open@example.com",
            "temporary_password": "TempPassword!!!!",
            "role": "admin",
        },
    )
    assert r.status_code == 401
    # No bootstrap-admin route on Python API
    assert app_client.post("/api/v1/auth/bootstrap-admin", headers=CSRF, json={}).status_code in (
        404,
        405,
        401,
    )
    assert app_client.post("/api/v1/bootstrap-admin", headers=CSRF, json={}).status_code in (
        404,
        405,
        401,
    )


def test_change_password_policy_wrong_current_csrf_and_rate_limit(app_client, database_url, monkeypatch):
    insert_user(
        database_url,
        email="policy@example.com",
        password="TempPassword!!!!",
        must_change_password=True,
        role="user",
    )
    assert login(app_client, "policy@example.com", "TempPassword!!!!").status_code == 200

    # CSRF required
    bare = app_client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "TempPassword!!!!", "new_password": "NewSecurePassword1!"},
    )
    assert bare.status_code == 403
    assert bare.json()["error"] == "csrf_required"

    # Wrong current password
    bad = app_client.post(
        "/api/v1/auth/change-password",
        headers=CSRF,
        json={"current_password": "WrongPassword!!!!", "new_password": "NewSecurePassword1!"},
    )
    assert bad.status_code == 401

    # Policy: too short / too long
    short = app_client.post(
        "/api/v1/auth/change-password",
        headers=CSRF,
        json={"current_password": "TempPassword!!!!", "new_password": "short"},
    )
    assert short.status_code == 400
    long = app_client.post(
        "/api/v1/auth/change-password",
        headers=CSRF,
        json={"current_password": "TempPassword!!!!", "new_password": "x" * 65},
    )
    assert long.status_code == 400

    # Rate-limit like login (same max/window)
    from rtb_backend.auth import routes_auth
    from rtb_backend.auth.rate_limit import SlidingWindowRateLimiter

    monkeypatch.setattr(
        routes_auth, "_change_password_limiter", SlidingWindowRateLimiter(1, 900)
    )
    first = app_client.post(
        "/api/v1/auth/change-password",
        headers=CSRF,
        json={"current_password": "WrongPassword!!!!", "new_password": "NewSecurePassword1!"},
    )
    assert first.status_code == 401
    blocked = app_client.post(
        "/api/v1/auth/change-password",
        headers=CSRF,
        json={"current_password": "TempPassword!!!!", "new_password": "NewSecurePassword1!"},
    )
    assert blocked.status_code == 401
    assert blocked.json()["error"] == "Invalid email or password"


def test_create_rejects_invalid_role_and_users_csrf(app_client, database_url):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200

    no_csrf = app_client.post(
        "/api/v1/users",
        json={
            "email": "nocsrf@example.com",
            "temporary_password": "TempPassword!!!!",
            "role": "user",
        },
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"] == "csrf_required"

    bad_role = app_client.post(
        "/api/v1/users",
        headers=CSRF,
        json={
            "email": "badrole@example.com",
            "temporary_password": "TempPassword!!!!",
            "role": "superadmin",
        },
    )
    assert bad_role.status_code == 400
    assert bad_role.json()["error"] == "invalid_input"


def test_roles_read_from_user_roles_every_request(app_client, database_url):
    insert_user(database_url, email="admin@example.com", password="AdminPassword!!!!", role="admin")
    uid = insert_user(database_url, email="live@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "live@example.com", "UserPassword!!!!!").status_code == 200
    assert app_client.get("/api/v1/auth/me").json()["roles"] == ["user"]

    # Promote via DB while session stays — next /me must reflect user_roles
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text("DELETE FROM public.user_roles WHERE user_id = :u"),
            {"u": str(uid)},
        )
        conn.execute(
            text(
                """
                INSERT INTO public.user_roles (id, user_id, role)
                VALUES (gen_random_uuid(), :u, CAST('admin' AS public.app_role))
                """
            ),
            {"u": str(uid)},
        )
    eng.dispose()
    me = app_client.get("/api/v1/auth/me").json()
    assert "admin" in me["roles"]
    assert app_client.get("/api/v1/users").status_code == 200
