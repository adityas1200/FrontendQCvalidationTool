from __future__ import annotations

from sqlalchemy import create_engine, text

from tests.helpers import insert_user, login


def test_lockout_after_five_failures(app_client, database_url):
    insert_user(database_url, email="lock@example.com", password="CorrectHorseBattery!")
    for _ in range(5):
        r = login(app_client, "lock@example.com", "bad-password-xxx")
        assert r.status_code == 401
    # 6th even with correct password while locked
    r = login(app_client, "lock@example.com", "CorrectHorseBattery!")
    assert r.status_code == 401
    sa = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    eng = create_engine(sa)
    with eng.connect() as conn:
        row = conn.execute(
            text("SELECT failed_attempts, locked_until FROM public.users WHERE email='lock@example.com'")
        ).one()
        assert row[0] >= 5
        assert row[1] is not None
    eng.dispose()
