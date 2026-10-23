"""A project's ``updated_at`` moves with its data (app.project_activity): an item edit, a
sheet marked reviewed, a scale, an approval. Reads never move it. The project header's
"Updated …" and the projects list (sorted by it) read this field."""
from __future__ import annotations

import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import db, jobs
from app.main import create_app
from app.models_audit import AuditEvent


@pytest.fixture(autouse=True)
def _no_spa(monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))


@pytest.fixture()
def client(data_dir, monkeypatch):
    standard_pipeline().install(monkeypatch)
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


def _updated(client, pid: str) -> datetime:
    return datetime.fromisoformat(client.get(f"/api/projects/{pid}").json()["updated_at"])


def test_project_updated_at_follows_its_activity(client):
    older = client.post("/api/projects", json={"name": "Older"}).json()["id"]
    pid = client.post("/api/projects", json={"name": "Northgate"}).json()["id"]
    created = _updated(client, pid)
    r = upload(client, pid, make_pdf(2))
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    after_upload = _updated(client, pid)
    assert after_upload > created  # documents, sheets and items arrived

    # reads leave it alone
    sheets = client.get(f"/api/projects/{pid}/sheets").json()
    detail = client.get(f"/api/sheets/{sheets[0]['id']}").json()
    client.get(f"/api/projects/{pid}/takeoff")
    client.get("/api/projects")
    assert _updated(client, pid) == after_upload

    client.patch(f"/api/projects/{older}", json={"notes": "touched"})  # the other one moves ahead
    last = _updated(client, older)

    def moved(step: str) -> None:
        nonlocal last
        now = _updated(client, pid)
        assert now > last, step
        listed = client.get("/api/projects").json()
        newest = max(listed, key=lambda p: p["updated_at"])
        assert newest["id"] == pid, step  # the list's "Updated" order puts it first
        last = now
        time.sleep(0.002)

    time.sleep(0.002)
    assert client.patch(f"/api/sheets/{sheets[0]['id']}", json={"reviewed": True}).status_code == 200
    moved("sheet marked reviewed")

    pipe = detail["pipes"][0]
    assert client.patch(f"/api/pipes/{pipe['id']}", json={"status": "verified"}).status_code == 200
    moved("pipe verified")

    assert client.post(f"/api/sheets/{sheets[0]['id']}/scale", json={"pts_per_ft": 24.0}).status_code == 200
    moved("scale set")

    assert client.post(f"/api/projects/{pid}/approve", json={}).status_code == 200
    moved("takeoff approved")


def test_history_without_a_project_touches_none(client):
    pid = client.post("/api/projects", json={"name": "Quiet"}).json()["id"]
    before = _updated(client, pid)
    with db.session_scope() as s:
        s.add(AuditEvent(project_id=None, actor_name="Admin", entity_type="user", action="create", summary="Added a user"))
    assert _updated(client, pid) == before


def test_commit_listener_hears_the_changed_projects(client, monkeypatch):
    """After a commit, the listener hears which projects changed (their data or their own
    row); reads and rolled-back changes report nothing."""
    from app import project_activity
    from app.models import Pipe, Project

    pid = client.post("/api/projects", json={"name": "Northgate"}).json()["id"]
    assert wait_job(client, upload(client, pid, make_pdf(2)).json()["job"]["id"])["status"] == "done"
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    sid = client.get(f"/api/projects/{pid}/sheets").json()[0]["id"]
    pipe = client.get(f"/api/sheets/{sid}").json()["pipes"][0]["id"]

    heard: list[set[str]] = []
    monkeypatch.setattr(project_activity, "_commit_listener", heard.append)

    client.get(f"/api/projects/{pid}/takeoff")
    client.get("/api/projects")
    assert heard == []
    client.patch(f"/api/pipes/{pipe}", json={"notes": "checked"})
    assert heard == [{pid}]
    heard.clear()
    client.put(f"/api/projects/{other}/settings",
               json={**client.get(f"/api/projects/{other}/settings").json(), "waste_factor_pct": 12})
    assert heard == [{other}]
    heard.clear()
    with db.new_session() as s:
        s.get(Pipe, pipe).notes = "not kept"
        s.get(Project, other).notes = "not kept"
        s.flush()
        s.rollback()
        s.commit()
    assert heard == []
