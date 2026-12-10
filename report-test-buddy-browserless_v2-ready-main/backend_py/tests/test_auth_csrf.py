from __future__ import annotations

from tests.helpers import insert_user, login


def test_csrf_required_on_login(app_client, database_url):
    insert_user(database_url, email="csrf@example.com", password="CorrectHorseBattery!")
    r = app_client.post(
        "/api/v1/auth/login",
        json={"email": "csrf@example.com", "password": "CorrectHorseBattery!"},
    )
    assert r.status_code == 403


def test_csrf_required_on_logout(app_client, database_url):
    insert_user(database_url, email="csrf2@example.com", password="CorrectHorseBattery!")
    assert login(app_client, "csrf2@example.com", "CorrectHorseBattery!").status_code == 200
    r = app_client.post("/api/v1/auth/logout")
    assert r.status_code == 403
