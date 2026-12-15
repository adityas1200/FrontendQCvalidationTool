from __future__ import annotations

import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from rtb_backend.artifacts.store import validate_artifact_store_config
from rtb_backend.auth.routes_auth import router as auth_router
from rtb_backend.auth.routes_users import router as users_router
from rtb_backend.auth.sessions import cleanup_expired_sessions
from rtb_backend.config import get_settings
from rtb_backend.db import init_engine, session_scope
from rtb_backend.errors import ApiError, api_error_handler
from rtb_backend.logging_config import configure_api_logging
from rtb_backend.dashboard.routes import router as dashboard_router
from rtb_backend.screens.routes import router as screens_router
from rtb_backend.sql_templates.routes import router as sql_templates_router

configure_api_logging()
_log = logging.getLogger("rtb")


def _cleanup_loop(stop: threading.Event) -> None:
    while not stop.wait(30 * 60):
        try:
            db = session_scope()
            try:
                n = cleanup_expired_sessions(db)
                db.commit()
                if n:
                    _log.info("session_cleanup deleted=%s", n)
            finally:
                db.close()
        except Exception:
            _log.exception("session_cleanup_failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    validate_artifact_store_config()  # fail fast (e.g. s3 without bucket)
    init_engine(settings)
    # Startup cleanup
    try:
        db = session_scope()
        try:
            n = cleanup_expired_sessions(db)
            db.commit()
            _log.info("session_cleanup_startup deleted=%s", n)
        finally:
            db.close()
    except Exception:
        _log.exception("session_cleanup_startup_failed")

    stop = threading.Event()
    t = threading.Thread(target=_cleanup_loop, args=(stop,), daemon=True)
    t.start()
    yield
    stop.set()


def create_app() -> FastAPI:
    app = FastAPI(title="RTB Python Backend", version="0.1.0", lifespan=lifespan)
    app.add_exception_handler(ApiError, api_error_handler)

    @app.exception_handler(HTTPException)
    async def http_exception_as_error(request: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, str):
            return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})
        return JSONResponse(status_code=exc.status_code, content={"error": "error"})

    @app.exception_handler(RequestValidationError)
    async def validation_as_invalid_input(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Settings: never echo input values (secrets may be in the body).
        if request.url.path.startswith("/api/v1/settings"):
            fields: list[str] = []
            for err in exc.errors():
                loc = err.get("loc") or ()
                # Skip "body" prefix; keep field names only.
                parts = [str(x) for x in loc if x != "body"]
                if parts:
                    fields.append(".".join(parts))
            # Deduplicate while preserving order
            seen: set[str] = set()
            uniq = []
            for f in fields:
                if f not in seen:
                    seen.add(f)
                    uniq.append(f)
            return JSONResponse(
                status_code=400,
                content={"error": "validation_failed", "fields": uniq},
            )
        return JSONResponse(status_code=400, content={"error": "invalid_input"})

    from rtb_backend.runs.routes import router as runs_router
    from rtb_backend.tests_status.routes import router as tests_status_router
    from rtb_backend.settings.routes import router as settings_router
    from rtb_backend.scenarios.routes import router as scenarios_router
    from rtb_backend.jobs.routes import router as jobs_router
    from rtb_backend.health.routes import router as health_router
    from rtb_backend.admin.routes import router as admin_router
    from rtb_backend.test_results.routes import router as test_results_router
    from rtb_backend.script_chat.routes import router as script_chat_router
    from rtb_backend.orchestrate.routes import router as orchestrate_router

    app.include_router(auth_router)
    app.include_router(users_router)
    app.include_router(sql_templates_router)
    app.include_router(dashboard_router)
    app.include_router(screens_router)
    app.include_router(scenarios_router)
    app.include_router(runs_router)
    app.include_router(tests_status_router)
    app.include_router(settings_router)
    app.include_router(jobs_router)
    app.include_router(health_router)
    app.include_router(admin_router)
    app.include_router(test_results_router)
    app.include_router(script_chat_router)
    app.include_router(orchestrate_router)

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    return app


app = create_app()
