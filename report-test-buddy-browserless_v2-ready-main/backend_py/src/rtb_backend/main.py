from __future__ import annotations

import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from rtb_backend.auth.routes_auth import router as auth_router
from rtb_backend.auth.routes_users import router as users_router
from rtb_backend.auth.sessions import cleanup_expired_sessions
from rtb_backend.config import get_settings
from rtb_backend.db import init_engine, session_scope
from rtb_backend.errors import ApiError, api_error_handler
from rtb_backend.dashboard.routes import router as dashboard_router
from rtb_backend.screens.routes import router as screens_router
from rtb_backend.sql_templates.routes import router as sql_templates_router

logging.basicConfig(level=logging.INFO)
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
        return JSONResponse(status_code=400, content={"error": "invalid_input"})

    from rtb_backend.runs.routes import router as runs_router
    from rtb_backend.tests_status.routes import router as tests_status_router

    app.include_router(auth_router)
    app.include_router(users_router)
    app.include_router(sql_templates_router)
    app.include_router(dashboard_router)
    app.include_router(screens_router)
    app.include_router(runs_router)
    app.include_router(tests_status_router)

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    return app


app = create_app()
