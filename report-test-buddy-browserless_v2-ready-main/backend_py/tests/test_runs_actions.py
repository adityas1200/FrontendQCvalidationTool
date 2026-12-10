from __future__ import annotations

import json
import threading

from sqlalchemy import create_engine, text

from rtb_backend.runs.actions import ANALYSIS_MAX_CHARS, CANCELABLE_STATUSES
from tests.helpers import insert_user, login

CSRF = {"X-RTB-Request": "1"}


def _sa(url: str):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def _seed(database_url: str, *, status: str = "running") -> dict[str, str]:
    eng = _sa(database_url)
    ids: dict[str, str] = {}
    with eng.begin() as conn:
        ws = conn.execute(
            text(
                "INSERT INTO public.workstreams (id, name) VALUES (gen_random_uuid(), 'WS A') RETURNING id"
            )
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
        run = conn.execute(
            text(
                """
                INSERT INTO public.runs (id, scope_type, scope_id, status, trigger_source, summary)
                VALUES (
                  gen_random_uuid(), 'report', :rid, :st, 'manual',
                  CAST(:sum AS jsonb)
                )
                RETURNING id
                """
            ),
            {
                "rid": str(rid),
                "st": status,
                "sum": json.dumps({"pass": 1, "fail": 0, "pending": 0, "total": 1}),
            },
        ).scalar_one()
        tr = conn.execute(
            text(
                """
                INSERT INTO public.test_results (id, run_id, scenario_id, status, analysis)
                VALUES (gen_random_uuid(), :run, :sid, 'fail', 'seed-analysis')
                RETURNING id
                """
            ),
            {"run": str(run), "sid": str(sid)},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO public.operator_notes (id, test_result_id, scenario_id, note_type, body)
                VALUES (gen_random_uuid(), :tr, :sid, 'rca_update', 'old')
                """
            ),
            {"tr": str(tr), "sid": str(sid)},
        )
        ids = {
            "ws": str(ws),
            "r": str(rid),
            "s": str(sid),
            "run": str(run),
            "tr": str(tr),
        }
    eng.dispose()
    return ids


def test_cancelable_statuses_are_running_only():
    assert CANCELABLE_STATUSES == ("running",)


def test_actions_authz_csrf(app_client, database_url):
    ids = _seed(database_url, status="completed")
    # CSRF is checked before auth → 403 without header; with CSRF but no cookie → 401
    assert app_client.post(f"/api/v1/runs/{ids['run']}/cancel").status_code == 403
    assert (
        app_client.post(
            f"/api/v1/runs/{ids['run']}/cancel",
            headers=CSRF,
            json={"cancelled_from": "runs_ui"},
        ).status_code
        == 401
    )
    insert_user(database_url, email="u@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "u@example.com", "UserPassword!!!!!").status_code == 200
    assert (
        app_client.post(
            f"/api/v1/runs/{ids['run']}/cancel", json={"cancelled_from": "runs_ui"}
        ).status_code
        == 403
    )
    assert app_client.delete(f"/api/v1/runs/{ids['run']}").status_code == 403


def test_cancel_running_and_summary(app_client, database_url):
    ids = _seed(database_url, status="running")
    insert_user(database_url, email="u@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "u@example.com", "UserPassword!!!!!").status_code == 200
    r = app_client.post(
        f"/api/v1/runs/{ids['run']}/cancel",
        headers=CSRF,
        json={"cancelled_from": "runs_ui"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "cancelled"
    assert body["summary"]["cancelled"] is True
    assert body["summary"]["in_progress"] is False
    assert body["summary"]["cancelled_from"] == "runs_ui"
    assert body["summary"]["pass"] == 1

    locks = app_client.get("/api/v1/execution-locks").json()
    assert all(x["id"] != ids["run"] for x in locks.get("activeRuns", []))

    again = app_client.post(
        f"/api/v1/runs/{ids['run']}/cancel",
        headers=CSRF,
        json={"cancelled_from": "runs_ui"},
    )
    assert again.status_code == 409
    assert again.json()["error"] == "not_running"


def test_cancel_vs_finish_race(app_client, database_url):
    ids = _seed(database_url, status="running")
    insert_user(database_url, email="race@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "race@example.com", "UserPassword!!!!!").status_code == 200

    results: dict[str, int] = {}

    def finish():
        eng = _sa(database_url)
        with eng.begin() as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE public.runs
                    SET status = 'completed', finished_at = now()
                    WHERE id = CAST(:id AS uuid) AND status = 'running'
                    RETURNING id
                    """
                ),
                {"id": ids["run"]},
            ).first()
            results["finish"] = 1 if row else 0
        eng.dispose()

    def cancel():
        r = app_client.post(
            f"/api/v1/runs/{ids['run']}/cancel",
            headers=CSRF,
            json={"cancelled_from": "runs_ui"},
        )
        results["cancel"] = r.status_code

    t1 = threading.Thread(target=finish)
    t2 = threading.Thread(target=cancel)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    eng = _sa(database_url)
    with eng.connect() as conn:
        st = conn.execute(
            text("SELECT status FROM public.runs WHERE id = CAST(:id AS uuid)"),
            {"id": ids["run"]},
        ).scalar_one()
    eng.dispose()
    assert st in {"cancelled", "completed"}
    # Exactly one writer wins the active→terminal transition for cancel path.
    if results.get("finish") == 1:
        assert results.get("cancel") == 409
    else:
        assert results.get("cancel") == 200


