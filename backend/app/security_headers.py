"""Browser security headers on every response (pure ASGI middleware).

The web app is a built single-page app: one HTML page, module scripts, a stylesheet, fonts and
images from this server, and API calls back to it. Nothing is loaded from another site, so the
Content-Security-Policy only allows this origin:

* ``script-src 'self'`` — no inline scripts, no ``eval``; the built ``index.html`` has none.
* ``style-src 'self' 'unsafe-inline'`` — dialogs and menus (Radix, react-remove-scroll) add small
  ``<style>`` elements at run time, and the comparison report preview (a sandboxed ``srcdoc``
  frame, which inherits this policy) carries its own inline stylesheet. Inline styles cannot run
  code.
* ``img-src 'self' data: blob:`` — sheet images and thumbnails come from the API; the report's
  embedded pictures are ``data:`` URLs; downloads are handed to the browser as ``blob:`` URLs.
* ``frame-ancestors 'none'`` — the app is never framed by another page (clickjacking), as
  ``X-Frame-Options: DENY`` says for older browsers.
* ``object-src 'none'``, ``base-uri 'self'``, ``form-action 'self'``.

A response that already has a ``Content-Security-Policy`` keeps it (the comparison report sets
a stricter one of its own). The interactive API docs (``/api/docs``, off on a hosted install)
load Swagger UI from a CDN with an inline script, so they get no policy.

Also sent: ``Permissions-Policy`` (no camera, microphone, location, payment, USB ... ; the app
uses none), ``Cross-Origin-Opener-Policy: same-origin`` (other sites' windows get no handle on
the app's window; the app only opens its own pages, with ``noopener``), ``X-Content-Type-Options:
nosniff``, ``Referrer-Policy: strict-origin-when-cross-origin`` and ``X-Frame-Options: DENY``.
The HTTPS proxy (deploy/caddy/Caddyfile) adds HSTS.

``CONTENT_SECURITY_POLICY`` replaces the policy (``off`` sends none). See docs/OPERATIONS.md.
"""
from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])

PERMISSIONS_POLICY = ", ".join(f"{feature}=()" for feature in (
    "accelerometer", "autoplay", "camera", "display-capture", "geolocation", "gyroscope", "hid",
    "magnetometer", "microphone", "midi", "payment", "serial", "usb", "xr-spatial-tracking",
))

#: Swagger UI / OpenAPI (API_DOCS=1): served from a CDN with an inline script.
DOCS_PATHS = ("/api/docs", "/api/redoc")


#: Sent on every response unless the handler set the header itself.
STATIC_HEADERS: tuple[tuple[str, str], ...] = (
    ("Permissions-Policy", PERMISSIONS_POLICY),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
    ("X-Frame-Options", "DENY"),
)


def csp_from_setting(value: str) -> str | None:
    """The policy to send for the ``CONTENT_SECURITY_POLICY`` setting (None = send none)."""
    value = value.strip()
    if value.lower() == "off":
        return None
    return value or CONTENT_SECURITY_POLICY


class SecurityHeaders:
    def __init__(self, app: ASGIApp, csp: str | None = CONTENT_SECURITY_POLICY) -> None:
        self.app = app
        self.csp = csp or None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        csp = None if path.startswith(DOCS_PATHS) else self.csp

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in STATIC_HEADERS:
                    if name not in headers:
                        headers.append(name, value)
                if csp is not None and "content-security-policy" not in headers:
                    headers.append("Content-Security-Policy", csp)
            await send(message)

        await self.app(scope, receive, send_with_headers)
