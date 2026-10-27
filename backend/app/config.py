"""Service configuration (environment variables / ``backend/.env``).

``get_settings()`` is cached for the life of the process; tests (and ``create_app``)
call ``reset_settings()`` after changing environment variables so a fresh app picks
up e.g. an isolated ``DATA_DIR`` / ``DATABASE_URL``.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_NAME = "Estimator — AI Pipe Takeoff"
#: The release this code is. Set it (and ``version`` in frontend/package.json) when a release
#: is tagged: ``scripts/check_release.py`` (in ``make ci``) fails when a tag on the commit
#: doesn't match.
RELEASE_VERSION = "1.1.0"

_DESCRIBE = re.compile(
    r"v?(?P<base>\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)(?:-(?P<ahead>\d+)-g(?P<sha>[0-9a-f]{4,40}))?"
)


def app_version(release: str | None = None) -> str:
    """The running version: the release the image was built from (``APP_RELEASE``, which
    ``deploy/ctl.sh`` sets from ``git describe --tags``: ``v1.0.1`` -> ``1.0.1``; a commit 3
    past it, ``v1.0.1-3-gabc1234`` -> ``1.0.1+3.gabc1234``), else :data:`RELEASE_VERSION`."""
    raw = (os.environ.get("APP_RELEASE", "") if release is None else release).strip()
    m = _DESCRIBE.fullmatch(raw)
    if not m:
        return RELEASE_VERSION
    if m.group("ahead") is None:
        return m.group("base")
    return f"{m.group('base')}+{m.group('ahead')}.g{m.group('sha')}"


APP_VERSION = app_version()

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
    #: ...and at the latest this many days after signing in, however often they are used
    #: (absolute lifetime; everyone signs in again at least this often). 0 = no absolute limit.
    SESSION_MAX_DAYS: int = 30
    #: Shortest password accepted for new passwords (8 at the lowest). Accounts whose password
    #: is shorter, or on the common-password list, are asked to choose a new one at their next
    #: sign-in (app/auth/passwords.py).
    PASSWORD_MIN_LENGTH: int = 12
    #: Turn down passwords found on the bundled list of common and leaked passwords (offline).
    PASSWORD_CHECK_COMMON: bool = True
    #: Extra words a password may not be (alone or with numbers and symbols added), comma
    #: separated: the company's name, its town, the product's nickname.
    PASSWORD_BLOCKED_WORDS: str = ""
    #: Per-account quotas (app/auth/quotas.py; 0 = no limit). API requests per minute per
    #: signed-in account and server process: reads (GET) and changes. Far above what the web
    #: app sends; they stop a runaway script or a stolen session.
    API_READS_PER_MINUTE: int = 3000
    #: Changes are not set lower than reads: undoing a bulk edit of a whole sheet sends one change
    #: per item, and the web app slows down and retries on 429 rather than stopping half-way.
    API_WRITES_PER_MINUTE: int = 3000
    #: Uploads per account in any 24 hours: files, and megabytes.
    UPLOADS_PER_USER_PER_DAY: int = 200
    UPLOAD_MB_PER_USER_PER_DAY: int = 10000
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

    # ---- Reading uploaded files in child processes (app/sandbox.py, docs/OPERATIONS.md) ----
    # PDFium, qpdf and the OCR read what users upload in separate processes with these
    # limits: a file that crashes, hangs or floods a reader fails its sheet or its job with
    # a message, and the API and the other users' jobs carry on. Memory is the resident
    # memory the server watches (plus an address-space cap on Linux); 0 = no limit.
    #: The upload check (page count, password): seconds and memory of its process.
    UPLOAD_CHECK_TIMEOUT_S: int = 60
    UPLOAD_CHECK_MEMORY_MB: int = 2048
    #: Reading and drawing one sheet (the analysis job's reader process).
    PAGE_TIMEOUT_S: int = 300
    #: OCR / tracing of one sheet (the page-reading worker processes, ``OCR_WORKERS``).
    OCR_PAGE_TIMEOUT_S: int = 1800
    #: Resident memory of each reader process (the job's reader and each page-reading
    #: worker); the server kills a reader that goes past it. In a container the limit used is
    #: at most 3/4 of the container's memory (:attr:`reader_memory_mb`), so one runaway reader
    #: is stopped before it fills the container.
    READER_MEMORY_MB: int = 6144
    #: Address space of every reader process on Linux (``RLIMIT_AS``): a single absurd
    #: allocation fails at once. Keep it far above READER_MEMORY_MB (OCR maps ~2.5x what it uses).
    READER_ADDRESS_SPACE_MB: int = 24576
    #: A whole analysis job, in minutes (0 = no limit). Estimators can also stop a job.
    JOB_TIMEOUT_MIN: int = 240
    #: Sheets of one file that may fail to read (crash, time limit, memory) before the
    #: whole file is given up.
    MAX_FAILED_PAGES: int = 5
    #: Drawing the marked-up PDF export (it opens the uploaded drawings in a child process).
    EXPORT_PDF_TIMEOUT_S: int = 600
    #: Start each PDF export's child process ahead of time, with its modules imported (an idle
    #: process of about 150 MB), so an export starts at once instead of after 1-2 s.
    EXPORT_PDF_PRESTART: bool = True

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

    @field_validator("SESSION_MAX_DAYS", "API_READS_PER_MINUTE", "API_WRITES_PER_MINUTE",
                     "UPLOADS_PER_USER_PER_DAY", "UPLOAD_MB_PER_USER_PER_DAY")
    @classmethod
    def _zero_is_off(cls, v: int) -> int:
        if v < 0:
            raise ValueError("must be >= 0 (0 = no limit)")
        return v

    @field_validator("PASSWORD_MIN_LENGTH")
    @classmethod
    def _password_min(cls, v: int) -> int:
        if not 8 <= v <= 128:
            raise ValueError("PASSWORD_MIN_LENGTH must be between 8 and 128")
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

    @field_validator("UPLOAD_CHECK_TIMEOUT_S", "PAGE_TIMEOUT_S", "OCR_PAGE_TIMEOUT_S", "MAX_FAILED_PAGES",
                     "EXPORT_PDF_TIMEOUT_S")
    @classmethod
    def _positive_reader(cls, v: int) -> int:
        if v < 1:
            raise ValueError("must be >= 1")
        return v

    @field_validator("UPLOAD_CHECK_MEMORY_MB", "READER_MEMORY_MB", "READER_ADDRESS_SPACE_MB", "JOB_TIMEOUT_MIN")
    @classmethod
    def _limit_or_zero(cls, v: int) -> int:
        if v < 0:
            raise ValueError("must be >= 0 (0 = no limit)")
        return v

    @property
    def reader_memory_mb(self) -> int:
        """``READER_MEMORY_MB``, capped at 3/4 of the container's memory limit when there is one
        (cgroup ``memory.max``): with the default 6 GB in a 6 GB container the limit would
        otherwise never be reached before the kernel's OOM killer acts."""
        from app import sandbox

        configured = int(self.READER_MEMORY_MB)
        container = sandbox.container_memory_mb()
        if not container or not configured:  # 0 = no limit, as set
            return configured
        return min(configured, max(512, container * 3 // 4))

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
    def password_blocked_words(self) -> tuple[str, ...]:
        return tuple(w.strip() for w in self.PASSWORD_BLOCKED_WORDS.split(",") if w.strip())

    @property
    def session_days(self) -> float:
        """Longest a session can last from now: the sliding window, capped by the absolute limit."""
        return float(min(self.SESSION_DAYS, self.SESSION_MAX_DAYS) if self.SESSION_MAX_DAYS else self.SESSION_DAYS)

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
