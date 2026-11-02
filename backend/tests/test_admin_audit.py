"""Deleting a project is for admins, and leaves an install-wide history event that outlives the
project; sign-ins, sign-outs, failed sign-ins and lockouts are recorded too (app/api/projects.py,
app/api/auth.py, app/services/history_admin.py)."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import db, jobs
from app.api.projects import DELETE_ADMINS_ONLY
from app.auth import service
from app.auth.models import User
from app.auth.ratelimit import FailureWindow
from app.config import reset_settings
from app.main import create_app
from app.models_audit import AuditEvent

ADMIN = {"email": "ari@example.com", "name": "Ari Admin", "password": "correct horse battery"}
EST = {"email": "est@example.com", "name": "Esme Estimator", "password": "estimator pw 1"}
VIEWER = {"email": "vic@example.com", "name": "Vic Viewer", "password": "viewer pw 123"}


@pytest.fixture(autouse=True)
def _isolated(data_dir, monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    for name in ("AUTH_REQUIRED", "ADMIN_EMAIL", "ADMIN_PASSWORD", "SESSION_COOKIE_SECURE", "APP_PASSWORD"):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(service, "ip_failures", FailureWindow(service.IP_FAILURE_LIMIT, service.IP_FAILURE_WINDOW_S))
    monkeypatch.setattr(service, "unknown_email_failures", FailureWindow(5, 15 * 60))
    reset_settings()
    db.reset_engine()
    service.reset_cache()
    standard_pipeline().install(monkeypatch)
    yield
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


@pytest.fixture()
def admin():
    with TestClient(create_app()) as c:
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 201
        yield c


def _account(admin: TestClient, who: dict, role: str) -> TestClient:
    assert admin.post("/api/users", json={**who, "role": role}).status_code == 201
    with db.new_session() as s:
        s.scalar(select(User).where(User.email == who["email"])).must_change_password = False
        s.commit()
    c = TestClient(admin.app)
    assert c.post("/api/auth/login", json={"email": who["email"], "password": who["password"]}).status_code == 200
    return c


def _install_history(admin: TestClient, kind: str | None = None) -> list[dict]:
    r = admin.get("/api/users/history", params={"kind": kind} if kind else {})
    assert r.status_code == 200, r.text
    return r.json()


def _project_with_drawings(client: TestClient, name: str = "Clinic") -> str:
    pid = client.post("/api/projects", json={"name": name, "client": "Redwood"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    client.post(f"/api/projects/{pid}/benchmarks", files={"file": ("m.csv", b"Description,Qty,Unit\nWC,1,EA\n")})
    return pid


# ------------------------------------------------------------------ project deletion

def test_estimators_and_viewers_cannot_delete_projects(admin):
    est = _account(admin, EST, "estimator")
    viewer = _account(admin, VIEWER, "viewer")
    pid = est.post("/api/projects", json={"name": "Clinic"}).json()["id"]
    r = est.delete(f"/api/projects/{pid}")
    assert r.status_code == 403 and r.json()["detail"] == DELETE_ADMINS_ONLY
    assert viewer.delete(f"/api/projects/{pid}").status_code == 403
    assert TestClient(admin.app).delete(f"/api/projects/{pid}").status_code == 401  # signed out
    # Nothing was deleted and nothing recorded.
    assert est.get(f"/api/projects/{pid}").status_code == 200
    assert _install_history(admin, "projects") == []
    # Estimators keep every other project change.
    assert est.patch(f"/api/projects/{pid}", json={"name": "Clinic B"}).status_code == 200


def test_admin_deletion_is_recorded_and_outlives_the_project(admin):
    est = _account(admin, EST, "estimator")
    pid = _project_with_drawings(est)
    with db.new_session() as s:
        assert s.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.project_id == pid)) > 0

    assert admin.delete(f"/api/projects/{pid}").status_code == 204
    assert admin.get(f"/api/projects/{pid}").status_code == 404
    with db.new_session() as s:  # the project's own history went with it ...
        assert s.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.project_id == pid)) == 0

    events = _install_history(admin, "projects")  # ... the deletion event did not
    assert len(events) == 1
    e = events[0]
    assert e["entity_type"] == "project" and e["action"] == "delete" and e["entity_id"] == pid
    assert e["project_id"] is None and e["actor_name"] == "Ari Admin"
    assert e["summary"].startswith("Deleted the project “Clinic” (client “Redwood”) with 1 drawing set, 2 sheets")
    assert "1 manual takeoff" in e["summary"]
    before = e["before"]
    assert before["name"] == "Clinic" and before["client"] == "Redwood" and before["created_at"]
    assert before["drawing_sets"] == 1 and before["sheets"] == 2 and before["manual_takeoffs"] == 1
    assert before["pipes"] > 0 and before["history_events"] > 0
    # Listed with everything install-wide, never in a project's activity.
    assert e["id"] in [x["id"] for x in _install_history(admin)]
    assert _install_history(admin, "accounts")[0]["entity_type"] == "user"
    other = admin.post("/api/projects", json={"name": "Other"}).json()["id"]
    assert all(x["action"] != "delete" for x in admin.get(f"/api/projects/{other}/history").json())


def test_empty_project_deletion_reads_well(admin):
    pid = admin.post("/api/projects", json={"name": "Scratch"}).json()["id"]
    assert admin.delete(f"/api/projects/{pid}").status_code == 204
    assert _install_history(admin, "projects")[0]["summary"] == "Deleted the project “Scratch” (it was empty)"


def test_install_without_accounts_can_still_delete():
    """Single-user install (no accounts): the one person using it may delete projects."""
    with TestClient(create_app()) as c:
        pid = c.post("/api/projects", json={"name": "Solo"}).json()["id"]
        assert c.delete(f"/api/projects/{pid}").status_code == 204
    with db.new_session() as s:
        e = s.scalar(select(AuditEvent).where(AuditEvent.entity_type == "project", AuditEvent.action == "delete"))
        assert e.project_id is None and e.actor_name == "Unknown user"


def test_unknown_history_kind_is_refused(admin):
    assert admin.get("/api/users/history", params={"kind": "nope"}).status_code == 422


# ------------------------------------------------------------------ sign-in activity

def test_sign_ins_sign_outs_failures_and_lockouts_are_recorded(admin):
    est = _account(admin, EST, "estimator")  # one successful sign-in
    assert est.post("/api/auth/logout").status_code == 204
    anon = TestClient(admin.app, headers={"User-Agent": "pytest-browser"})
    for _ in range(4):
        assert anon.post("/api/auth/login", json={"email": EST["email"], "password": "wrong!!!"}).status_code == 401
    assert anon.post("/api/auth/login", json={"email": EST["email"], "password": "wrong!!!"}).status_code == 429
    # Refused while locked, and unknown emails: not recorded (no flooding).
    assert anon.post("/api/auth/login", json={"email": EST["email"], "password": EST["password"]}).status_code == 429
    assert anon.post("/api/auth/login", json={"email": "ghost@example.com", "password": "whatever1"}).status_code == 401

    events = _install_history(admin, "sign_ins")
    # (the last: the admin's own first sign-in, on the first-run page)
    assert [e["action"] for e in events] == ["lock"] + ["sign_in_failed"] * 4 + ["sign_out", "sign_in", "sign_in"]
    assert events[0]["summary"] == "Locked Esme Estimator's account for 15 minutes after repeated failed sign-ins"
    assert events[1]["summary"] == "Failed sign-in to Esme Estimator's account (wrong password)"
    assert events[1]["after"]["user_agent"] == "pytest-browser" and events[1]["after"]["ip"]
    assert events[1]["actor_name"] == "Unknown user"
    assert events[-3]["summary"] == "Esme Estimator signed out" and events[-3]["actor_name"] == "Esme Estimator"
    assert events[-2]["summary"] == "Esme Estimator signed in"
    assert all(e["entity_type"] == "user" and e["project_id"] is None for e in events)
    # Passwords never reach the history; account changes are listed apart.
    blob = json.dumps(_install_history(admin))
    assert "wrong!!!" not in blob and EST["password"] not in blob and "ghost@example.com" not in blob
    assert all(e["action"] not in ("sign_in", "lock") for e in _install_history(admin, "accounts"))


def test_deactivated_account_sign_in_is_recorded(admin):
    _account(admin, EST, "estimator")
    uid = next(u["id"] for u in admin.get("/api/users").json() if u["email"] == EST["email"])
    assert admin.delete(f"/api/users/{uid}").status_code == 204
    anon = TestClient(admin.app)
    assert anon.post("/api/auth/login", json={"email": EST["email"], "password": EST["password"]}).status_code == 401
    e = _install_history(admin, "sign_ins")[0]
    assert e["summary"] == "Failed sign-in to Esme Estimator's account (the account is deactivated)"
    assert e["after"]["reason"] == "deactivated"


def test_repeated_sign_ins_to_a_deactivated_account_do_not_pad_the_activity(admin):
    """The right password of a deactivated account never locks it: one line per 15 minutes."""
    from datetime import timedelta

    _account(admin, EST, "estimator")
    uid = next(u["id"] for u in admin.get("/api/users").json() if u["email"] == EST["email"])
    assert admin.delete(f"/api/users/{uid}").status_code == 204
    anon = TestClient(admin.app)

    def failures() -> list[dict]:
        return [e for e in _install_history(admin, "sign_ins") if e["action"] == "sign_in_failed"]

    for _ in range(6):
        assert anon.post("/api/auth/login", json={"email": EST["email"], "password": EST["password"]}).status_code == 401
    assert len(failures()) == 1
    # A wrong password is still recorded each time (it counts toward the lockout).
    assert anon.post("/api/auth/login", json={"email": EST["email"], "password": "wrong!!!"}).status_code == 401
    assert [e["after"]["reason"] for e in failures()] == ["wrong_password", "deactivated"]
    # After the quiet period the next try is recorded again.
    with db.new_session() as s:
        for ev in s.scalars(select(AuditEvent).where(AuditEvent.action == "sign_in_failed")):
            ev.created_at = ev.created_at - timedelta(minutes=16)
        s.commit()
    assert anon.post("/api/auth/login", json={"email": EST["email"], "password": EST["password"]}).status_code == 401
    assert [e["after"]["reason"] for e in failures()] == ["deactivated", "wrong_password", "deactivated"]
