from __future__ import annotations

from tests.helpers import insert_user, login


def test_logout(app_client, database_url):
    insert_user(database_url, email="out@example.com", password="CorrectHorseBattery!")
    assert login(app_client, "out@example.com", "CorrectHorseBattery!").status_code == 200
    assert app_client.get("/api/v1/auth/me").status_code == 200
    r = app_client.post("/api/v1/auth/logout", headers={"X-RTB-Request": "1"})
    assert r.status_code == 200
    assert app_client.get("/api/v1/auth/me").status_code == 401
