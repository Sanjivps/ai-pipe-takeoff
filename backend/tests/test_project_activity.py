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
