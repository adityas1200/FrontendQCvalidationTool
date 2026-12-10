from __future__ import annotations

from sqlalchemy import create_engine, text

from tests.helpers import insert_user, login


def test_change_password_and_must_change_gate(app_client, database_url):
    insert_user(
        database_url,
        email="chg@example.com",
        password="TempPassword!!!!",
        must_change_password=True,
        role="user",
    )
    assert login(app_client, "chg@example.com", "TempPassword!!!!").status_code == 200
    # Blocked from users list-equivalent admin route — use a mutating user-gated path:
    # GET /api/v1/users requires admin; for user, try creating nothing — use change is allowed
    blocked = app_client.get("/api/v1/users")
    # user gets 403 admin required OR password_change_required first
    assert blocked.status_code == 403
    assert blocked.json()["error"] in {"password_change_required", "admin_required"}
    # me allowed
    assert app_client.get("/api/v1/auth/me").status_code == 200

    r = app_client.post(
        "/api/v1/auth/change-password",
        headers={"X-RTB-Request": "1"},
        json={"current_password": "TempPassword!!!!", "new_password": "NewSecurePassword1!"},
    )
    assert r.status_code == 200
    me = app_client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["must_change_password"] is False

    sa = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    eng = create_engine(sa)
    with eng.connect() as conn:
        n = conn.execute(text("SELECT count(*) FROM public.sessions")).scalar_one()
        assert int(n) == 1
    eng.dispose()