def test_delete_preview_and_orphan_free(app_client, database_url):
    ids = _seed(database_url, status="running")
    insert_user(database_url, email="u@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "u@example.com", "UserPassword!!!!!").status_code == 200

    prev_running = app_client.get(f"/api/v1/runs/{ids['run']}/delete-preview")
    assert prev_running.status_code == 200
    assert prev_running.json()["can_delete"] is False
    assert prev_running.json()["blocking_reason"] == "run_active"
    assert (
        app_client.delete(f"/api/v1/runs/{ids['run']}", headers=CSRF).status_code == 409
    )

    # Finish then delete
    eng = _sa(database_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                "UPDATE public.runs SET status = 'completed' WHERE id = CAST(:id AS uuid)"
            ),
            {"id": ids["run"]},
        )
    eng.dispose()

    prev = app_client.get(f"/api/v1/runs/{ids['run']}/delete-preview").json()
    assert prev["can_delete"] is True
    assert prev["result_counts"]["total"] == 1

    deleted = app_client.delete(f"/api/v1/runs/{ids['run']}", headers=CSRF)
    assert deleted.status_code == 200

    eng = _sa(database_url)
    with eng.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM public.runs WHERE id = CAST(:id AS uuid)"),
                {"id": ids["run"]},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM public.test_results WHERE run_id = CAST(:id AS uuid)"
                ),
                {"id": ids["run"]},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM public.operator_notes WHERE test_result_id = CAST(:tr AS uuid)"
                ),
                {"tr": ids["tr"]},
            ).scalar_one()
            == 0
        )
        # Confirm RDS-shaped FKs are CASCADE on this DB
        rules = {
            r[0]: r[1]
            for r in conn.execute(
                text(
                    """
                    SELECT constraint_name, delete_rule
                    FROM information_schema.referential_constraints
                    WHERE constraint_schema = 'public'
                      AND constraint_name IN (
                        'test_results_run_id_fkey',
                        'operator_notes_test_result_id_fkey'
                      )
                    """
                )
            ).all()
        }
        assert rules.get("test_results_run_id_fkey") == "CASCADE"
        assert rules.get("operator_notes_test_result_id_fkey") == "CASCADE"
    eng.dispose()


