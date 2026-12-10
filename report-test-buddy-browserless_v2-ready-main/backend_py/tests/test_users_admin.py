from __future__ import annotations

from tests.helpers import insert_user, login


def test_users_authz_matrix(app_client, database_url):
    insert_user(
        database_url,
        email="admin@example.com",
        password="AdminPassword!!!!",
        role="admin",
    )
    insert_user(
        database_url,
        email="user@example.com",
        password="UserPassword!!!!!",
        role="user",
    )

    # no login
    assert app_client.get("/api/v1/users").status_code == 401

    # user 403
    assert login(app_client, "user@example.com", "UserPassword!!!!!").status_code == 200
    assert app_client.get("/api/v1/users").status_code == 403
    app_client.post("/api/v1/auth/logout", headers={"X-RTB-Request": "1"})

    # admin 200
    assert login(app_client, "admin@example.com", "AdminPassword!!!!").status_code == 200
    r = app_client.get("/api/v1/users")
    assert r.status_code == 200
    assert len(r.json()) >= 2


def test_last_admin_protection(app_client, database_url):
    insert_user(
        database_url,
        email="onlyadmin@example.com",
        password="AdminPassword!!!!",
        role="admin",
    )
    assert login(app_client, "onlyadmin@example.com", "AdminPassword!!!!").status_code == 200
    users = app_client.get("/api/v1/users").json()
    admin_id = next(u["id"] for u in users if u["email"] == "onlyadmin@example.com")
    r = app_client.patch(
        f"/api/v1/users/{admin_id}",
        headers={"X-RTB-Request": "1"},
        json={"role": "user"},
    )
    assert r.status_code == 403
    r2 = app_client.delete(
        f"/api/v1/users/{admin_id}",
        headers={"X-RTB-Request": "1"},
    )
    assert r2.status_code == 403


def test_admin_create_and_deactivate(app_client, database_url):
    insert_user(
        database_url,
        email="admin2@example.com",
        password="AdminPassword!!!!",
        role="admin",
    )
    assert login(app_client, "admin2@example.com", "AdminPassword!!!!").status_code == 200
    created = app_client.post(
        "/api/v1/users",
        headers={"X-RTB-Request": "1"},
        json={
            "email": "newbie@example.com",
            "temporary_password": "TempPassword!!!!",
            "role": "user",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["must_change_password"] is True
    uid = body["id"]
    deact = app_client.patch(
        f"/api/v1/users/{uid}",
        headers={"X-RTB-Request": "1"},
        json={"is_active": False},
    )
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False
