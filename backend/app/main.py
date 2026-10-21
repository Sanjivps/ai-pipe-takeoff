"""FastAPI application factory.

Run in development::

    cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000

``create_app()`` re-reads settings and resets the DB engine, so tests can point a fresh
app at an isolated ``DATA_DIR`` / ``DATABASE_URL`` via environment variables. Nothing
touches the disk until the app starts (lifespan): then tables are created and jobs left
running by a previous process are marked as interrupted.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import db, jobs, storage
from app.api import api_router
from app.config import APP_NAME, APP_VERSION, get_settings, reset_settings
from app.services.errors import ServiceError

log = logging.getLogger("app")


class UploadSizeLimit:
    """Reject oversized uploads up front from Content-Length, and count the bytes actually
    streamed (a chunked request has no Content-Length) so the multipart parser never spools
    more than the limit to disk."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes + 1024 * 1024  # multipart framing adds a little on top of the file
        self.detail = f"File exceeds the {max_bytes // (1024 * 1024)} MB upload limit"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not (scope["type"] == "http" and scope.get("method") == "POST"
                and scope.get("path", "").endswith("/documents")):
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


class BasicAuth:
    """Shared-password HTTP Basic auth for a hosted install (active when APP_PASSWORD is set).

    Basic auth (not a bearer token) so the browser attaches the credential to fetches,
    ``<img>`` sheet images and export downloads by itself: the SPA needs no changes. The
    user name is ignored. ``/api/health`` stays open for container health checks.
    """

    def __init__(self, app: ASGIApp, password: str) -> None:
        self.app = app
        self.password = password.encode()

    def _authorized(self, scope: Scope) -> bool:
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                scheme, _, encoded = value.decode("latin-1").partition(" ")
                if scheme.lower() != "basic":
                    return False
                try:
                    _, _, given = base64.b64decode(encoded.strip(), validate=True).decode("utf-8").partition(":")
                except (binascii.Error, UnicodeDecodeError):
                    return False
                return hmac.compare_digest(given.encode(), self.password)
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") == "/api/health" or self._authorized(scope):
            await self.app(scope, receive, send)
            return
        response = JSONResponse(
            {"detail": "Sign in required"}, status_code=401, headers={"WWW-Authenticate": 'Basic realm="Estimator"'}
        )
        await response(scope, receive, send)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    db.init_db()
    recovered = jobs.recover_interrupted_jobs()
    log.info("%s %s started (data: %s, recovered jobs: %d)", APP_NAME, APP_VERSION, settings.DATA_DIR, recovered)
    try:
        yield
    finally:
        jobs.shutdown(wait=False)


def _mount_spa(app: FastAPI, dist: Path) -> None:
    """Serve the built frontend with an index.html fallback for client-side routes."""
    index = dist / "index.html"
    if not index.is_file():
        return

    @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
    def spa(full_path: str) -> Response:
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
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
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    @app.exception_handler(storage.UnsafePathError)
    async def _unsafe_path(_: Request, exc: storage.UnsafePathError) -> JSONResponse:
        return JSONResponse({"detail": "Not found"}, status_code=404)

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
    # Starlette runs the last-added middleware first: host check, then the password, then CORS.
    if settings.APP_PASSWORD:
        app.add_middleware(BasicAuth, password=settings.APP_PASSWORD)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.include_router(api_router, prefix="/api")
    _mount_spa(app, settings.FRONTEND_DIST)
    return app


app = create_app()
