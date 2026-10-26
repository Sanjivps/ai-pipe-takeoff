"""Service configuration (environment variables / ``backend/.env``).

``get_settings()`` is cached for the life of the process; tests (and ``create_app``)
call ``reset_settings()`` after changing environment variables so a fresh app picks
up e.g. an isolated ``DATA_DIR`` / ``DATABASE_URL``.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_NAME = "Estimator — AI Pipe Takeoff"
APP_VERSION = "1.0.0"

#: ``backend/`` — relative paths in settings are resolved against this directory so the
#: service behaves the same no matter which working directory uvicorn is started from.
BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent


def _is_origin(value: str) -> bool:
    """``scheme://host[:port]`` with an http(s) scheme and nothing after the host."""
    try:
        parts = urlsplit(value.rstrip("/"))
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and not (
        parts.path or parts.query or parts.fragment or parts.username or parts.password
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    DATA_DIR: Path = BACKEND_DIR / "data"
    #: Empty -> ``sqlite:///<DATA_DIR>/app.db``.
    DATABASE_URL: str = ""
    ANTHROPIC_API_KEY: str = ""
    #: Empty = per-task model routing (see docs/LLM.md); set only to force ONE model for every task.
    LLM_MODEL: str = ""
    RENDER_DPI: int = 150
    #: Read text back with local OCR on vector pages whose text is drawn as shapes
    #: (e.g. sets printed with "Microsoft Print to PDF"); see app/pipeline/ocr_text.py.
    OCR_ENABLED: bool = True
    #: Resolution the OCR reads such pages at (300 suits 3/32" text printed half size).
    OCR_DPI: int = 300
    #: Read raster images pasted on outline sheets again at their own resolution (ocr_text.read_image_regions).
    OCR_IMAGE_REGIONS: bool = False
    #: Worker processes that read (OCR) / trace pages in parallel; 0 = min(4, cores - 2).
    OCR_WORKERS: int = 0
    #: Trace scanned (image-only) sheets into pipes, labels and tags; see app/pipeline/raster_extract.py.
    SCAN_DETECTION: bool = True
    MAX_UPLOAD_MB: int = 200
    #: Pages per uploaded PDF (checked at upload, before any analysis starts).
    MAX_PAGES: int = 500
    #: Other web origins whose pages may call the API with the user's session (CORS), comma-
    #: separated, e.g. ``http://localhost:5173`` for a dev server that does not proxy ``/api``.
    #: Empty (the default): only the site itself. ``make dev`` sets the Vite dev server's origin.
    CORS_ORIGINS: str = ""
    #: The address people open the app at (``https://takeoff.example.com``; the deploy kit sets
    #: it from DOMAIN). A change (POST/PUT/PATCH/DELETE) is accepted from a page on this origin,
    #: on the request's own host, or on a CORS_ORIGINS entry (CSRF check, app/auth/middleware.py).
    PUBLIC_ORIGIN: str = ""
    #: Content-Security-Policy of the web app and API responses. Empty = the built-in policy
    #: (app/security_headers.py); ``off`` sends none (only to debug a proxy that sets its own).
    CONTENT_SECURITY_POLICY: str = ""
    WORKERS: int = 2
    #: Shared password (HTTP Basic, any user name) — set it for any install others can reach.
    APP_PASSWORD: str = ""
    #: Sign-in with user accounts (docs/DEPLOYMENT.md). Empty = automatic: required as soon as
    #: one account exists. ``true`` also requires it before the first account (the app then shows
    #: the first-run setup page); ``false`` lets requests without a session through (local dev).
    AUTH_REQUIRED: bool | None = None
    #: Sessions expire after this many days without use (sliding).
    SESSION_DAYS: int = 14
    #: Secure flag on the session cookie. Empty = automatic (set when the request came over https).
    SESSION_COOKIE_SECURE: bool | None = None
    #: Headless bootstrap: creates this admin at start-up when no account exists yet.
    ADMIN_EMAIL: str = ""
    ADMIN_PASSWORD: str = ""
    ADMIN_NAME: str = "Administrator"
    #: Time zone of the dates and times in exports, approval stamps and messages (IANA name,
    #: e.g. America/Chicago, America/Denver, UTC). Stored times stay in UTC.
    DISPLAY_TIMEZONE: str = "America/Chicago"
    #: Failed sign-ins before an account is locked, and for how long.
    LOGIN_MAX_FAILURES: int = 5
    LOGIN_LOCKOUT_MINUTES: int = 15
    #: Host names the server answers to (blocks DNS rebinding); "*" allows any.
    ALLOWED_HOSTS: str = "localhost,127.0.0.1,[::1]"
    #: Serve the interactive API docs at /api/docs (turn off for a hosted install).
    API_DOCS: bool = True
    #: Built SPA served in production (index.html fallback for client-side routes).
    FRONTEND_DIST: Path = REPO_DIR / "frontend" / "dist"
    #: Symbol detector model for scanned sheets (ONNX, docs/DETECTOR.md). Empty = automatic:
    #: ``$DATA_DIR/models/symbol_detector.onnx``, then ``backend/models/symbol_detector.onnx``.
    DETECTOR_MODEL: str = ""
    #: Count the symbol detector's finds in the takeoff right away. Off (the default), they are
    #: stored as suggestions (source "detector", flagged for review) that count only once an
    #: estimator accepts them; turn on only after the model is validated on held-out projects.
    DETECTOR_AUTO_COUNT: bool = False

    @field_validator("DATA_DIR", "FRONTEND_DIST", mode="after")
    @classmethod
    def _absolute(cls, v: Path) -> Path:
        v = v.expanduser()
        return v if v.is_absolute() else (BACKEND_DIR / v).resolve()

    @field_validator("CORS_ORIGINS")
    @classmethod
    def _cors(cls, v: str) -> str:
        for origin in (o.strip() for o in v.split(",")):
            if origin == "*":
                # With credentials, a wildcard would let any site read the API as the signed-in user.
                raise ValueError("CORS_ORIGINS cannot be *: list the origins (scheme://host[:port])")
            if origin and not _is_origin(origin):
                raise ValueError(f"CORS_ORIGINS entry {origin!r} is not an origin like https://app.example.com")
        return v

    @field_validator("PUBLIC_ORIGIN")
    @classmethod
    def _public_origin(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if v and not _is_origin(v):
            raise ValueError("PUBLIC_ORIGIN must be an origin like https://takeoff.example.com (no path)")
        return v.lower()

    @field_validator("RENDER_DPI")
    @classmethod
    def _dpi(cls, v: int) -> int:
        if not 36 <= v <= 600:
            raise ValueError("RENDER_DPI must be between 36 and 600")
        return v

    @field_validator("AUTH_REQUIRED", "SESSION_COOKIE_SECURE", mode="before")
    @classmethod
    def _auto_bool(cls, v: object) -> object:
        # "" / "auto" in the environment mean "decide automatically".
        return None if isinstance(v, str) and v.strip().lower() in ("", "auto") else v

    @field_validator("SESSION_DAYS", "LOGIN_MAX_FAILURES", "LOGIN_LOCKOUT_MINUTES")
    @classmethod
    def _positive_auth(cls, v: int) -> int:
        if v < 1:
            raise ValueError("must be >= 1")
        return v

    @field_validator("OCR_DPI")
    @classmethod
    def _ocr_dpi(cls, v: int) -> int:
        if not 150 <= v <= 600:
            raise ValueError("OCR_DPI must be between 150 and 600")
        return v

    @field_validator("WORKERS", "MAX_UPLOAD_MB", "MAX_PAGES")
    @classmethod
    def _positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError("must be >= 1")
        return v

    @property
    def database_url(self) -> str:
        return self.DATABASE_URL or f"sqlite:///{self.DATA_DIR / 'app.db'}"

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def trusted_origins(self) -> frozenset[str]:
        """Origins (lower case, no trailing slash) whose pages may make changes: PUBLIC_ORIGIN
        and the CORS_ORIGINS entries."""
        origins = [self.PUBLIC_ORIGIN, *self.cors_origins]
        return frozenset(o.rstrip("/").lower() for o in origins if o)

    @property
    def allowed_hosts(self) -> list[str]:
        return [h.strip() for h in self.ALLOWED_HOSTS.split(",") if h.strip()] or ["localhost"]

    @property
    def max_upload_bytes(self) -> int:
        return self.MAX_UPLOAD_MB * 1024 * 1024


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings() -> None:
    """Forget the cached settings (re-read env on next ``get_settings()``)."""
    get_settings.cache_clear()
