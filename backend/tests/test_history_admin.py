"""History of the Excel export template, manual takeoffs and user administration
(app/services/history_admin.py): one event per action, with who did it, and nothing secret."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import db, jobs
from app.auth import service
from app.auth.ratelimit import FailureWindow
from app.config import reset_settings
from app.main import create_app
from app.services import audit, history_admin

TEMPLATES = Path(__file__).resolve().parent / "fixtures" / "templates"
ADMIN = {"email": "ari@example.com", "name": "Ari Admin", "password": "correct horse battery"}
MANUAL_CSV = (
    'Description,Qty,Unit,Sheet\n'
    '"4"" SAN PVC DWV",10,LF,P1\n'
    '"2"" VENT",7,LF,P1\n'
    'WATER CLOSET WC-1,1,EA,P1\n'
).encode()


@pytest.fixture(autouse=True)
def _isolated(data_dir, monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    for name in ("AUTH_REQUIRED", "ADMIN_EMAIL", "ADMIN_PASSWORD", "SESSION_COOKIE_SECURE", "APP_PASSWORD"):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(service, "ip_failures", FailureWindow(service.IP_FAILURE_LIMIT, service.IP_FAILURE_WINDOW_S))
    monkeypatch.setattr(audit, "_install_wide_ok", {})
    reset_settings()
    db.reset_engine()
    service.reset_cache()
    standard_pipeline().install(monkeypatch)
    yield
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


@pytest.fixture()
def client():
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture()
def project(client) -> str:
    pid = client.post("/api/projects", json={"name": "Clinic"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    return pid


def _history(client, pid, types: str) -> list[dict]:
    r = client.get(f"/api/projects/{pid}/history", params={"entity_type": types})
    assert r.status_code == 200, r.text
    return r.json()


def _signed_in_admin(client) -> TestClient:
    r = client.post("/api/auth/setup", json=ADMIN)
    assert r.status_code == 201, r.text
    return client


# ------------------------------------------------------------------ Excel template

def test_template_upload_remap_and_remove_are_recorded(client, project):
    _signed_in_admin(client)
    data = (TEMPLATES / "acme_material_takeoff.xlsx").read_bytes()
    r = client.post(f"/api/projects/{project}/export-template",
                    files={"file": ("acme_material_takeoff.xlsx", data, "application/octet-stream")})
    assert r.status_code == 201, r.text
    cols = dict(r.json()["template"]["columns"])

    events = _history(client, project, "settings")
    assert len(events) == 1
    up = events[0]
    assert up["action"] == "upload" and up["entity_type"] == "settings" and up["actor_name"] == "Ari Admin"
    assert up["summary"].startswith("Uploaded the Excel export template “acme_material_takeoff.xlsx” (")
    assert f"{len(cols)} columns matched" in up["summary"]
    assert up["after"]["sheet"] == "Material Takeoff" and up["after"]["header_row"] == 7

    # Uploading again replaces it, and says so.
    client.post(f"/api/projects/{project}/export-template",
                files={"file": ("acme v2.xlsx", data, "application/octet-stream")})
    assert _history(client, project, "settings")[0]["summary"].startswith(
        "Replaced the Excel export template “acme_material_takeoff.xlsx” with “acme v2.xlsx”"
    )

    cols.pop("quantity")
    cols["quantity_with_waste"] = "E"
    r = client.put(f"/api/projects/{project}/export-template",
                   json={"columns": cols, "add_items_sheet": False, "categories": ["pipe", "fitting"]})
    assert r.status_code == 200, r.text
    remap = _history(client, project, "settings")[0]
    assert remap["action"] == "update"
    assert remap["summary"] == (
        "Changed the Excel export template: column matching changed "
        f"({len(cols)} columns matched), writes pipe and fittings, Items tab left out"
    )
    assert remap["before"]["add_items_sheet"] is True and remap["after"]["add_items_sheet"] is False
    assert remap["after"]["columns"]["quantity_with_waste"] == "E"

    # A remap that changes nothing adds nothing.
    n = len(_history(client, project, "settings"))
    assert client.put(f"/api/projects/{project}/export-template", json={"columns": cols}).status_code == 200
    assert len(_history(client, project, "settings")) == n

    assert client.delete(f"/api/projects/{project}/export-template").status_code == 204
    gone = _history(client, project, "settings")[0]
    assert gone["action"] == "delete" and gone["summary"] == "Removed the Excel export template “acme v2.xlsx”"
    # Refused requests record nothing.
    assert client.delete(f"/api/projects/{project}/export-template").status_code == 404
    bad = client.post(f"/api/projects/{project}/export-template", files={"file": ("x.xlsx", b"not a workbook")})
    assert bad.status_code == 422
    assert len(_history(client, project, "settings")) == n + 1


# ------------------------------------------------------------------ manual takeoffs

def test_manual_takeoff_import_edit_and_delete_are_recorded(client, project):
    r = client.post(f"/api/projects/{project}/benchmarks", files={"file": ("manual.csv", io.BytesIO(MANUAL_CSV))})
    assert r.status_code == 201, r.text
    bm = r.json()
    events = _history(client, project, "benchmark")
    assert [e["action"] for e in events] == ["upload"]
    assert events[0]["entity_id"] == bm["id"] and events[0]["actor_name"] == "Unknown user"
    assert events[0]["summary"] == f"Uploaded the manual takeoff “manual” (manual.csv): {bm['stats']['compared']} spreadsheet rows compared"
    # The Activity tab's "Files and analysis" filter asks for documents and manual takeoffs.
    assert [e["entity_type"] for e in _history(client, project, "document,benchmark")][0] == "benchmark"

    assert client.patch(f"/api/benchmarks/{bm['id']}", json={"name": "Erin's takeoff"}).status_code == 200
    assert _history(client, project, "benchmark")[0]["summary"] == "Renamed the manual takeoff “manual” to “Erin's takeoff”"

    settings = {**bm["settings"], "pipe_tolerance_pct": 8.0, "accept_total_lf_pct": 2.0}
    assert client.patch(f"/api/benchmarks/{bm['id']}", json={"settings": settings}).status_code == 200
    ev = _history(client, project, "benchmark")[0]
    assert ev["summary"] == "Changed the manual takeoff “Erin's takeoff”: tolerances changed, acceptance thresholds changed"
    assert ev["after"]["settings"] == {"accept_total_lf_pct": 2.0, "pipe_tolerance_pct": 8.0}

    mapping = bm["mapping"]
    mapping[0]["columns"].pop("quantity", None)
    r = client.patch(f"/api/benchmarks/{bm['id']}", json={"mapping": mapping})
    assert r.status_code == 200, r.text
    ev = _history(client, project, "benchmark")[0]
    assert ev["summary"].startswith("Changed the manual takeoff “Erin's takeoff”: column reading changed")
    assert client.patch(f"/api/benchmarks/{bm['id']}", json={"redetect": True}).status_code == 200
    assert "columns detected again" in _history(client, project, "benchmark")[0]["summary"]

    # Nothing changed: no event.
    n = len(_history(client, project, "benchmark"))
    assert client.patch(f"/api/benchmarks/{bm['id']}", json={"name": "Erin's takeoff"}).status_code == 200
    assert len(_history(client, project, "benchmark")) == n

    assert client.delete(f"/api/benchmarks/{bm['id']}").status_code == 204
    ev = _history(client, project, "benchmark")[0]
    assert ev["action"] == "delete" and ev["summary"] == "Deleted the manual takeoff “Erin's takeoff” (manual.csv)"

    # Housekeeping of the comparison isn't review effort.
    r = client.post(f"/api/projects/{project}/benchmarks", files={"file": ("manual.csv", io.BytesIO(MANUAL_CSV))})
    effort = client.get(f"/api/benchmarks/{r.json()['id']}/comparison").json()["correction"]
    assert not effort.get("events")


# ------------------------------------------------------------------ user accounts

def test_user_administration_is_recorded_for_admins(client):
    _signed_in_admin(client)
    r = client.post("/api/users", json={"email": "erin@example.com", "name": "Erin", "role": "viewer"})
    temp = r.json()["temporary_password"]
    uid = r.json()["user"]["id"]
    client.post("/api/users", json={"email": "sam@example.com", "name": "Sam", "role": "estimator",
                                    "password": "sam picked this"})
    client.patch(f"/api/users/{uid}", json={"role": "estimator"})
    client.patch(f"/api/users/{uid}", json={"name": "Erin Estimator"})
    client.patch(f"/api/users/{uid}", json={"reset_password": True})
    client.patch(f"/api/users/{uid}", json={"name": "Erin E", "role": "admin"})
    assert client.delete(f"/api/users/{uid}").status_code == 204
    assert client.delete(f"/api/users/{uid}").status_code == 204  # already deactivated: nothing new
    client.patch(f"/api/users/{uid}", json={"active": True})
    # Refused: no event.
    me = client.get("/api/auth/me").json()["id"]
    assert client.patch(f"/api/users/{me}", json={"role": "viewer"}).status_code == 403

    r = client.get("/api/users/history")
    assert r.status_code == 200, r.text
    events = r.json()
    assert [e["summary"] for e in events] == [
        "Reactivated Erin E's account",
        "Deactivated Erin E's account (signed out everywhere; kept for the history)",
        "Updated Erin Estimator's account: renamed to Erin E, role estimator → admin",
        "Reset Erin Estimator's password (signed out everywhere; a new password must be chosen at the next sign-in)",
        "Renamed Erin to Erin Estimator",
        "Changed Erin's role from view-only to estimator",
        "Added Sam (sam@example.com) as an estimator, with a password set by the admin",
        "Added Erin (erin@example.com) as a view-only user, with a temporary password",
        # the first-run page: the account and its first sign-in
        "Ari Admin signed in",
        "Ari Admin created the first admin account (ari@example.com) on the first-run page",
    ]
    assert {e["actor_name"] for e in events} == {"Ari Admin"}
    assert all(e["project_id"] is None and e["entity_type"] == "user" for e in events)
    assert [e["action"] for e in events[:2]] == ["reactivate", "deactivate"]
    # Passwords never reach the history.
    blob = json.dumps(events)
    assert temp not in blob and "sam picked this" not in blob and "password_hash" not in blob

    # Paging and limits.
    page = client.get("/api/users/history", params={"limit": 3}).json()
    rest = client.get("/api/users/history", params={"before": page[-1]["id"]}).json()
    assert [e["id"] for e in page + rest] == [e["id"] for e in events]
    assert client.get("/api/users/history", params={"limit": 0}).status_code == 422

    # Admins only; never in a project's activity.
    client.post("/api/users", json={"email": "est@example.com", "name": "Est", "role": "estimator",
                                    "password": "estimator pw 1"})
    with db.new_session() as s:
        from app.auth.models import User
        s.scalar(select(User).where(User.email == "est@example.com")).must_change_password = False
        s.commit()
    est = TestClient(client.app)
    assert est.post("/api/auth/login", json={"email": "est@example.com", "password": "estimator pw 1"}).status_code == 200
    assert est.get("/api/users/history").status_code == 403
    pid = est.post("/api/projects", json={"name": "P"}).json()["id"]
    assert all(e["entity_type"] != "user" for e in client.get(f"/api/projects/{pid}/history").json())


def _account_events(client, kind: str = "accounts") -> list[str]:
    r = client.get("/api/users/history", params={"kind": kind})
    assert r.status_code == 200, r.text
    return [e["summary"] for e in r.json()]


def test_first_admin_and_own_password_changes_are_recorded(client):
    _signed_in_admin(client)
    assert _account_events(client) == [
        "Ari Admin created the first admin account (ari@example.com) on the first-run page"]
    assert _account_events(client, "sign_ins") == ["Ari Admin signed in"]

    # Change password… (other devices are signed out)
    r = client.post("/api/auth/password", json={"current_password": ADMIN["password"],
                                                "new_password": "a brand new passphrase"})
    assert r.status_code == 204, r.text
    assert _account_events(client)[0] == "Ari Admin changed their password; other devices signed out"

    # a user on a temporary password chooses their own at the first sign-in
    temp = client.post("/api/users", json={"email": "erin@example.com", "name": "Erin",
                                           "role": "estimator"}).json()["temporary_password"]
    erin = TestClient(client.app)
    assert erin.post("/api/auth/login", json={"email": "erin@example.com", "password": temp}).status_code == 200
    r = erin.post("/api/auth/password", json={"current_password": temp, "new_password": "erin chose this one"})
    assert r.status_code == 204, r.text
    events = client.get("/api/users/history", params={"kind": "accounts"}).json()
    assert events[0]["summary"] == "Erin chose a new password" and events[0]["actor_name"] == "Erin"
    assert temp not in json.dumps(events) and "erin chose this one" not in json.dumps(events)


def test_server_side_account_changes_are_recorded(client, monkeypatch, capsys):
    from app.auth import cli

    monkeypatch.setenv("ADMIN_EMAIL", "ops@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "server set this password")
    reset_settings()
    user = service.bootstrap_admin_from_env()
    assert user is not None
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    reset_settings()
    assert cli.main(["reset-password", "ops@example.com"]) == 0
    assert cli.main(["create-admin", "second@example.com", "Second Admin", "--password", "another long passphrase"]) == 0
    with db.new_session() as s:
        from app.models_audit import AuditEvent

        rows = s.scalars(select(AuditEvent).where(AuditEvent.entity_type == "user").order_by(AuditEvent.id)).all()
        got = [(e.actor_name, e.summary) for e in rows]
    assert got == [
        ("Server (ADMIN_EMAIL)", "Created the first admin account for Administrator (ops@example.com) from "
                                 "ADMIN_EMAIL / ADMIN_PASSWORD in the server settings"),
        ("Server command line", "Reset Administrator's password (signed out everywhere; a new password must be "
                                "chosen at the next sign-in)"),
        ("Server command line", "Added Second Admin (second@example.com) as an admin, with a password set on the "
                                "server's command line"),
    ]


def test_old_database_without_nullable_project_skips_account_events(client, caplog):
    """A database made before account events existed keeps working: the admin's change goes
    through and only its history line is skipped (until the database is upgraded)."""
    _signed_in_admin(client)
    engine = db.get_engine()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        conn.execute(text("ALTER TABLE audit_events RENAME TO audit_events_new_schema"))
        cols = conn.execute(text("PRAGMA table_info(audit_events_new_schema)")).fetchall()
        ddl = ", ".join(
            f"{c[1]} {c[2]}" + (" NOT NULL" if c[1] == "project_id" or c[3] else "") + (" PRIMARY KEY" if c[5] else "")
            for c in cols
        )
        conn.execute(text(f"CREATE TABLE audit_events ({ddl})"))
        conn.execute(text("DROP TABLE audit_events_new_schema"))
    audit._install_wide_ok.clear()  # the first-run page's events read the new schema
    r = client.post("/api/users", json={"email": "old@example.com", "name": "Old", "role": "viewer"})
    assert r.status_code == 201, r.text
    assert any(u["email"] == "old@example.com" for u in client.get("/api/users").json())
    assert client.get("/api/users/history").json() == []
    assert "Account changes are not recorded" in caplog.text
    # Project events are unaffected.
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    assert client.get(f"/api/projects/{pid}/history").json()[0]["summary"] == 'Created the project "P"'


def test_new_databases_accept_install_wide_events(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    from app.models import Base
    import app.models_audit  # noqa: F401
    import app.models_benchmark  # noqa: F401
    import app.auth.models  # noqa: F401
    Base.metadata.create_all(engine)
    with engine.connect() as conn:
        cols = {r[1]: r for r in conn.execute(text("PRAGMA table_info(audit_events)"))}
    assert cols["project_id"][3] == 0  # notnull flag off


def test_helpers_never_raise():
    class Broken:
        @property
        def name(self):
            raise RuntimeError("boom")

    assert history_admin.record_benchmark_upload(None, Broken()) is None
    assert history_admin.record_user_create(None, Broken(), temporary=True) is None
    assert history_admin.record_template_update(None, "p", None, None) is None
