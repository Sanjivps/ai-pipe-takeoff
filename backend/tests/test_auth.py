"""User accounts and access control: first-run setup, sign-in, sessions, CSRF, lockout, roles,
admin user management and the legacy APP_PASSWORD mode (see app/auth)."""
from __future__ import annotations

import base64
from datetime import timedelta

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import db, jobs
from app.auth import passwords, service
from app.auth.middleware import MUST_CHANGE_DETAIL, SESSION_COOKIE, VIEWER_DETAIL, same_site_request
from app.auth.models import AuthSession, User
from app.auth.ratelimit import FailureWindow
from app.config import reset_settings
from app.main import create_app

ADMIN = {"email": "Admin@Example.com", "name": "Avery Admin", "password": "correct horse battery"}
ORIGIN = {"Origin": "http://testserver"}


# ------------------------------------------------------------------------ helpers

@pytest.fixture(autouse=True)
def _isolated(data_dir, monkeypatch, tmp_path):
    """Fresh DB per test, no frontend build, no auth settings from a developer's .env."""
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    for name in ("AUTH_REQUIRED", "ADMIN_EMAIL", "ADMIN_PASSWORD", "SESSION_COOKIE_SECURE", "PUBLIC_ORIGIN"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("APP_PASSWORD", "")
    monkeypatch.setattr(service, "ip_failures", FailureWindow(service.IP_FAILURE_LIMIT, service.IP_FAILURE_WINDOW_S))
    monkeypatch.setattr(service, "unknown_email_failures", FailureWindow(5, 15 * 60))
    reset_settings()
    db.reset_engine()
    service.reset_cache()
    yield
    jobs.shutdown(wait=True)


def _app():
    app = create_app()

    @app.get("/api/_whoami")
    def whoami(request: Request) -> dict:
        user = request.state.user
        if user is None:
            return {"user": None}
        return {"user": {"id": user.id, "email": user.email, "name": user.name, "role": user.role}}

    return app


@pytest.fixture()
def client():
    with TestClient(_app()) as c:
        yield c


def _setup(c: TestClient, **over) -> dict:
    r = c.post("/api/auth/setup", json={**ADMIN, **over})
    assert r.status_code == 201, r.text
    return r.json()


def _login(c: TestClient, email: str, password: str, **kw):
    return c.post("/api/auth/login", json={"email": email, "password": password}, **kw)


def _add_user(admin: TestClient, role: str, email: str, password: str | None = None, *, chosen: bool = True) -> dict:
    """Add an account. With ``password`` and ``chosen`` the account is as if its owner had
    already replaced the admin's password with this one (so it is not held at the
    choose-your-password step); a generated temporary password always has to be changed."""
    body = {"email": email, "name": email.split("@")[0].title(), "role": role}
    if password:
        body["password"] = password
    r = admin.post("/api/users", json=body)
    assert r.status_code == 201, r.text
    if password and chosen:
        with db.new_session() as s:
            s.get(User, r.json()["user"]["id"]).must_change_password = False
            s.commit()
    return r.json()


def _signed_in(app, email: str, password: str) -> TestClient:
    c = TestClient(app)
    r = _login(c, email, password)
    assert r.status_code == 200, r.text
    return c


def _session_rows() -> list[AuthSession]:
    with db.new_session() as s:
        return list(s.scalars(select(AuthSession)))


def _basic(pw: str) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"anyone:{pw}".encode()).decode()}


# ------------------------------------------------------------------------ passwords

def test_password_hashing_and_rules():
    h = passwords.hash_password("correct horse battery")
    assert h.startswith("$argon2id$") and "correct" not in h
    assert passwords.verify_password(h, "correct horse battery")
    assert not passwords.verify_password(h, "correct horse batterY")
    assert not passwords.verify_password(None, "anything")
    assert not passwords.verify_password("not-a-hash", "anything")
    assert passwords.hash_password("x" * 8) != passwords.hash_password("x" * 8)  # salted
    assert passwords.password_problem("short") == "Use at least 12 characters."
    assert passwords.password_problem("eleven char") == "Use at least 12 characters."
    assert passwords.password_problem("short", min_length=4) == "Use at least 8 characters."  # floor
    assert passwords.password_problem("pat@example.com", email="pat@example.com")
    assert passwords.password_problem("password")
    assert passwords.password_problem("a fine long passphrase") is None
    temp = passwords.temporary_password()
    assert len(temp) == 16 and passwords.password_problem(temp) is None


