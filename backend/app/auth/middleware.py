"""Authentication for every request (pure ASGI middleware).

Sets ``request.state.user`` to an ``AuthUser`` (id, email, name, role) for a request made with
a valid session cookie, and to ``None`` otherwise (sign-in, setup, an install without
accounts). ``/api/health`` and ``/api/metrics`` are never refused here, but their session is
still resolved so an admin gets the deep report's details and the metrics. It also enforces, in this order:

1. the legacy shared password (HTTP Basic) while no account exists and ``APP_PASSWORD`` is set;
2. sign-in for every ``/api`` route except the public auth endpoints and ``/api/health``
   (the built web app's files stay public so the sign-in page can load);
3. CSRF: a state-changing request carrying credentials (or signing in) must come from this
   site: its ``Origin`` (or ``Referer``) must match the ``Host`` it was sent to (or, only while
   ``PUBLIC_ORIGIN`` is not set, the ``X-Forwarded-Host`` a proxy passed on), the configured
   ``PUBLIC_ORIGIN``, a ``CORS_ORIGINS`` entry, or be loopback-to-loopback (the Vite dev proxy). Browsers always
   send ``Origin`` on cross-site POST/PUT/PATCH/DELETE; together with the ``SameSite=Lax``
   session cookie that stops cross-site request forgery without any token plumbing in the SPA;
4. an account still on a temporary password (new account, or reset by an admin) must choose
   its own first: until then every API request but the sign-in endpoints (status, me, change
   password, sign out, sign in) gets 403, reads included;
5. viewers are read-only: any non-GET/HEAD/OPTIONS request from a viewer gets 403, except
   signing out and changing their own password;
6. per-account request rate (``app.auth.quotas``): over ``API_READS_PER_MINUTE`` /
   ``API_WRITES_PER_MINUTE`` the API answers 429 with ``Retry-After`` (the sign-in endpoints
   are not counted).
"""
from __future__ import annotations

import base64
import binascii
import hmac
from urllib.parse import urlsplit

import anyio.to_thread
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.auth import quotas, service
from app.config import get_settings

SESSION_COOKIE = "estimator_session"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
HEALTH_PATH = "/api/health"
METRICS_PATH = "/api/metrics"
#: Monitoring: never refused here, but a session is resolved so an admin gets the details; the
#: endpoints check the health token / admin / local caller themselves.
MONITORING_PATHS = frozenset({HEALTH_PATH, METRICS_PATH})
#: Answer without a session (each checks what it needs itself).
PUBLIC_API_PATHS = frozenset({*MONITORING_PATHS, "/api/auth/status", "/api/auth/login", "/api/auth/setup",
                              "/api/auth/logout"})
#: The only changes a view-only account may make (signing in again switches accounts).
VIEWER_WRITABLE_PATHS = frozenset({"/api/auth/logout", "/api/auth/password", "/api/auth/login"})
#: Sign-in endpoints get the same-site check even with no credentials (login CSRF).
SIGN_IN_PATHS = frozenset({"/api/auth/login", "/api/auth/setup"})
#: All an account on a temporary password may reach until it chooses its own.
PASSWORD_CHANGE_PATHS = PUBLIC_API_PATHS | {"/api/auth/me", "/api/auth/password"}

VIEWER_DETAIL = "View-only accounts can’t make changes."
MUST_CHANGE_DETAIL = "Choose your own password before continuing."
SIGN_IN_DETAIL = "Sign in required"
SETUP_DETAIL = "Create the first admin account to start."
CROSS_SITE_DETAIL = "Request blocked: it didn’t come from this site. Reload the page and try again."
_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})


def cookie_secure(scope: Scope) -> bool:
    configured = get_settings().SESSION_COOKIE_SECURE
    return configured if configured is not None else scope.get("scheme") == "https"


def session_cookie(token: str, *, secure: bool, max_age: int | None) -> str:
    """``Set-Cookie`` value for the session cookie (``max_age=0`` deletes it)."""
    parts = [f"{SESSION_COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Lax"]
    if max_age is not None:
        parts.append(f"Max-Age={max_age}")
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def session_max_age() -> int:
    """Max-Age of a new session's cookie (``SESSION_DAYS``, capped by ``SESSION_MAX_DAYS``)."""
    return int(get_settings().session_days * 24 * 3600)


def _hostname(netloc: str) -> str:
    try:
        return (urlsplit(f"//{netloc}").hostname or "").lower()
    except ValueError:
        return ""


def same_site_request(headers: Headers) -> bool:
    """CSRF check (see module docstring). A request without ``Origin`` and ``Referer`` is not
    from a browser page (curl, scripts, tests) and is allowed."""
    source = headers.get("origin") or headers.get("referer")
    if not source:
        return True
    if source == "null":
        return False
    try:
        parsed = urlsplit(source)
    except ValueError:
        return False
    if not parsed.scheme or not parsed.netloc:
        return False
    netloc = parsed.netloc.lower()
    settings = get_settings()
    hosts = [headers.get("host")]
    if not settings.PUBLIC_ORIGIN:
        # With PUBLIC_ORIGIN set (the deploy kit always sets it) the site's address is known:
        # a forwarded host header, which anything in front of the app could set, adds nothing.
        hosts.append(headers.get("x-forwarded-host"))
    for host in hosts:
        if host and netloc == host.split(",")[0].strip().lower():
            return True
    if f"{parsed.scheme.lower()}://{netloc}" in settings.trusted_origins:
        return True
    request_host = _hostname(headers.get("host") or "")
    return _hostname(netloc) in _LOOPBACK and request_host in _LOOPBACK