def test_defer_restore_duplicate_note_memory_and_analysis(app_client, database_url):
    ids = _seed(database_url, status="completed")
    insert_user(database_url, email="u@example.com", password="UserPassword!!!!!", role="user")
    assert login(app_client, "u@example.com", "UserPassword!!!!!").status_code == 200

    d1 = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/defer",
        headers=CSRF,
        json={"write_note_memory": True},
    )
    assert d1.status_code == 200
    d2 = app_client.post(
        f"/api/v1/scenarios/{ids['s']}/defer",
        headers=CSRF,
        json={"write_note_memory": True},
    )
    assert d2.status_code == 200

    eng = _sa(database_url)
    with eng.connect() as conn:
        n = conn.execute(
            text(
                "SELECT count(*) FROM public.note_memory WHERE scenario_id = CAST(:s AS uuid)"
            ),
            {"s": ids["s"]},
        ).scalar_one()
        assert int(n) == 2
    eng.dispose()

    # Run-detail style defer: no note_memory
    assert (
        app_client.post(f"/api/v1/scenarios/{ids['s']}/restore", headers=CSRF).status_code
        == 200
    )
    eng = _sa(database_url)
    with eng.connect() as conn:
        before = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM public.note_memory WHERE scenario_id = CAST(:s AS uuid)"
                ),
                {"s": ids["s"]},
            ).scalar_one()
        )
    eng.dispose()
    app_client.post(
        f"/api/v1/scenarios/{ids['s']}/defer",
        headers=CSRF,
        json={"write_note_memory": False},
    )
    eng = _sa(database_url)
    with eng.connect() as conn:
        after = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM public.note_memory WHERE scenario_id = CAST(:s AS uuid)"
                ),
                {"s": ids["s"]},
            ).scalar_one()
        )
        assert after == before  # restore keeps note_memory; false-defer adds none
        notes_before = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM public.operator_notes WHERE test_result_id = CAST(:tr AS uuid)"
                ),
                {"tr": ids["tr"]},
            ).scalar_one()
        )
    eng.dispose()

    # Status-card RCA writes operator_notes; empty rejected (matches FE trim no-op)
    empty = app_client.patch(
        f"/api/v1/test-results/{ids['tr']}/analysis",
        headers=CSRF,
        json={"analysis": "   ", "write_operator_note": True},
    )
    assert empty.status_code == 400

    huge = "x" * (ANALYSIS_MAX_CHARS + 1)
    over = app_client.patch(
        f"/api/v1/test-results/{ids['tr']}/analysis",
        headers=CSRF,
        json={"analysis": huge, "write_operator_note": True},
    )
    assert over.status_code == 400

    ok = app_client.patch(
        f"/api/v1/test-results/{ids['tr']}/analysis",
        headers=CSRF,
        json={"analysis": "new rca text", "write_operator_note": True},
    )
    assert ok.status_code == 200
    assert ok.json()["analysis_len"] == len("new rca text")

    # Run-detail style: no operator_notes
    app_client.patch(
        f"/api/v1/test-results/{ids['tr']}/analysis",
        headers=CSRF,
        json={"analysis": "run-detail only", "write_operator_note": False},
    )
    eng = _sa(database_url)
    with eng.connect() as conn:
        notes_after = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM public.operator_notes WHERE test_result_id = CAST(:tr AS uuid)"
                ),
                {"tr": ids["tr"]},
            ).scalar_one()
        )
        assert notes_after == notes_before + 1  # only the Status-card write added one
        rows = conn.execute(
            text(
                "SELECT action, target_type, target_id::text, meta::text FROM public.admin_audit_log"
            )
        ).mappings().all()
        blob = json.dumps([dict(r) for r in rows]).lower()
        assert "new rca text" not in blob
        assert "run-detail only" not in blob
        assert any(
            r["action"] == "scenario.defer" and r["target_type"] == "scenario" for r in rows
        )
        assert any(
            r["action"] == "test_result.analysis_update"
            and r["target_type"] == "test_result"
            and r["target_id"] == ids["tr"]
            for r in rows
        )
    eng.dispose()
