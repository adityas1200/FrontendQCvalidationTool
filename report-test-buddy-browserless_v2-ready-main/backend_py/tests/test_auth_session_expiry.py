from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, text

from tests.helpers import insert_user, login


def test_expired_session_rejected(app_client, database_url):
    insert_user(database_url, email="exp@example.com", password="CorrectHorseBattery!")
    r = login(app_client, "exp@example.com", "CorrectHorseBattery!")
    assert r.status_code == 200
    sa = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    eng = create_engine(sa)
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE public.sessions
                SET expires_at = :p, absolute_expires_at = :p
                """
            ),
            {"p": past},
        )
    eng.dispose()
    me = app_client.get("/api/v1/auth/me")
    assert me.status_code == 401
