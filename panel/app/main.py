"""FastAPI application for the BOINC Umbrel panel."""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .boinc_rpc import BoincError
from .config import Settings
from .errors import ApiError
from .services import PanelService

logger = logging.getLogger("boinc_umbrel")

MAX_BODY_BYTES = 1_000_000


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or Settings.from_env()
    service = PanelService(settings)

    async def _background_loop() -> None:
        interval = max(1.0, float(settings.sample_interval))
        while True:
            try:
                await asyncio.to_thread(service.tick)
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - defensive background guard
                logger.exception("Background telemetry tick failed")
            await asyncio.sleep(interval)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task: Optional[asyncio.Task] = None
        if settings.background:
            task = asyncio.create_task(_background_loop())
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(
        title="BOINC Umbrel Panel",
        version=settings.version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.service = service
    app.state.settings = settings

    # ------------------------------------------------------------------ middleware

    @app.middleware("http")
    async def security_and_limits(request: Request, call_next):
        length = request.headers.get("content-length")
        if length is not None:
            try:
                if int(length) > MAX_BODY_BYTES:
                    return JSONResponse(
                        status_code=413,
                        content={"error": {"code": "payload_too_large", "message": "Request body is too large"}},
                    )
            except ValueError:
                pass
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; "
            "form-action 'self'; frame-ancestors 'self'",
        )
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # ------------------------------------------------------------------ error handlers

    @app.exception_handler(ApiError)
    async def _api_error_handler(_request: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status_code, content={"error": exc.as_dict()})

    @app.exception_handler(BoincError)
    async def _boinc_error_handler(_request: Request, exc: BoincError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(_request: Request, exc: RequestValidationError):
        fields: Dict[str, str] = {}
        for item in exc.errors():
            location = [str(part) for part in item.get("loc", []) if part not in ("body", "query", "path")]
            if location:
                fields[".".join(location)] = str(item.get("type", "invalid"))
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Invalid request",
                    "fields": fields,
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error_handler(_request: Request, exc: StarletteHTTPException):
        code = "not_found" if exc.status_code == 404 else "http_error"
        message = "Not found" if exc.status_code == 404 else str(exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": message}},
        )

    @app.exception_handler(Exception)
    async def _unhandled_error_handler(_request: Request, exc: Exception):
        logger.exception("Unhandled panel error")
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "internal_error", "message": "Internal panel error"}},
        )

    # ------------------------------------------------------------------ API

    @app.get("/api/health")
    def health() -> Dict[str, Any]:
        return {"status": "ok", "version": settings.version, "time": int(time.time())}

    @app.get("/api/dashboard")
    def dashboard() -> Dict[str, Any]:
        return service.dashboard()

    @app.get("/api/projects/catalog")
    def project_catalog() -> Dict[str, Any]:
        return service.project_catalog()

    @app.post("/api/projects/config")
    def project_config(payload: Dict[str, Any]) -> Dict[str, Any]:
        return service.get_project_config(payload.get("project_url"))

    @app.post("/api/projects/attach")
    def project_attach(payload: Dict[str, Any]) -> Dict[str, Any]:
        return service.attach_project(payload)

    @app.post("/api/projects/action")
    def project_action(payload: Dict[str, Any]) -> Dict[str, Any]:
        return service.project_action(payload)

    @app.put("/api/projects/share")
    def project_share(payload: Dict[str, Any]) -> Dict[str, Any]:
        return service.set_resource_share(payload)

    @app.post("/api/tasks/action")
    def task_action(payload: Dict[str, Any]) -> Dict[str, Any]:
        return service.task_action(payload)

    @app.post("/api/run-mode")
    def run_mode(payload: Dict[str, Any]) -> Dict[str, Any]:
        return service.set_run_mode(payload.get("mode"))

    @app.get("/api/logs")
    def logs(
        level: str = Query("all"),
        project: str = Query(""),
        q: str = Query(""),
        limit: int = Query(500),
        after_seqno: int = Query(0),
    ) -> Dict[str, Any]:
        return service.logs(
            level=level,
            project=project,
            query=q,
            limit=limit,
            after_seqno=after_seqno,
        )

    @app.get("/api/settings")
    def get_settings() -> Dict[str, Any]:
        return service.get_settings()

    @app.put("/api/settings/compute")
    def set_compute(payload: Dict[str, Any]) -> Dict[str, Any]:
        return service.set_compute_settings(payload)

    @app.patch("/api/settings/ui")
    def set_ui(payload: Dict[str, Any]) -> Dict[str, Any]:
        return service.set_ui_settings(payload)

    @app.patch("/api/settings/notifications")
    def set_notifications(payload: Dict[str, Any]) -> Dict[str, Any]:
        return service.set_notification_prefs(payload)

    @app.get("/api/notifications")
    def notifications(limit: int = Query(30)) -> Dict[str, Any]:
        return service.recent_notifications(limit)

    @app.get("/api/updates")
    def updates(force: bool = Query(False)) -> Dict[str, Any]:
        return service.check_updates(force=force)

    @app.get("/api/config/export")
    def config_export() -> JSONResponse:
        config = service.export_config()
        return JSONResponse(
            content=config,
            headers={
                "Content-Disposition": 'attachment; filename="boinc-umbrel-config.json"',
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/config/import")
    def config_import(payload: Dict[str, Any]) -> Dict[str, Any]:
        return service.import_config(payload)

    # ------------------------------------------------------------------ static SPA

    if settings.static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")

    index_file = settings.static_dir / "index.html"

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(str(index_file), media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            return JSONResponse(
                status_code=404,
                content={"error": {"code": "not_found", "message": "Not found"}},
            )
        if not index_file.is_file():
            return JSONResponse(
                status_code=500,
                content={"error": {"code": "ui_missing", "message": "Panel UI files are missing"}},
            )
        return FileResponse(str(index_file), media_type="text/html", headers={"Cache-Control": "no-cache"})

    return app


# Uvicorn entrypoint: uvicorn app.main:app
app = create_app()
