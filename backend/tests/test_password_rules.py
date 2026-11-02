"""Password rules (minimum length, the offline common-password list, patterns, the install's
blocked words), the policy check at sign-in for accounts whose password no longer meets them,
and the absolute session lifetime beside the sliding one (app/auth, docs/DEPLOYMENT.md)."""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from app import db, jobs
from app.auth import passwords, service
from app.auth.middleware import MUST_CHANGE_DETAIL, SESSION_COOKIE
from app.auth.models import AuthSession, User
from app.auth.ratelimit import FailureWindow
from app.config import Settings, reset_settings
from app.main import create_app

ADMIN = {"email": "admin@example.com", "name": "Avery Admin", "password": "correct horse battery"}


@pytest.fixture(autouse=True)
def _isolated(data_dir, monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    for name in ("AUTH_REQUIRED", "ADMIN_EMAIL", "ADMIN_PASSWORD", "SESSION_COOKIE_SECURE", "APP_PASSWORD",
                 "PASSWORD_MIN_LENGTH", "PASSWORD_CHECK_COMMON", "PASSWORD_BLOCKED_WORDS", "SESSION_DAYS",
                 "SESSION_MAX_DAYS"):
        monkeypatch.delenv(name, raising=False)
    for name in ("AUTH_REQUIRED", "ADMIN_EMAIL", "ADMIN_PASSWORD", "SESSION_COOKIE_SECURE", "APP_PASSWORD"):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(service, "ip_failures", FailureWindow(service.IP_FAILURE_LIMIT, service.IP_FAILURE_WINDOW_S))
    monkeypatch.setattr(service, "unknown_email_failures", FailureWindow(5, 15 * 60))
    reset_settings()
    db.reset_engine()
    service.reset_cache()
    yield
    jobs.shutdown(wait=True)
    reset_settings()


def _client() -> TestClient:
    return TestClient(create_app())


def _old_account(email: str, password: str, *, name: str = "Old Timer", must_change: bool = False) -> None:
    """An account whose password was set under the old rules (written straight to the table)."""
    db.init_db()
    with db.new_session() as s:
        s.add(User(email=email, name=name, role="estimator", password_hash=passwords.hash_password(password),
                   active=True, must_change_password=must_change,
                   password_change_reason="temporary" if must_change else None, failed_logins=0))
        s.commit()


# ------------------------------------------------------------------------ the rule itself

@pytest.mark.parametrize("password", [
    "password1234",        # common word + digits
    "P@ssw0rd2024!",       # letter swaps + padding
    "Sunshine2024!",
    "iloveyou12345",
    "qwertyuiopas",        # keyboard row
    "1qaz2wsx3edc",        # keyboard columns
    "123456789012",        # digits run
    "abcdefghijkl",
    "zyxwvutsrqpo",        # backwards
    "aaaaaaaaaaaa",
    "abcabcabcabc",
    "passpasspass",
    "estimator2026",       # the product's name
    "  takeoff 123 !!",
])
def test_predictable_passwords_are_turned_down(password):
    assert passwords.password_problem(password) is not None


@pytest.mark.parametrize("password", [
    "correct horse battery",
    "tuesday lunch at the deli",
    "Kx7-moss-Harbor-91",
    "copper pipe and a wrench",
    "9 fittings short",
])
def test_ordinary_passphrases_pass(password):
    assert passwords.password_problem(password) is None


def test_own_details_and_blocked_words():
    assert passwords.password_problem("pat.jones2024", email="pat.jones@example.com")
    assert passwords.password_problem("PatJones!!123", name="Pat Jones")
    assert passwords.password_problem("redwood-fire-1!", blocked_words=("Redwood Fire",)) is not None
    assert passwords.password_problem("redwood fire protection crew", blocked_words=("Redwood Fire",)) is None
    # The list check can be turned off; patterns and length still apply.
    assert passwords.password_problem("sunshine2024", check_common=False) is None
    assert passwords.password_problem("qwertyuiopas", check_common=False) is not None


def test_bundled_list_loads_and_holds_the_usual_suspects():
    common = passwords.common_passwords()
    assert len(common) >= 25_000
    assert {"123456", "password", "qwerty", "iloveyou", "sunshine"} <= common


def test_settings_validation(monkeypatch):
    with pytest.raises(ValidationError):
        Settings(PASSWORD_MIN_LENGTH=6)
    with pytest.raises(ValidationError):
        Settings(SESSION_MAX_DAYS=-1)
    s = Settings(SESSION_DAYS=14, SESSION_MAX_DAYS=7, PASSWORD_BLOCKED_WORDS=" Acme , ,Widgets ")
    assert s.session_days == 7 and s.password_blocked_words == ("Acme", "Widgets")
    assert Settings(SESSION_DAYS=14, SESSION_MAX_DAYS=0).session_days == 14


def test_min_length_setting_reaches_the_api_and_the_status(monkeypatch):
    monkeypatch.setenv("PASSWORD_MIN_LENGTH", "16")
    reset_settings()
    with _client() as c:
        assert c.get("/api/auth/status").json()["password_min_length"] == 16
        r = c.post("/api/auth/setup", json={**ADMIN, "password": "fifteen chars ok"[:15]})
        assert r.status_code == 422 and "at least 16" in r.json()["detail"]
        assert c.post("/api/auth/setup", json={**ADMIN, "password": "sixteen chars ok!"}).status_code == 201


def test_blocked_words_setting(monkeypatch):
    monkeypatch.setenv("PASSWORD_BLOCKED_WORDS", "Acme Plumbing")
    reset_settings()
    with _client() as c:
        r = c.post("/api/auth/setup", json={**ADMIN, "password": "AcmePlumbing2026"})
        assert r.status_code == 422 and "company" in r.json()["detail"]


def test_common_password_refused_on_change(monkeypatch):
    with _client() as c:
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 201
        r = c.post("/api/auth/password", json={"current_password": ADMIN["password"], "new_password": "Password2024!"})
        assert r.status_code == 422 and "common" in r.json()["detail"]


# ------------------------------------------------------------------------ existing accounts

def test_short_old_password_must_be_replaced_at_next_sign_in():
    with _client() as c:
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 201
    _old_account("old@example.com", "tiny pw1")  # 8 characters: fine under the old rule
    with _client() as c:
        r = c.post("/api/auth/login", json={"email": "old@example.com", "password": "tiny pw1"})
        assert r.status_code == 200
        assert r.json()["must_change_password"] is True and r.json()["password_change_reason"] == "policy"
        status = c.get("/api/auth/status").json()
        assert status["user"]["password_change_reason"] == "policy"
        blocked = c.get("/api/projects")
        assert blocked.status_code == 403 and blocked.json()["detail"] == MUST_CHANGE_DETAIL
        r = c.post("/api/auth/password", json={"current_password": "tiny pw1", "new_password": "tiny pw2"})
        assert r.status_code == 422 and "at least 12" in r.json()["detail"]
        r = c.post("/api/auth/password", json={"current_password": "tiny pw1",
                                                "new_password": "a longer one this time"})
        assert r.status_code == 204
        me = c.get("/api/auth/me").json()
        assert me["must_change_password"] is False and me["password_change_reason"] is None
        assert c.get("/api/projects").status_code == 200
    with _client() as admin:
        assert admin.post("/api/auth/login", json={"email": ADMIN["email"], "password": ADMIN["password"]}).status_code == 200
        (old,) = [u for u in admin.get("/api/users").json() if u["email"] == "old@example.com"]
        assert old["must_change_password"] is False and old["password_change_reason"] is None


def test_common_old_password_is_flagged_too_and_a_good_one_is_left_alone():
    _old_account("weak@example.com", "sunshine2024")  # 12 characters, but on the list with a year added
    _old_account("fine@example.com", "lunch at the deli")
    with _client() as c:
        r = c.post("/api/auth/login", json={"email": "weak@example.com", "password": "sunshine2024"})
        assert r.json()["password_change_reason"] == "policy"
    with _client() as c:
        r = c.post("/api/auth/login", json={"email": "fine@example.com", "password": "lunch at the deli"})
        assert r.json()["must_change_password"] is False and r.json()["password_change_reason"] is None
    with db.new_session() as s:
        fine = s.scalar(select(User).where(User.email == "fine@example.com"))
        assert fine.must_change_password is False and fine.password_change_reason is None


def test_wrong_password_flags_nothing_and_temporary_reason_wins():
    _old_account("old@example.com", "tiny pw1")
    _old_account("temp@example.com", "short1", must_change=True)
    with _client() as c:
        assert c.post("/api/auth/login", json={"email": "old@example.com", "password": "nope nope"}).status_code == 401
    with db.new_session() as s:
        assert s.scalar(select(User).where(User.email == "old@example.com")).must_change_password is False
    with _client() as c:
        r = c.post("/api/auth/login", json={"email": "temp@example.com", "password": "short1"})
        assert r.json()["password_change_reason"] == "temporary"


def test_admin_created_and_reset_accounts_are_temporary():
    with _client() as c:
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 201
        created = c.post("/api/users", json={"email": "sam@example.com", "name": "Sam", "role": "estimator"}).json()
        assert created["user"]["password_change_reason"] == "temporary"
        assert len(created["temporary_password"]) == 16


@pytest.mark.parametrize("min_length", [24, 128])
def test_temporary_passwords_meet_a_raised_minimum(monkeypatch, capsys, min_length):
    """Adding, resetting from the Users page and resetting from the shell all generate a temporary
    password at least as long as PASSWORD_MIN_LENGTH, so none of them is refused by the rule."""
    from app.auth import cli

    monkeypatch.setenv("PASSWORD_MIN_LENGTH", str(min_length))
    reset_settings()
    long_phrase = ("the quick brown fox jumps over a lazy dog while seven grey herons wade through "
                   "the reeds and a kettle whistles somewhere down the lane past midnight")
    admin = {**ADMIN, "password": long_phrase[:max(min_length, 30)]}
    with _client() as c:
        assert c.post("/api/auth/setup", json=admin).status_code == 201
        r = c.post("/api/users", json={"email": "sam@example.com", "name": "Sam", "role": "estimator"})
        assert r.status_code == 201, r.text
        temp = r.json()["temporary_password"]
        assert len(temp) == min_length
        assert passwords.password_problem(temp, email="sam@example.com", name="Sam", min_length=min_length) is None

        r = c.patch(f"/api/users/{r.json()['user']['id']}", json={"reset_password": True})
        assert r.status_code == 200, r.text
        temp = r.json()["temporary_password"]
        assert len(temp) == min_length
        assert passwords.password_problem(temp, email="sam@example.com", name="Sam", min_length=min_length) is None

    capsys.readouterr()
    assert cli.main(["reset-password", "sam@example.com"]) == 0
    temp = capsys.readouterr().out.rsplit("Temporary password: ", 1)[1].strip()
    assert len(temp) == min_length
    assert passwords.password_problem(temp, email="sam@example.com", name="Sam", min_length=min_length) is None
    with _client() as c:
        r = c.post("/api/auth/login", json={"email": "sam@example.com", "password": temp})
        assert r.status_code == 200 and r.json()["password_change_reason"] == "temporary"


# ------------------------------------------------------------------------ session lifetime

def _age_session(days: float, *, idle_hours: float = 2) -> None:
    """Pretend the only session started ``days`` ago and was last used ``idle_hours`` ago."""
    now = service.now_utc()
    with db.new_session() as s:
        row = s.scalar(select(AuthSession))
        row.created_at = now - timedelta(days=days)
        row.last_seen_at = now - timedelta(hours=idle_hours)
        row.expires_at = now + timedelta(days=13)
        s.commit()


def _max_age(set_cookie: str) -> int:
    return int(set_cookie.split("Max-Age=")[1].split(";")[0])


def test_new_session_cookie_lasts_the_sliding_window():
    with _client() as c:
        cookie = c.post("/api/auth/setup", json=ADMIN).headers["set-cookie"]
        assert _max_age(cookie) == 14 * 86400


def test_sliding_renewal_stops_at_the_absolute_limit():
    with _client() as c:
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 201
        _age_session(29)  # one day left of the 30
        r = c.get("/api/projects")
        assert r.status_code == 200
        assert 86400 - 120 <= _max_age(r.headers["set-cookie"]) <= 86400
        (row,) = list(db.new_session().scalars(select(AuthSession)))
        assert row.expires_at <= row.created_at + timedelta(days=30, seconds=1)


def test_session_past_the_absolute_limit_ends_even_if_used_daily():
    with _client() as c:
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 201
        _age_session(30.01, idle_hours=1)
        r = c.get("/api/projects")
        assert r.status_code == 401 and "Max-Age=0" in r.headers["set-cookie"]
        assert c.cookies.get(SESSION_COOKIE) is None
    with db.new_session() as s:
        assert s.scalar(select(AuthSession)) is None


def test_absolute_limit_setting(monkeypatch):
    monkeypatch.setenv("SESSION_MAX_DAYS", "0")
    reset_settings()
    with _client() as c:
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 201
        _age_session(90)
        assert c.get("/api/projects").status_code == 200
    monkeypatch.setenv("SESSION_MAX_DAYS", "3")
    reset_settings()
    with _client() as c:
        cookie = c.post("/api/auth/login", json={"email": ADMIN["email"], "password": ADMIN["password"]}).headers["set-cookie"]
        assert _max_age(cookie) == 3 * 86400
