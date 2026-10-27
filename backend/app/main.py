"""FastAPI application factory.

Run in development::

    cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000

``create_app()`` re-reads settings and resets the DB engine, so tests can point a fresh
app at an isolated ``DATA_DIR`` / ``DATABASE_URL`` via environment variables. Nothing
touches the disk until the app starts (lifespan): then tables are created and jobs left
running by a previous process are marked as interrupted.
"""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import db, jobs, observability, storage
from app.metrics import RequestMetricsMiddleware
from app.api import api_router
from app.auth import service as auth_service
from app.auth.middleware import AuthMiddleware
from app.config import APP_NAME, APP_VERSION, Settings, get_settings, reset_settings
from app.security_headers import SecurityHeaders, csp_from_setting
from app.services import approval
from app.services.errors import ServiceError, too_large_message

log = logging.getLogger("app")

#: A missing API route or file, in the estimator's words.
NOT_FOUND_MESSAGE = "This no longer exists. Reload the page to see the latest."


class UploadSizeLimit:
    """Reject oversized uploads up front from Content-Length, and count the bytes actually
    streamed (a chunked request has no Content-Length) so the multipart parser never spools
    more than the limit to disk."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes + 1024 * 1024  # multipart framing adds a little on top of the file
        self.detail = too_large_message(max_bytes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not (scope["type"] == "http" and scope.get("method") == "POST"
                and scope.get("path", "").endswith(("/documents", "/benchmarks"))):
            await self.app(scope, receive, send)
            return
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    too_big = int(value) > self.max_bytes
                except ValueError:
                    too_big = False
                if too_big:
                    await JSONResponse({"detail": self.detail}, status_code=413)(scope, receive, send)
                    return
                break

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # Must be an HTTPException: FastAPI turns any other error while parsing the form
                    # into a 400. The multipart parser closes its spooled temp files as it unwinds.
                    raise StarletteHTTPException(status_code=413, detail=self.detail)
            return message

        await self.app(scope, limited_receive, send)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()
    auth_service.bootstrap_admin_from_env(settings)
    _warn_about_dev_origins(settings)
    recovered = jobs.recover_interrupted_jobs()
    from .services import takeoff as takeoff_service

    takeoff_service.PDF_EXPORT_CHILDREN.reopen()  # closed by a previous shutdown in this process
    log.info("%s %s started (data: %s, recovered jobs: %d)", APP_NAME, APP_VERSION, settings.DATA_DIR, recovered)
    # Project figures (measured pipe, approval) come from each project's takeoff: prepare them
    # in the background, and again whenever a project changes or an analysis ends.
    approval.start_warmer()
    try:
        yield
    finally:
        jobs.shutdown(wait=False)
        approval.stop_warmer()
        _stop_page_readers()


def _warn_about_dev_origins(settings: Settings) -> None:
    """A hosted install (sign-in required) should not trust a development server's origin."""
    if settings.AUTH_REQUIRED is not True:
        return
    dev = [o for o in settings.cors_origins if urlsplit(o).hostname in ("localhost", "127.0.0.1", "::1")]
    if dev:
        log.warning(
            "CORS_ORIGINS trusts development origin(s) %s on an install that requires sign-in: "
            "pages there may use the API as the signed-in user. Leave CORS_ORIGINS empty in production.",
            ", ".join(dev),
        )


def _stop_page_readers() -> None:
    """Terminate the OCR / scan worker processes so a stop mid-analysis leaves none behind."""
    try:
        from .pipeline import ocr_text

        stopped = ocr_text.shutdown_workers()
        if stopped:
            log.info("stopped %d page-reading worker process(es)", stopped)
    except Exception:  # noqa: BLE001 - never block shutdown
        log.warning("could not stop the page-reading workers", exc_info=True)
    try:
        from .services import takeoff as takeoff_service

        takeoff_service.PDF_EXPORT_CHILDREN.close()  # the idle PDF-export child, if any
    except Exception:  # noqa: BLE001 - never block shutdown
        log.warning("could not stop the PDF export child process", exc_info=True)


def _mount_spa(app: FastAPI, dist: Path) -> None:
    """Serve the built frontend with an index.html fallback for client-side routes."""
    index = dist / "index.html"
    if not index.is_file():
        return

    @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
    def spa(full_path: str) -> Response:
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse({"detail": NOT_FOUND_MESSAGE}, status_code=404)
        if full_path:
            try:
                candidate = storage.resolve_inside(dist, full_path)
            except storage.UnsafePathError:
                candidate = None
            if candidate is not None and candidate.is_file():
                cache = "public, max-age=31536000, immutable" if "/assets/" in f"/{full_path}" else "no-cache"
                return FileResponse(candidate, headers={"Cache-Control": cache})
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


def create_app() -> FastAPI:
    reset_settings()
    db.reset_engine()
    auth_service.reset_cache()
    jobs.shutdown(wait=False)
    settings = get_settings()

    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        lifespan=_lifespan,
        docs_url="/api/docs" if settings.API_DOCS else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.API_DOCS else None,
    )

    @app.exception_handler(ServiceError)
    async def _service_error(_: Request, exc: ServiceError) -> JSONResponse:
        retry = getattr(exc, "retry_after_s", None)
        headers = {"Retry-After": str(retry)} if retry else None
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=headers)

    @app.exception_handler(storage.UnsafePathError)
    async def _unsafe_path(_: Request, exc: storage.UnsafePathError) -> JSONResponse:
        return JSONResponse({"detail": NOT_FOUND_MESSAGE}, status_code=404)

    @app.exception_handler(StaleDataError)
    @app.exception_handler(ObjectDeletedError)
    async def _replaced(_: Request, exc: Exception) -> JSONResponse:
        # A re-analysis replaced the item between our read and our write.
        return JSONResponse({"detail": "This item was replaced by a re-analysis. Refresh the sheet."}, status_code=404)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition", "ETag"],
    )
    app.add_middleware(UploadSizeLimit, max_bytes=settings.max_upload_bytes)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    # Starlette runs the last-added middleware first: security headers, host check, then sign-in
    # (accounts, or the legacy APP_PASSWORD while no account exists; sets request.state.user),
    # then CORS.
    app.add_middleware(AuthMiddleware)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    # Content-Security-Policy and the other browser security headers, on every response
    # (refusals from the host and sign-in checks included).
    app.add_middleware(SecurityHeaders, csp=csp_from_setting(settings.CONTENT_SECURITY_POLICY))
    # Outermost: JSON logs, the per-request log line and optional Sentry (all opt-in by env).
    observability.setup(app)
    app.add_middleware(RequestMetricsMiddleware)  # outermost: counts every request (GET /api/metrics)
    app.include_router(api_router, prefix="/api")
    _mount_spa(app, settings.FRONTEND_DIST)
    return app


app = create_app()
