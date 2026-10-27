"""Per-account quotas (app/auth/quotas.py): API request rate per minute and uploads per day."""
from __future__ import annotations

import io
import os
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import db, jobs
from app.api import documents
from app.auth import quotas, service
from app.auth.ratelimit import FailureWindow
from app.config import reset_settings
from app.main import create_app
from app.models_audit import AuditEvent

ADMIN = {"email": "admin@example.com", "name": "Avery Admin", "password": "correct horse battery"}
LIMITS = ("API_READS_PER_MINUTE", "API_WRITES_PER_MINUTE", "UPLOADS_PER_USER_PER_DAY", "UPLOAD_MB_PER_USER_PER_DAY")


@pytest.fixture(autouse=True)
def _isolated(data_dir, monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    for name in ("AUTH_REQUIRED", "ADMIN_EMAIL", "ADMIN_PASSWORD", "SESSION_COOKIE_SECURE", "APP_PASSWORD"):
        monkeypatch.setenv(name, "")
    for name in LIMITS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(service, "ip_failures", FailureWindow(service.IP_FAILURE_LIMIT, service.IP_FAILURE_WINDOW_S))
    monkeypatch.setattr(quotas, "reads", quotas.MinuteCounter())
    monkeypatch.setattr(quotas, "writes", quotas.MinuteCounter())
    # Uploads are accepted without reading the PDF or starting an analysis.
    monkeypatch.setattr(documents, "_inspect_pdf", lambda path, max_pages: 1)
    monkeypatch.setattr(documents.jobs, "submit", lambda job_id, fn: None)
    reset_settings()
    db.reset_engine()
    service.reset_cache()
    yield
    jobs.shutdown(wait=True)
    reset_settings()


def _limits(monkeypatch, **values: int) -> None:
    for name, value in values.items():
        monkeypatch.setenv(name, str(value))
    reset_settings()


def _admin() -> TestClient:
    db.init_db()
    c = TestClient(create_app())
    assert c.post("/api/auth/setup", json=ADMIN).status_code == 201
    return c


def _second_user(admin: TestClient) -> TestClient:
    r = admin.post("/api/users", json={"email": "erin@example.com", "name": "Erin", "role": "estimator",
                                       "password": "erin's own passphrase"})
    assert r.status_code == 201
    from app.auth.models import User
    with db.new_session() as s:
        s.get(User, r.json()["user"]["id"]).must_change_password = False
        s.commit()
    c = TestClient(admin.app)
    assert c.post("/api/auth/login", json={"email": "erin@example.com", "password": "erin's own passphrase"}).status_code == 200
    return c


def _upload(c: TestClient, pid: str, size: int = 2048):
    data = b"%PDF-1.7\n" + os.urandom(size)
    return c.post(f"/api/projects/{pid}/documents", files={"file": ("set.pdf", io.BytesIO(data), "application/pdf")})


# ------------------------------------------------------------------------ request rate

def test_changes_per_minute_are_limited_per_account(monkeypatch):
    _limits(monkeypatch, API_WRITES_PER_MINUTE=3)
    admin = _admin()
    erin = _second_user(admin)  # adding her is one of the admin's three changes
    for i in range(2):
        assert admin.post("/api/projects", json={"name": f"Job {i}"}).status_code == 201
    r = admin.post("/api/projects", json={"name": "One too many"})
    assert r.status_code == 429 and "Too many requests from your account" in r.json()["detail"]
    assert 1 <= int(r.headers["Retry-After"]) <= 60
    assert admin.get("/api/projects").status_code == 200  # reading is counted separately
    # Another account has its own allowance; signing in was not counted.
    assert erin.post("/api/projects", json={"name": "Erin's"}).status_code == 201
    assert admin.post("/api/auth/password", json={"current_password": ADMIN["password"],
                                                  "new_password": "an even longer passphrase"}).status_code == 204


def test_default_write_limit_absorbs_a_bulk_undo(monkeypatch):
    """Undoing a bulk edit of a whole sheet sends one PATCH per item (frontend commands.ts); with
    the default limits 1000 of them inside one minute from one account all go through."""
    from app.config import get_settings

    assert get_settings().API_WRITES_PER_MINUTE >= 1000
    monkeypatch.setattr(quotas.time, "monotonic", lambda: 30.0)  # every request in the same minute
    admin = _admin()
    pid = admin.post("/api/projects", json={"name": "Clinic"}).json()["id"]
    codes = {admin.patch(f"/api/projects/{pid}", json={"name": f"Clinic {i}"}).status_code for i in range(1000)}
    assert codes == {200}
    assert admin.get(f"/api/projects/{pid}").json()["name"] == "Clinic 999"


def test_reads_per_minute_are_limited(monkeypatch):
    _limits(monkeypatch, API_READS_PER_MINUTE=5)
    admin = _admin()
    codes = [admin.get("/api/projects").status_code for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[5:] == [429, 429]
    assert admin.get("/api/auth/me").status_code == 200  # the sign-in endpoints stay reachable
    assert admin.get("/api/auth/status").status_code == 200
    assert admin.get("/api/health").status_code == 200


def test_rate_limits_off_and_without_accounts(monkeypatch):
    _limits(monkeypatch, API_READS_PER_MINUTE=0, API_WRITES_PER_MINUTE=0)
    admin = _admin()
    assert all(admin.get("/api/projects").status_code == 200 for _ in range(20))


def test_open_install_has_no_quotas(monkeypatch):
    _limits(monkeypatch, API_READS_PER_MINUTE=2, UPLOADS_PER_USER_PER_DAY=1)
    with TestClient(create_app()) as c:  # no account: single-user local install
        assert all(c.get("/api/projects").status_code == 200 for _ in range(5))
        pid = c.post("/api/projects", json={"name": "Local"}).json()["id"]
        assert _upload(c, pid).status_code == 201 and _upload(c, pid).status_code == 201


def test_minute_counter_window():
    counter = quotas.MinuteCounter(window_s=3600)
    assert [counter.hit("a", 2) for _ in range(2)] == [0.0, 0.0]
    assert counter.hit("a", 2) >= 1 and counter.hit("b", 2) == 0.0
    assert counter.hit("c", 0) == 0.0  # 0 = no limit


# ------------------------------------------------------------------------ uploads

def test_uploads_per_day_by_count(monkeypatch):
    _limits(monkeypatch, UPLOADS_PER_USER_PER_DAY=2)
    admin = _admin()
    pid = admin.post("/api/projects", json={"name": "Clinic"}).json()["id"]
    assert _upload(admin, pid).status_code == 201 and _upload(admin, pid).status_code == 201
    r = _upload(admin, pid)
    assert r.status_code == 429 and "2 files in the last 24 hours" in r.json()["detail"]
    assert r.headers["Retry-After"] == "3600"
    assert len(admin.get(f"/api/projects/{pid}/documents").json()) == 2
    assert _upload(_second_user(admin), pid).status_code == 201  # per account

    # A day later the old uploads no longer count.
    with db.new_session() as s:
        for event in s.scalars(select(AuditEvent).where(AuditEvent.action == "upload")):
            event.created_at = event.created_at - timedelta(hours=25)
        s.commit()
    assert _upload(admin, pid).status_code == 201


def test_uploads_per_day_by_size(monkeypatch):
    _limits(monkeypatch, UPLOAD_MB_PER_USER_PER_DAY=1)
    admin = _admin()
    pid = admin.post("/api/projects", json={"name": "Clinic"}).json()["id"]
    assert _upload(admin, pid, 600 * 1024).status_code == 201
    r = _upload(admin, pid, 600 * 1024)
    assert r.status_code == 429 and "MB uploaded in the last 24 hours" in r.json()["detail"]
    assert "this file is 1 MB" in r.json()["detail"]
    assert len(admin.get(f"/api/projects/{pid}/documents").json()) == 1
    assert _upload(admin, pid, 100 * 1024).status_code == 201  # a small one still fits


def test_settings_reject_negative_limits(monkeypatch):
    from pydantic import ValidationError

    from app.config import Settings

    for name in LIMITS:
        with pytest.raises(ValidationError):
            Settings(**{name: -1})
