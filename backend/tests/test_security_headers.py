"""Browser security headers (app/security_headers.py), the production CORS default and the
CSRF check's trusted origins (PUBLIC_ORIGIN, CORS_ORIGINS)."""
from __future__ import annotations

import logging
import re

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.datastructures import Headers

from app import db
from app.api.benchmarks import REPORT_CSP
from app.auth import service
from app.auth.middleware import same_site_request
from app.config import BACKEND_DIR, REPO_DIR, Settings, reset_settings
from app.main import create_app
from app.security_headers import CONTENT_SECURITY_POLICY

ADMIN = {"email": "admin@example.com", "name": "Avery Admin", "password": "correct horse battery"}


@pytest.fixture(autouse=True)
def _isolated(data_dir, monkeypatch, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text('<!doctype html><script type="module" src="/assets/app.js"></script>')
    (dist / "assets" / "app.js").write_text("console.log(1)")
    monkeypatch.setenv("FRONTEND_DIST", str(dist))
    for name in ("AUTH_REQUIRED", "ADMIN_EMAIL", "ADMIN_PASSWORD", "SESSION_COOKIE_SECURE", "APP_PASSWORD",
                 "CORS_ORIGINS", "PUBLIC_ORIGIN", "CONTENT_SECURITY_POLICY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("API_DOCS", "1")
    reset_settings()
    db.reset_engine()
    service.reset_cache()


def _client() -> TestClient:
    app = create_app()

    @app.get("/api/_own_policy")
    def own_policy() -> Response:
        return Response("x", headers={"Content-Security-Policy": REPORT_CSP})

    app.router.routes.insert(0, app.router.routes.pop())  # ahead of the web app's catch-all route
    return TestClient(app)


def _parse(policy: str) -> dict[str, list[str]]:
    parts = (p.strip().split() for p in policy.split(";"))
    return {p[0]: p[1:] for p in parts if p}


def _csp(r) -> dict[str, list[str]]:
    assert len(r.headers.get_list("content-security-policy")) == 1
    return _parse(r.headers["content-security-policy"])


# ------------------------------------------------------------------ headers

def test_web_app_and_api_responses_carry_the_policy():
    with _client() as c:
        for path in ("/", "/projects/abc/sheets", "/assets/app.js", "/api/health", "/api/nope"):
            r = c.get(path)
            policy = _csp(r)
            assert policy["default-src"] == ["'self'"], path
            assert policy["script-src"] == ["'self'"], path  # no inline scripts, no eval
            assert policy["frame-ancestors"] == ["'none'"] and policy["object-src"] == ["'none'"]
            assert set(policy["img-src"]) == {"'self'", "data:", "blob:"}
            assert r.headers["cross-origin-opener-policy"] == "same-origin"
            assert "camera=()" in r.headers["permissions-policy"]
            assert "geolocation=()" in r.headers["permissions-policy"]
            assert r.headers["x-content-type-options"] == "nosniff"
            assert r.headers["x-frame-options"] == "DENY"
            assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_refusals_carry_the_headers_too():
    with _client() as c:
        r = c.get("/", headers={"Host": "evil.example"})  # not in ALLOWED_HOSTS
        assert r.status_code == 400 and _csp(r)["default-src"] == ["'self'"]
        c.post("/api/auth/setup", json=ADMIN)
        r = TestClient(c.app).get("/api/projects")  # signed out
        assert r.status_code == 401 and "frame-ancestors" in r.headers["content-security-policy"]


def test_a_response_with_its_own_policy_keeps_it():
    """The comparison report sets a stricter policy than the app's."""
    with _client() as c:
        r = c.get("/api/_own_policy")
        assert r.headers.get_list("content-security-policy") == [REPORT_CSP]


def test_report_policy_fits_inside_the_app_policy():
    """The report preview is a sandboxed srcdoc frame: it runs under the app's policy too, so
    everything the report's own policy allows must be allowed by the app's."""
    app, report = _parse(CONTENT_SECURITY_POLICY), _parse(REPORT_CSP)
    assert report["default-src"] == ["'none'"]
    for directive in ("style-src", "img-src"):
        assert set(report[directive]) <= set(app[directive]), directive


def test_api_docs_are_left_without_a_policy():
    """Swagger UI loads from a CDN with an inline script (API_DOCS=1, off on a hosted install)."""
    with _client() as c:
        r = c.get("/api/docs")
        assert r.status_code == 200 and "content-security-policy" not in r.headers
        assert r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("setting, expected", [
    ("off", None),
    ("default-src 'self'; img-src *", "default-src 'self'; img-src *"),
])
def test_policy_setting(monkeypatch, setting, expected):
    monkeypatch.setenv("CONTENT_SECURITY_POLICY", setting)
    with _client() as c:
        assert c.get("/").headers.get("content-security-policy") == expected


def test_built_web_app_needs_no_inline_script():
    """The page the policy protects: index.html (source and, when built, dist) loads its code
    from files only — no inline <script> bodies, no on* handler attributes."""
    pages = [REPO_DIR / "frontend" / "index.html", REPO_DIR / "frontend" / "dist" / "index.html"]
    for page in (p for p in pages if p.is_file()):
        html = page.read_text()
        for attrs, body in re.findall(r"<script\b([^>]*)>(.*?)</script>", html, flags=re.S | re.I):
            assert "src=" in attrs and not body.strip(), page
        assert not re.search(r"\son[a-z]+\s*=", html, flags=re.I), page
        assert not re.search(r"(src|href)=\"(https?:)?//", html), f"{page} loads from another site"


# ------------------------------------------------------------------ CORS / CSRF origins

def test_cors_trusts_no_other_site_by_default(monkeypatch):
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    # The default on a server, which has no backend/.env: a developer's .env copied from
    # .env.example trusts the Vite dev server on purpose, so the app here must not read it.
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    reset_settings()
    try:
        assert Settings().cors_origins == []
        with _client() as c:
            r = c.options("/api/projects", headers={
                "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
            })
            assert "access-control-allow-origin" not in r.headers
            r = c.get("/api/health", headers={"Origin": "http://localhost:5173"})
            assert "access-control-allow-origin" not in r.headers
    finally:
        reset_settings()


def test_dev_env_example_keeps_the_vite_origin():
    example = (BACKEND_DIR / ".env.example").read_text()
    assert re.search(r"^CORS_ORIGINS=http://localhost:5173", example, flags=re.M)
    makefile = (REPO_DIR / "Makefile").read_text()
    assert "CORS_ORIGINS" in makefile  # make dev / make backend allow the dev server


@pytest.mark.parametrize("value", ["*", "localhost:5173", "https://app.example.com/path", "ftp://x.example"])
def test_bad_cors_origins_are_refused(monkeypatch, value):
    monkeypatch.setenv("CORS_ORIGINS", value)
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        Settings(_env_file=None)


def test_public_origin_is_normalised_and_checked(monkeypatch):
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://Takeoff.Example.com/")
    s = Settings(_env_file=None)
    assert s.PUBLIC_ORIGIN == "https://takeoff.example.com"
    assert s.trusted_origins == {"https://takeoff.example.com"}
    monkeypatch.setenv("PUBLIC_ORIGIN", "takeoff.example.com")
    with pytest.raises(ValidationError, match="PUBLIC_ORIGIN"):
        Settings(_env_file=None)


def test_csrf_check_trusts_the_public_origin(monkeypatch):
    """Behind a proxy that rewrites Host (app:8000), the page's origin still matches PUBLIC_ORIGIN."""
    def ok(**h) -> bool:
        return same_site_request(Headers({k.replace("_", "-"): v for k, v in h.items()}))

    behind_proxy = {"host": "app:8000", "origin": "https://takeoff.example.com"}
    assert not ok(**behind_proxy)
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://takeoff.example.com")
    reset_settings()
    assert ok(**behind_proxy)
    assert ok(host="app:8000", referer="https://takeoff.example.com/projects/1")
    assert not ok(host="app:8000", origin="http://takeoff.example.com")  # scheme matters
    assert not ok(host="app:8000", origin="https://evil.example")
    assert not ok(host="app:8000", origin="http://localhost:5173")  # no dev origin in production
    # With PUBLIC_ORIGIN set, a forwarded host header is no longer trusted (defence in depth:
    # only the proxy reaches the app, but nothing then depends on the header it sets).
    assert not ok(host="app:8000", x_forwarded_host="evil.example", origin="https://evil.example")
    assert ok(host="app:8000", x_forwarded_host="takeoff.example.com", origin="https://takeoff.example.com")


def test_csrf_check_trusts_a_forwarded_host_only_without_a_public_origin(monkeypatch):
    def ok(**h) -> bool:
        return same_site_request(Headers({k.replace("_", "-"): v for k, v in h.items()}))

    monkeypatch.setenv("PUBLIC_ORIGIN", "")
    reset_settings()
    assert ok(host="internal:8000", x_forwarded_host="app.example.com", origin="https://app.example.com")
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://takeoff.example.com")
    reset_settings()
    assert not ok(host="internal:8000", x_forwarded_host="app.example.com", origin="https://app.example.com")


def test_sign_in_install_warns_about_a_dev_origin(monkeypatch, caplog):
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")
    with caplog.at_level(logging.WARNING, logger="app"), _client():
        pass
    assert any("development origin" in r.getMessage() for r in caplog.records)


def test_production_kit_sets_the_origins():
    compose = (REPO_DIR / "docker-compose.prod.yml").read_text()
    assert "PUBLIC_ORIGIN: https://${DOMAIN" in compose
    assert re.search(r"CORS_ORIGINS: \$\{CORS_ORIGINS:-\}", compose)
    env = (REPO_DIR / "deploy" / "env.example").read_text()
    assert re.search(r"^CORS_ORIGINS=$", env, flags=re.M)

