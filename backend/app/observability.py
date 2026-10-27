"""Operations: structured logs, request logging, optional error reporting (Sentry).

Everything here is opt-in through the environment (``backend/.env`` or the container's
environment) and does nothing unless configured, so development and the tests behave as
before:

* ``LOG_FORMAT=json``: one JSON object per line on stderr for the app, uvicorn and every
  request (``ts``, ``level``, ``logger``, ``msg``, ``request_id`` and extra fields such as
  ``method``, ``path``, ``status``, ``duration_ms``, ``job_id``). The production compose
  file sets it; ``docker compose logs`` / any log shipper then reads structured lines.
  ``LOG_LEVEL`` (default ``INFO``) sets the level.
* Request log: one line per request (``/api/health`` at DEBUG so uptime pings don't flood
  the log) with an ``X-Request-ID`` response header that matches the log line. On by
  default in JSON mode; ``LOG_REQUESTS=0`` turns it off, ``LOG_REQUESTS=1`` turns it on in
  text mode too.
* ``SENTRY_DSN``: report unhandled errors and failed jobs to Sentry or any Sentry-compatible
  service (GlitchTip, self-hosted Sentry). Needs the optional ``sentry-sdk`` package (MIT;
  installed in the Docker image, ``backend/requirements-monitoring.txt`` otherwise). No
  request bodies, cookies or user emails are sent (``send_default_pii`` off).
"""
from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import APP_VERSION, BACKEND_DIR

log = logging.getLogger("app.request")


class OpsSettings(BaseSettings):
    """Monitoring settings (same ``backend/.env`` as :class:`app.config.Settings`)."""

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    LOG_FORMAT: Literal["text", "json"] = "text"
    LOG_LEVEL: str = "INFO"
    #: Empty = on in JSON mode, off in text mode.
    LOG_REQUESTS: Optional[bool] = None
    SENTRY_DSN: str = ""
    SENTRY_ENVIRONMENT: str = "production"
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0
    #: Shared secret that unlocks the detailed health report for an external monitor
    #: (``GET /api/health?deep=1`` with header ``X-Health-Token``). Admins and loopback
    #: callers always get the details.
    HEALTH_TOKEN: str = ""
    #: Where the nightly backups land (the production compose mounts it read-only here), so
    #: the health check can alert on a missing or old backup. Empty = not monitored.
    BACKUP_DIR: str = ""
    BACKUP_MAX_AGE_HOURS: float = 26.0
    DISK_WARN_FREE_PCT: float = 10.0
    DISK_FAIL_FREE_PCT: float = 3.0
    DISK_WARN_FREE_GB: float = 5.0
    DISK_FAIL_FREE_GB: float = 1.0
    #: A job queued longer than this (all workers busy) or running longer than
    #: ``JOB_STUCK_MINUTES`` is reported.
    QUEUE_WAIT_WARN_MINUTES: float = 15.0
    JOB_STUCK_MINUTES: float = 120.0

    @property
    def request_logging(self) -> bool:
        return self.LOG_FORMAT == "json" if self.LOG_REQUESTS is None else bool(self.LOG_REQUESTS)


def ops_settings() -> OpsSettings:
    return OpsSettings()


# ------------------------------------------------------------------------ JSON logs

request_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("request_id", default=None)

#: Attributes every LogRecord has; anything else was passed with ``extra=`` and is logged.
_STANDARD = frozenset(vars(logging.LogRecord("x", 0, "x", 0, "x", None, None))) | {
    "message", "asctime", "taskName", "color_message",  # uvicorn's ANSI-coloured copy of msg
}
#: Process start (monotonic), for the health report's uptime.
STARTED = time.monotonic()