def test_failure_window():
    w = FailureWindow(3, 60)
    assert w.blocked_for("a") == 0
    for _ in range(3):
        w.add("a")
    assert w.blocked_for("a") > 0 and w.blocked_for("b") == 0
    w.clear("a")
    assert w.blocked_for("a") == 0


# ------------------------------------------------------------------------ open mode (no accounts)

def test_no_accounts_keeps_the_app_open(client):
    r = client.get("/api/auth/status")
    assert r.json() == {"mode": "open", "auth_required": False, "setup_required": True, "user": None,
                        "password_min_length": 12}
    assert client.get("/api/projects").status_code == 200
    assert client.post("/api/projects", json={"name": "Clinic"}).status_code == 201
    assert client.get("/api/_whoami").json() == {"user": None}
    assert client.get("/api/auth/me").status_code == 403  # nobody to be
    assert client.get("/api/users").status_code == 403
    assert client.post("/api/auth/login", json={"email": "a@b.co", "password": "whatever1"}).status_code == 401


# ------------------------------------------------------------------------ first-run setup

def test_setup_creates_the_first_admin_and_signs_in(client):
    r = client.post("/api/auth/setup", json=ADMIN)
    assert r.status_code == 201, r.text
    me = r.json()
    assert me["email"] == "admin@example.com" and me["role"] == "admin" and me["name"] == "Avery Admin"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=")
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower() and "Secure" not in cookie
    assert "Max-Age=1209600" in cookie  # 14 days

    status = client.get("/api/auth/status").json()
    assert status["mode"] == "accounts" and status["auth_required"] and not status["setup_required"]
    assert status["user"]["email"] == "admin@example.com"
    assert client.get("/api/auth/me").json()["role"] == "admin"
    assert client.get("/api/_whoami").json()["user"] == {
        "id": me["id"], "email": "admin@example.com", "name": "Avery Admin", "role": "admin"
    }
    # Only once.
    again = client.post("/api/auth/setup", json={**ADMIN, "email": "other@example.com"})
    assert again.status_code == 409

    # Everyone else now has to sign in; health, status and the SPA stay public.
    anon = TestClient(client.app)
    assert anon.get("/api/projects").status_code == 401
    assert anon.get("/api/projects").json() == {"detail": "Sign in required"}
    assert "www-authenticate" not in anon.get("/api/projects").headers  # no browser password prompt
    assert anon.get("/api/health").status_code == 200
    assert anon.get("/api/auth/status").json()["user"] is None
    assert anon.get("/api/auth/me").status_code == 401
    assert anon.get("/api/_whoami").status_code == 401


@pytest.mark.parametrize(
    "body, fragment",
    [
        ({"email": "not-an-email"}, "valid email"),
        ({"password": "short"}, "at least 12"),
        ({"name": "   "}, "Enter a name"),
        ({"password": "admin@example.com"}, "email address"),
    ],
)
def test_setup_validation(client, body, fragment):
    r = client.post("/api/auth/setup", json={**ADMIN, **body})
    assert r.status_code == 422 and fragment in r.json()["detail"]
    assert client.get("/api/auth/status").json()["mode"] == "open"