def _basic_password_ok(headers: Headers, password: str) -> bool:
    value = headers.get("authorization")
    if not value:
        return False
    scheme, _, encoded = value.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        _, _, given = base64.b64decode(encoded.strip(), validate=True).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError):
        return False
    return hmac.compare_digest(given.encode(), password.encode())


def _health_user(token: str) -> "service.AuthUser | None":
    try:
        if service.auth_mode() != "accounts":
            return None
        resolved = service.resolve_session(token)
    except Exception:  # noqa: BLE001 - the health check reports the database itself
        return None
    if resolved is None or resolved.user.must_change_password:
        return None
    return resolved.user


class AuthMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        state["user"] = None
        state["auth_session_id"] = None
        path: str = scope.get("path", "")
        if path in MONITORING_PATHS:
            # Never refused, but a signed-in admin gets the deep report's details: resolve the
            # session without enforcing anything (a broken database must not fail the check).
            token = cookie_parser(Headers(scope=scope).get("cookie", "")).get(SESSION_COOKIE, "")
            if token:
                state["user"] = await anyio.to_thread.run_sync(_health_user, token)
            await self.app(scope, receive, send)
            return

        settings = get_settings()
        headers = Headers(scope=scope)
        method = scope.get("method", "GET").upper()
        unsafe = method not in SAFE_METHODS
        is_api = path == "/api" or path.startswith("/api/")
        token = cookie_parser(headers.get("cookie", "")).get(SESSION_COOKIE, "")

        def resolve() -> tuple[service.Mode, service.ResolvedSession | None]:
            mode = service.auth_mode(settings)
            return mode, (service.resolve_session(token) if token and mode == "accounts" else None)

        mode, resolved = await anyio.to_thread.run_sync(resolve)
        state["auth_mode"] = mode

        async def deny(status: int, detail: str, *, basic: bool = False, clear_cookie: bool = False,
                       retry_after: float = 0) -> None:
            response = JSONResponse({"detail": detail}, status_code=status)
            if retry_after:
                response.headers["Retry-After"] = str(int(max(1, retry_after)))
            if basic:
                response.headers["WWW-Authenticate"] = 'Basic realm="Estimator"'
            if clear_cookie:
                response.headers.append("set-cookie", session_cookie("", secure=cookie_secure(scope), max_age=0))
            await response(scope, receive, send)

        if mode == "open":
            if unsafe and path in SIGN_IN_PATHS and not same_site_request(headers):
                await deny(403, CROSS_SITE_DETAIL)
                return
            await self.app(scope, receive, send)
            return

        if mode == "password":
            if not _basic_password_ok(headers, settings.APP_PASSWORD):
                await deny(401, SIGN_IN_DETAIL, basic=True)
                return
            if unsafe and not same_site_request(headers):
                await deny(403, CROSS_SITE_DETAIL)
                return
            await self.app(scope, receive, send)
            return

        # accounts / setup
        if resolved is not None:
            state["user"] = resolved.user
            state["auth_session_id"] = resolved.session_id
        stale_cookie = bool(token) and resolved is None
        # CORS preflights never carry cookies: let them through to the CORS middleware.
        needs_session = is_api and path not in PUBLIC_API_PATHS and method != "OPTIONS"
        if needs_session and resolved is None and service.sign_in_required(mode, settings):
            await deny(401, SETUP_DETAIL if mode == "setup" else SIGN_IN_DETAIL, clear_cookie=stale_cookie)
            return
        if is_api and unsafe and (resolved is not None or path in SIGN_IN_PATHS) and not same_site_request(headers):
            await deny(403, CROSS_SITE_DETAIL)
            return
        if (
            resolved is not None and resolved.user.must_change_password and is_api
            and path not in PASSWORD_CHANGE_PATHS and method != "OPTIONS"
        ):
            await deny(403, MUST_CHANGE_DETAIL)
            return
        if resolved is not None and resolved.user.role == "viewer" and unsafe and path not in VIEWER_WRITABLE_PATHS:
            await deny(403, VIEWER_DETAIL)
            return
        if resolved is not None and is_api and method != "OPTIONS" and path not in PASSWORD_CHANGE_PATHS:
            wait = quotas.request_wait(resolved.user.id, write=unsafe)
            if wait:
                await deny(429, quotas.RATE_DETAIL.format(wait=quotas.wait_text(wait)), retry_after=wait)
                return

        if not (resolved is not None and resolved.refreshed) and not stale_cookie:
            await self.app(scope, receive, send)
            return

        refreshed_cookie = (
            session_cookie(token, secure=cookie_secure(scope), max_age=resolved.max_age_s)
            if resolved is not None
            else session_cookie("", secure=cookie_secure(scope), max_age=0)
        )

        async def send_with_cookie(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                # The handler may have set or cleared the cookie itself (sign-in, sign-out).
                if not any(v.startswith(f"{SESSION_COOKIE}=") for v in response_headers.getlist("set-cookie")):
                    response_headers.append("set-cookie", refreshed_cookie)
            await send(message)

        await self.app(scope, receive, send_with_cookie)