def _jsonable(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    return str(value)


class JsonFormatter(logging.Formatter):
    """One JSON object per record: ts, level, logger, msg, request_id, extras, exc."""

    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        rid = request_id_var.get()
        if rid:
            out["request_id"] = rid
        for key, value in record.__dict__.items():
            if key not in _STANDARD and not key.startswith("_") and key not in out:
                out[key] = _jsonable(value)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        elif record.exc_text:
            out["exc"] = record.exc_text
        if record.stack_info:
            out["stack"] = self.formatStack(record.stack_info)
        return json.dumps(out, ensure_ascii=False, default=str)


_configured: Optional[tuple] = None


def setup_logging(settings: Optional[OpsSettings] = None) -> None:
    """Install the JSON handler on the root and uvicorn loggers (JSON mode only; idempotent)."""
    global _configured
    s = settings or ops_settings()
    key = (s.LOG_FORMAT, s.LOG_LEVEL.upper())
    if s.LOG_FORMAT != "json" or _configured == key:
        return
    level = logging.getLevelName(s.LOG_LEVEL.upper())
    if not isinstance(level, int):
        level = logging.INFO
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    handler._estimator = True  # type: ignore[attr-defined]
    root = logging.getLogger()
    root.handlers = [h for h in root.handlers if not getattr(h, "_estimator", False)]
    root.addHandler(handler)
    root.setLevel(level)
    # uvicorn installs its own text handlers before importing the app: route them through ours.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
    # Our request log replaces uvicorn's access log (it adds timing, user and request id).
    logging.getLogger("uvicorn.access").disabled = s.request_logging
    _configured = key


# ----------------------------------------------------------------- request logging

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_QUIET_PATHS = frozenset({"/api/health", "/api/metrics"})


class RequestLogMiddleware:
    """One structured log line per HTTP request, and an ``X-Request-ID`` response header."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"x-request-id"), "")
        rid = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        status = 500
        started = time.perf_counter()

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                message.setdefault("headers", [])
                MutableHeaders(scope=message)["X-Request-ID"] = rid
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            path = scope.get("path", "")
            user = (scope.get("state") or {}).get("user")
            client = scope.get("client")
            level = logging.DEBUG if path in _QUIET_PATHS or not path.startswith("/api") else logging.INFO
            if status >= 500:
                level = logging.ERROR
            log.log(level, "%s %s %d", scope.get("method"), path, status, extra={
                "method": scope.get("method"),
                "path": path,
                "status": status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                "client": client[0] if client else None,
                "user_id": getattr(user, "id", None),
            })
            request_id_var.reset(token)


# --------------------------------------------------------------------------- Sentry

_sentry_dsn: Optional[str] = None


def sentry_enabled() -> bool:
    return bool(_sentry_dsn)


def init_sentry(settings: Optional[OpsSettings] = None) -> bool:
    """Start Sentry-compatible error reporting when ``SENTRY_DSN`` is set. True when active."""
    global _sentry_dsn
    s = settings or ops_settings()
    dsn = s.SENTRY_DSN.strip()
    if not dsn:
        return False
    if dsn == _sentry_dsn:
        return True
    try:
        import sentry_sdk
    except ImportError:
        logging.getLogger(__name__).warning(
            "SENTRY_DSN is set but sentry-sdk is not installed (pip install -r requirements-monitoring.txt)"
        )
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=s.SENTRY_ENVIRONMENT or "production",
        release=f"estimator@{APP_VERSION}",
        traces_sample_rate=max(0.0, min(1.0, s.SENTRY_TRACES_SAMPLE_RATE)),
        send_default_pii=False,
        max_request_body_size="never",
    )
    _sentry_dsn = dsn
    logging.getLogger(__name__).info("Error reporting to Sentry is on (environment %s)", s.SENTRY_ENVIRONMENT)
    return True


def setup(app: Any) -> OpsSettings:
    """Configure logging and error reporting, and add the request log to ``app``."""
    s = ops_settings()
    setup_logging(s)
    init_sentry(s)
    if s.request_logging:
        app.add_middleware(RequestLogMiddleware)
    return s