def test_auth_required_before_any_account(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    with TestClient(_app()) as c:
        status = c.get("/api/auth/status").json()
        assert status == {"mode": "setup", "auth_required": True, "setup_required": True, "user": None,
                          "password_min_length": 12}
        r = c.get("/api/projects")
        assert r.status_code == 401 and r.json()["detail"] == "Create the first admin account to start."
        assert c.get("/api/health").status_code == 200
        _setup(c)
        assert c.get("/api/projects").status_code == 200


def test_admin_bootstrap_from_environment(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "ops@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "a long bootstrap secret")
    with TestClient(_app()) as c:
        assert c.get("/api/auth/status").json()["mode"] == "accounts"
        assert c.get("/api/projects").status_code == 401
        r = _login(c, "OPS@example.com", "a long bootstrap secret")
        assert r.status_code == 200 and r.json()["role"] == "admin" and r.json()["name"] == "Administrator"
        c.post("/api/auth/password", json={"current_password": "a long bootstrap secret",
                                           "new_password": "changed after deploy"}, headers=ORIGIN)
    # A restart with the same environment doesn't recreate or reset anything.
    with TestClient(_app()) as c:
        assert _login(c, "ops@example.com", "a long bootstrap secret").status_code == 401
        assert _login(c, "ops@example.com", "changed after deploy").status_code == 200
        with db.new_session() as s:
            assert len(list(s.scalars(select(User)))) == 1


def test_admin_bootstrap_with_a_weak_password_refuses_to_start(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "ops@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    reset_settings()
    with pytest.raises(RuntimeError, match="ADMIN_EMAIL / ADMIN_PASSWORD rejected"):
        with TestClient(_app()):
            pass


@pytest.mark.parametrize("email, password, match", [
    ("admin@scan_set", "AdminPass-12345", "rejected: Enter a valid email address"),  # passes a '*@*' check
    ("ops@example.com", "", "Set both ADMIN_EMAIL and ADMIN_PASSWORD"),
    ("", "AdminPass-12345", "Set both ADMIN_EMAIL and ADMIN_PASSWORD"),
])
def test_admin_bootstrap_fails_closed_with_auth_required(monkeypatch, email, password, match):
    """A rejected bootstrap admin must not leave a hosted install in public first-run setup mode."""
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("ADMIN_EMAIL", email)
    monkeypatch.setenv("ADMIN_PASSWORD", password)
    reset_settings()
    db.init_db()
    with pytest.raises(RuntimeError, match=match):
        service.bootstrap_admin_from_env()
    with pytest.raises(RuntimeError):
        with TestClient(_app()):
            pass
    assert service.auth_mode() == "setup"  # nothing was created; the server never came up

    # Once an account exists the variables are ignored (bootstrap.sh blanks ADMIN_PASSWORD).
    with db.new_session() as s:
        service.setup_first_admin(s, email="owner@example.com", name="Owner", password="a long owner secret")
    service.reset_cache()
    assert service.bootstrap_admin_from_env() is None
    with TestClient(_app()) as c:
        assert c.get("/api/auth/status").json()["mode"] == "accounts"


# ------------------------------------------------------------------------ sign-in and sessions

def test_login_logout_and_me(client):
    _setup(client)
    c = TestClient(client.app)
    wrong = _login(c, "admin@example.com", "nope nope nope")
    unknown = _login(c, "nobody@example.com", "nope nope nope")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "Email or password is incorrect."}
    assert "set-cookie" not in wrong.headers

    r = _login(c, "  ADMIN@example.com ", ADMIN["password"])
    assert r.status_code == 200 and r.json()["email"] == "admin@example.com"
    assert c.get("/api/projects").status_code == 200
    with db.new_session() as s:
        assert s.scalar(select(User)).last_login_at is not None
    token = c.cookies.get(SESSION_COOKIE)
    assert token and all(row.id != token for row in _session_rows())  # only the hash is stored

    out = c.post("/api/auth/logout", headers=ORIGIN)
    assert out.status_code == 204 and f"{SESSION_COOKIE}=" in out.headers["set-cookie"]
    assert c.get("/api/projects").status_code == 401
    # The old token is dead server-side even if a copy of the cookie survives.
    replay = TestClient(client.app, cookies={SESSION_COOKIE: token})
    assert replay.get("/api/projects").status_code == 401
    assert c.post("/api/auth/logout").status_code == 204  # idempotent


def test_login_replaces_the_previous_session(client):
    _setup(client)
    first = client.cookies.get(SESSION_COOKIE)
    assert _login(client, ADMIN["email"], ADMIN["password"], headers=ORIGIN).status_code == 200
    assert client.cookies.get(SESSION_COOKIE) != first
    assert len(_session_rows()) == 1


def test_session_expiry_and_sliding_renewal(client):
    _setup(client)
    (row,) = _session_rows()
    original_expiry = row.expires_at

    # Recently used: no write, no new cookie.
    r = client.get("/api/projects")
    assert r.status_code == 200 and "set-cookie" not in r.headers

    # Used again after a while: the expiry slides forward and the cookie is re-sent.
    with db.new_session() as s:
        stored = s.get(AuthSession, row.id)
        stored.last_seen_at -= timedelta(hours=2)
        stored.expires_at -= timedelta(hours=2)
        s.commit()
    r = client.get("/api/projects")
    assert r.status_code == 200 and "Max-Age=1209600" in r.headers["set-cookie"]
    (row,) = _session_rows()
    assert row.expires_at >= original_expiry

    # Expired: refused, cookie cleared, row removed.
    with db.new_session() as s:
        stored = s.get(AuthSession, row.id)
        stored.expires_at = service.now_utc() - timedelta(seconds=1)
        s.commit()
    r = client.get("/api/projects")
    assert r.status_code == 401 and "Max-Age=0" in r.headers["set-cookie"]
    assert _session_rows() == []


def test_session_days_setting(monkeypatch):
    monkeypatch.setenv("SESSION_DAYS", "2")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    with TestClient(_app()) as c:
        cookie = c.post("/api/auth/setup", json=ADMIN).headers["set-cookie"]
        assert "Max-Age=172800" in cookie and "Secure" in cookie


def test_secure_cookie_over_https(monkeypatch):
    with TestClient(_app(), base_url="https://testserver") as c:
        r = c.post("/api/auth/setup", json=ADMIN)
        assert "Secure" in r.headers["set-cookie"]


def test_tampered_or_garbage_cookies_are_refused(client):
    _setup(client)
    for value in ("x", "a" * 500, client.cookies.get(SESSION_COOKIE) + "x"):
        c = TestClient(client.app, cookies={SESSION_COOKIE: value})
        assert c.get("/api/projects").status_code == 401


# ------------------------------------------------------------------------ CSRF

def test_csrf_origin_check(client, monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")
    reset_settings()
    _setup(client)
    evil = {"Origin": "https://evil.example"}
    r = client.post("/api/projects", json={"name": "x"}, headers=evil)
    assert r.status_code == 403 and "didn’t come from this site" in r.json()["detail"]
    assert client.post("/api/projects", json={"name": "x"}, headers={"Referer": "https://evil.example/page"}).status_code == 403
    assert client.post("/api/projects", json={"name": "x"}, headers={"Origin": "null"}).status_code == 403
    # Same host, a configured web-app origin, the Vite proxy on loopback, or no browser at all.
    assert client.post("/api/projects", json={"name": "a"}, headers=ORIGIN).status_code == 201
    assert client.post("/api/projects", json={"name": "b"}, headers={"Referer": "http://testserver/projects"}).status_code == 201
    assert client.post("/api/projects", json={"name": "c"}, headers={"Origin": "http://localhost:5173"}).status_code == 201
    assert client.post("/api/projects", json={"name": "d"},
                       headers={"Origin": "http://localhost:5401", "Host": "localhost:8401"}).status_code == 201
    assert client.post("/api/projects", json={"name": "e"}).status_code == 201
    # Reads are never blocked.
    assert client.get("/api/projects", headers=evil).status_code == 200
    # Login CSRF: signing a browser into someone else's account from another site.
    anon = TestClient(client.app)
    assert _login(anon, ADMIN["email"], ADMIN["password"], headers=evil).status_code == 403


def test_same_site_request_rules(monkeypatch):
    from starlette.datastructures import Headers

    def ok(**h) -> bool:
        return same_site_request(Headers({k.replace("_", "-"): v for k, v in h.items()}))

    assert ok(host="app.example.com")
    assert ok(host="app.example.com", origin="https://app.example.com")
    assert ok(host="internal:8000", x_forwarded_host="app.example.com", origin="https://app.example.com")
    assert not ok(host="app.example.com", origin="https://app.example.com.evil.io")
    assert not ok(host="app.example.com", origin="garbage")
    assert not ok(host="app.example.com", origin="http://localhost:5173".replace("5173", "9999"))
    assert ok(host="127.0.0.1:8000", origin="http://localhost:5173")


# ------------------------------------------------------------------------ lockout / rate limit

def test_account_lockout_after_repeated_failures(client):
    _setup(client)
    c = TestClient(client.app)
    for _ in range(4):
        assert _login(c, ADMIN["email"], "wrong password!").status_code == 401
    r = _login(c, ADMIN["email"], "wrong password!")
    assert r.status_code == 429 and "Try again in 15 minutes" in r.json()["detail"]
    assert int(r.headers["retry-after"]) > 0
    # Locked: even the right password is refused until the lock ends.
    assert _login(c, ADMIN["email"], ADMIN["password"]).status_code == 429
    users = client.get("/api/users").json()
    assert users[0]["locked_until"] is not None
    with db.new_session() as s:
        s.scalar(select(User)).locked_until = service.now_utc() - timedelta(seconds=1)
        s.commit()
    assert _login(c, ADMIN["email"], ADMIN["password"]).status_code == 200
    with db.new_session() as s:
        assert s.scalar(select(User)).failed_logins == 0


def test_unknown_emails_lock_out_the_same_way(client):
    _setup(client)
    c = TestClient(client.app)
    codes = [_login(c, "ghost@example.com", "wrong password!").status_code for _ in range(6)]
    assert codes == [401, 401, 401, 401, 429, 429]


def test_per_address_rate_limit(client, monkeypatch):
    _setup(client)
    monkeypatch.setattr(service, "ip_failures", FailureWindow(3, 60))
    c = TestClient(client.app)
    for i in range(3):
        assert _login(c, f"guess{i}@example.com", "wrong password!").status_code == 401
    r = _login(c, ADMIN["email"], ADMIN["password"])
    assert r.status_code == 429 and "retry-after" in r.headers


def test_lockout_settings(monkeypatch):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    monkeypatch.setenv("LOGIN_LOCKOUT_MINUTES", "1")
    with TestClient(_app()) as c:
        _setup(c)
        anon = TestClient(c.app)
        assert _login(anon, ADMIN["email"], "wrong password!").status_code == 401
        r = _login(anon, ADMIN["email"], "wrong password!")
        assert r.status_code == 429 and "1 minute" in r.json()["detail"]


# ------------------------------------------------------------------------ roles

def test_viewer_is_read_only(client):
    _setup(client)
    pid = client.post("/api/projects", json={"name": "Clinic"}).json()["id"]
    _add_user(client, "viewer", "vic@example.com", "viewer password 1")
    viewer = _signed_in(client.app, "vic@example.com", "viewer password 1")

    assert viewer.get("/api/projects").status_code == 200
    assert viewer.get(f"/api/projects/{pid}").status_code == 200
    assert viewer.get("/api/_whoami").json()["user"]["role"] == "viewer"
    for method, path, body in [
        ("POST", "/api/projects", {"name": "x"}),
        ("PATCH", f"/api/projects/{pid}", {"name": "y"}),
        ("DELETE", f"/api/projects/{pid}", None),
        ("PUT", f"/api/projects/{pid}/settings", {}),
        ("POST", "/api/users", {"email": "z@example.com", "name": "Z", "role": "admin"}),
    ]:
        r = viewer.request(method, path, json=body)
        assert r.status_code == 403 and r.json() == {"detail": VIEWER_DETAIL}, (method, path)
    assert client.get(f"/api/projects/{pid}").json()["name"] == "Clinic"
    # A viewer may still change their own password and sign out.
    r = viewer.post("/api/auth/password", json={"current_password": "viewer password 1", "new_password": "viewer password 2"})
    assert r.status_code == 204
    # ...and sign in again (e.g. as someone else) without signing out first.
    assert _login(viewer, "vic@example.com", "viewer password 2").status_code == 200
    assert viewer.post("/api/auth/logout").status_code == 204


def test_estimator_can_edit_but_not_manage_users(client):
    _setup(client)
    _add_user(client, "estimator", "est@example.com", "estimator pass 1")
    est = _signed_in(client.app, "est@example.com", "estimator pass 1")
    assert est.post("/api/projects", json={"name": "Clinic"}).status_code == 201
    r = est.get("/api/users")
    assert r.status_code == 403 and r.json()["detail"] == "Only admins can do this."
    assert est.post("/api/users", json={"email": "x@example.com", "name": "X"}).status_code == 403
    assert est.get("/api/_whoami").json()["user"]["role"] == "estimator"


def test_auth_required_false_lets_anonymous_requests_through(client, monkeypatch):
    _setup(client)
    _add_user(client, "viewer", "vic@example.com", "viewer password 1")
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    with TestClient(_app()) as anon:
        status = anon.get("/api/auth/status").json()
        assert status["mode"] == "accounts" and status["auth_required"] is False
        assert anon.post("/api/projects", json={"name": "x"}).status_code == 201
        assert anon.get("/api/_whoami").json() == {"user": None}
        viewer = _signed_in(anon.app, "vic@example.com", "viewer password 1")
        assert viewer.post("/api/projects", json={"name": "x"}).status_code == 403


# ------------------------------------------------------------------------ admin user management

def test_admin_creates_users_with_temporary_passwords(client):
    me = _setup(client)
    r = client.post("/api/users", json={"email": "Est@Example.com", "name": " Erin  Estimator ", "role": "estimator"})
    assert r.status_code == 201, r.text
    body = r.json()
    user, temp = body["user"], body["temporary_password"]
    assert user["email"] == "est@example.com" and user["name"] == "Erin Estimator" and user["role"] == "estimator"
    assert user["active"] and user["must_change_password"] and "password_hash" not in user and temp

    dup = client.post("/api/users", json={"email": "EST@example.com", "name": "Dup"})
    assert dup.status_code == 409
    assert client.post("/api/users", json={"email": "bad", "name": "X"}).status_code == 422
    assert client.post("/api/users", json={"email": "r@example.com", "name": "X", "role": "owner"}).status_code == 422

    est = _signed_in(client.app, "est@example.com", temp)
    me_est = est.get("/api/auth/me").json()
    assert me_est["must_change_password"] is True
    assert est.post("/api/auth/password", json={"current_password": temp, "new_password": "my own password"}).status_code == 204
    assert est.get("/api/auth/me").json()["must_change_password"] is False

    listed = client.get("/api/users").json()
    assert [u["email"] for u in listed] == ["admin@example.com", "est@example.com"]
    assert client.get(f"/api/users/{me['id']}").json()["role"] == "admin"
    assert client.get("/api/users/nope").status_code == 404

    # An admin-chosen password isn't echoed back.
    r = client.post("/api/users", json={"email": "v@example.com", "name": "V", "role": "viewer",
                                        "password": "chosen password"})
    assert r.json()["temporary_password"] is None


def test_temporary_password_must_be_replaced_before_anything_else(client):
    """The server holds an account on a temporary password at the choose-your-password step,
    whatever the web app shows: reads and changes are refused until a new password is set."""
    _setup(client)
    pid = client.post("/api/projects", json={"name": "Clinic"}).json()["id"]
    temp = _add_user(client, "estimator", "tess@example.com")["temporary_password"]
    picked = _add_user(client, "admin", "ada@example.com", "admin picked pw", chosen=False)
    assert picked["user"]["must_change_password"] is True

    tess = _signed_in(client.app, "tess@example.com", temp)
    for method, path, body in [
        ("GET", "/api/projects", None),
        ("GET", f"/api/projects/{pid}", None),
        ("GET", "/api/meta", None),
        ("POST", "/api/projects", {"name": "x"}),
        ("PUT", f"/api/projects/{pid}/settings", {}),
    ]:
        r = tess.request(method, path, json=body)
        assert r.status_code == 403 and r.json() == {"detail": MUST_CHANGE_DETAIL}, (method, path)
    # Only the sign-in endpoints answer.
    assert tess.get("/api/health").status_code == 200
    status = tess.get("/api/auth/status").json()
    assert status["user"]["must_change_password"] is True
    assert tess.get("/api/auth/me").json()["must_change_password"] is True
    # Wrong current password: still held.
    assert tess.post("/api/auth/password", json={"current_password": "not the temp", "new_password": "tess own pass"}).status_code == 422
    assert tess.get("/api/projects").status_code == 403
    assert tess.post("/api/auth/password", json={"current_password": temp, "new_password": "tess own pass"}).status_code == 204
    assert tess.get("/api/projects").status_code == 200
    assert tess.post("/api/projects", json={"name": "Mine"}).status_code == 201

    # An admin on an admin-chosen password is held too (even from user management).
    ada = _signed_in(client.app, "ada@example.com", "admin picked pw")
    r = ada.get("/api/users")
    assert r.status_code == 403 and r.json()["detail"] == MUST_CHANGE_DETAIL
    assert ada.post("/api/auth/logout").status_code == 204

    # An admin reset puts the account back at the step.
    tess_id = next(u["id"] for u in client.get("/api/users").json() if u["email"] == "tess@example.com")
    temp2 = client.patch(f"/api/users/{tess_id}", json={"reset_password": True}).json()["temporary_password"]
    tess2 = _signed_in(client.app, "tess@example.com", temp2)
    assert tess2.get("/api/projects").status_code == 403


def test_admin_changes_role_name_and_resets_password(client):
    _setup(client)
    created = _add_user(client, "viewer", "pat@example.com", "first password")
    uid = created["user"]["id"]
    pat = _signed_in(client.app, "pat@example.com", "first password")
    assert pat.post("/api/projects", json={"name": "x"}).status_code == 403

    r = client.patch(f"/api/users/{uid}", json={"role": "estimator", "name": "Pat Q"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "estimator" and r.json()["temporary_password"] is None
    # Role changes apply to the live session at once.
    assert pat.post("/api/projects", json={"name": "x"}).status_code == 201
    assert pat.get("/api/auth/me").json()["name"] == "Pat Q"

    r = client.patch(f"/api/users/{uid}", json={"reset_password": True})
    temp = r.json()["temporary_password"]
    assert r.status_code == 200 and temp and r.json()["user"]["must_change_password"]
    assert pat.get("/api/projects").status_code == 401  # signed out everywhere
    assert _login(TestClient(client.app), "pat@example.com", "first password").status_code == 401
    assert _login(TestClient(client.app), "pat@example.com", temp).status_code == 200

    r = client.patch(f"/api/users/{uid}", json={"password": "admin picked one"})
    assert r.status_code == 200 and r.json()["temporary_password"] is None
    assert client.patch(f"/api/users/{uid}", json={"password": "short"}).status_code == 422


def test_reset_unlocks_a_locked_account(client):
    _setup(client)
    uid = _add_user(client, "estimator", "lou@example.com", "lou password 1")["user"]["id"]
    anon = TestClient(client.app)
    for _ in range(5):
        _login(anon, "lou@example.com", "wrong password!")
    assert _login(anon, "lou@example.com", "lou password 1").status_code == 429
    temp = client.patch(f"/api/users/{uid}", json={"reset_password": True}).json()["temporary_password"]
    assert _login(anon, "lou@example.com", temp).status_code == 200


def test_deactivate_and_reactivate(client):
    me = _setup(client)
    uid = _add_user(client, "estimator", "dee@example.com", "dee password 1")["user"]["id"]
    dee = _signed_in(client.app, "dee@example.com", "dee password 1")

    assert client.delete(f"/api/users/{uid}").status_code == 204
    assert dee.get("/api/projects").status_code == 401
    assert _login(TestClient(client.app), "dee@example.com", "dee password 1").status_code == 401
    listed = {u["email"]: u for u in client.get("/api/users").json()}
    assert listed["dee@example.com"]["active"] is False

    assert client.patch(f"/api/users/{uid}", json={"active": True}).json()["user"]["active"] is True
    assert _login(TestClient(client.app), "dee@example.com", "dee password 1").status_code == 200

    # Admins can't lock themselves out.
    assert client.delete(f"/api/users/{me['id']}").status_code == 403
    assert client.patch(f"/api/users/{me['id']}", json={"role": "viewer"}).status_code == 403
    assert client.patch(f"/api/users/{me['id']}", json={"reset_password": True}).status_code == 403
    assert client.get("/api/auth/me").json()["role"] == "admin"


def test_last_active_admin_is_protected():
    """Defense in depth below the API's own-account check (e.g. a stale admin session)."""
    db.init_db()
    with db.new_session() as s:
        admin = service.create_user(s, email="a@example.com", name="A", role="admin", password="admin password")
        other = service.create_user(s, email="b@example.com", name="B", role="admin", password="admin password")
        s.commit()
        service.update_user(s, service.auth_user(other), admin, active=False)
        s.commit()
        ghost = service.AuthUser(id="ghost", email="g@example.com", name="G", role="admin")
        with pytest.raises(service.Conflict):
            service.update_user(s, ghost, other, role="viewer")


def test_change_password(client):
    _setup(client)
    other_device = _signed_in(client.app, ADMIN["email"], ADMIN["password"])
    wrong = client.post("/api/auth/password", json={"current_password": "not it at all", "new_password": "brand new pass"})
    assert wrong.status_code == 422 and "current password" in wrong.json()["detail"]
    same = client.post("/api/auth/password", json={"current_password": ADMIN["password"], "new_password": ADMIN["password"]})
    assert same.status_code == 422
    weak = client.post("/api/auth/password", json={"current_password": ADMIN["password"], "new_password": "short"})
    assert weak.status_code == 422

    ok = client.post("/api/auth/password", json={"current_password": ADMIN["password"], "new_password": "brand new pass"})
    assert ok.status_code == 204
    assert client.get("/api/projects").status_code == 200  # this session survives
    assert other_device.get("/api/projects").status_code == 401  # the others are signed out
    assert _login(TestClient(client.app), ADMIN["email"], "brand new pass").status_code == 200


# ------------------------------------------------------------------------ legacy APP_PASSWORD

def test_app_password_mode_until_the_first_account(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "s3cret")
    with TestClient(_app()) as c:
        r = c.get("/api/projects")
        assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")
        assert c.get("/api/health").status_code == 200
        assert c.get("/api/auth/status").status_code == 401  # behind the shared password too
        assert c.get("/api/projects", headers=_basic("s3cret")).status_code == 200
        status = c.get("/api/auth/status", headers=_basic("s3cret")).json()
        assert status["mode"] == "password" and status["auth_required"] and status["setup_required"]
        assert c.post("/api/projects", json={"name": "x"}, headers=_basic("s3cret")).status_code == 201
        # Cross-site writes are refused even with the browser's stored Basic credentials.
        evil = {**_basic("s3cret"), "Origin": "https://evil.example"}
        assert c.post("/api/projects", json={"name": "x"}, headers=evil).status_code == 403

        # Only someone who knows the shared password can create the first admin...
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 401
        assert c.post("/api/auth/setup", json=ADMIN, headers=_basic("s3cret")).status_code == 201
        # ...and from then on accounts supersede the shared password.
        anon = TestClient(c.app)
        r = anon.get("/api/projects", headers=_basic("s3cret"))
        assert r.status_code == 401 and "www-authenticate" not in r.headers
        assert c.get("/api/projects").status_code == 200  # the setup response signed us in


# ------------------------------------------------------------------------ web app & CLI

def test_web_app_files_stay_public_in_accounts_mode(monkeypatch, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>Estimator</title>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    monkeypatch.setenv("FRONTEND_DIST", str(dist))
    with TestClient(_app()) as c:
        _setup(c)
        anon = TestClient(c.app)
        assert anon.get("/").status_code == 200
        assert anon.get("/projects/abc/takeoff").status_code == 200
        assert anon.get("/assets/app.js").status_code == 200
        assert anon.get("/api/projects").status_code == 401


def test_cli_create_admin_and_reset(capsys):
    from app.auth import cli

    assert cli.main(["create-admin", "root@example.com", "Root", "--password", "root password 1"]) == 0
    assert cli.main(["create-admin", "root@example.com", "Root", "--password", "root password 1"]) == 1
    assert cli.main(["list"]) == 0
    assert "root@example.com" in capsys.readouterr().out
    assert cli.main(["reset-password", "root@example.com"]) == 0
    assert "Temporary password:" in capsys.readouterr().out
    assert cli.main(["reset-password", "nobody@example.com"]) == 1
    with TestClient(_app()) as c:
        assert c.get("/api/auth/status").json()["mode"] == "accounts"


def test_cors_preflight_is_not_blocked_by_sign_in(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173")
    with TestClient(_app()) as client:
        _setup(client)
        r = TestClient(client.app).options("/api/projects", headers={
            "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
        })
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert r.headers["access-control-allow-credentials"] == "true"
