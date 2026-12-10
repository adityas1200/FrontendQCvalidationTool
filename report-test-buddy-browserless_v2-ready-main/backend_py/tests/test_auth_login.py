from __future__ import annotations

from tests.helpers import insert_user, login


def test_login_ok(app_client, database_url):
    insert_user(database_url, email="ok@example.com", password="CorrectHorseBattery!", role="user")
    r = login(app_client, "OK@example.com", "CorrectHorseBattery!")
    assert r.status_code == 200
    assert "rtb_session" in r.cookies
    me = app_client.get("/api/v1/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["email"] == "ok@example.com"
    assert "user" in body["roles"]


def test_login_fail_generic(app_client, database_url):
    insert_user(database_url, email="x@example.com", password="CorrectHorseBattery!")
    r = login(app_client, "x@example.com", "wrong-password-xx")
    assert r.status_code == 401
    assert r.json()["error"] == "Invalid email or password"
    r2 = login(app_client, "nosuch@example.com", "CorrectHorseBattery!")
    assert r2.status_code == 401
    assert r2.json()["error"] == "Invalid email or password"
