"""The project list caches the "changed since approval" check (fake pipeline)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import jobs
from app.main import create_app
from app.services import approval


@pytest.fixture(autouse=True)
def _no_spa(monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))


@pytest.fixture()
def client(data_dir, monkeypatch):
    standard_pipeline().install(monkeypatch)
    approval.clear_cache()
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)
    approval.clear_cache()


@pytest.fixture()
def builds(monkeypatch):
    """Counts full takeoff builds made for the approval check."""
    calls: list[str] = []
    real = approval.default_takeoff

    def counting(session, project):
        calls.append(project.id)
        return real(session, project)

    monkeypatch.setattr(approval, "default_takeoff", counting)
    return calls


def _approved_project(client, name: str) -> tuple[str, str]:
    pid = client.post("/api/projects", json={"name": name}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    assert client.post(f"/api/projects/{pid}/approve", json={}).status_code == 200
    sid = client.get(f"/api/projects/{pid}/sheets").json()[0]["id"]
    return pid, sid


def _listed(client) -> dict[str, dict]:
    r = client.get("/api/projects")
    assert r.status_code == 200, r.text
    return {p["id"]: p["approval"] for p in r.json()}


def test_list_reuses_the_hash_until_something_changes(client, builds):
    a, sid_a = _approved_project(client, "A")
    b, _ = _approved_project(client, "B")
    unapproved = client.post("/api/projects", json={"name": "C"}).json()["id"]

    first = _listed(client)
    assert first[unapproved] is None
    assert first[a]["stale"] is False and first[b]["stale"] is False
    builds.clear()
    assert _listed(client) == first
    assert builds == []  # nothing changed: no takeoff rebuilt

    # A quantity change on A: only A is rebuilt, and it is now stale.
    assert client.post(f"/api/sheets/{sid_a}/scale", json={"preset": '1/8" = 1\'-0"'}).status_code == 200
    builds.clear()
    after = _listed(client)
    assert builds == [a]
    assert after[a]["stale"] is True and after[b]["stale"] is False
    builds.clear()
    assert _listed(client) == after and builds == []

    # Re-approving makes it current again.
    client.post(f"/api/projects/{a}/approve", json={})
    assert _listed(client)[a]["stale"] is False


def test_settings_change_and_withdraw_are_seen(client, builds):
    pid, _ = _approved_project(client, "A")
    assert _listed(client)[pid]["stale"] is False
    settings = client.get(f"/api/projects/{pid}/settings").json()
    client.put(f"/api/projects/{pid}/settings", json={**settings, "waste_factor_pct": 25})
    assert _listed(client)[pid]["stale"] is True
    assert client.delete(f"/api/projects/{pid}/approve").status_code == 204
    assert _listed(client)[pid] is None


def test_takeoff_endpoint_primes_the_cache(client, builds):
    pid, _ = _approved_project(client, "A")
    client.get(f"/api/projects/{pid}/takeoff")
    builds.clear()
    assert _listed(client)[pid]["stale"] is False
    assert builds == []


def test_cache_entries_expire(client, builds, monkeypatch):
    pid, _ = _approved_project(client, "A")
    _listed(client)
    monkeypatch.setattr(approval, "_HASH_TTL_S", -1.0)
    builds.clear()
    _listed(client)
    assert builds == [pid]


def test_list_measured_pipe_is_cached_for_every_project(client, builds):
    """Unapproved projects with sheets get their measured pipe from the takeoff too, built
    once and reused until the project changes; a project with no sheets costs nothing."""
    pid = client.post("/api/projects", json={"name": "Unapproved"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    empty = client.post("/api/projects", json={"name": "Empty"}).json()["id"]
    builds.clear()
    listed = {p["id"]: p["stats"] for p in client.get("/api/projects").json()}
    assert builds == [pid]
    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    assert listed[pid]["measured_pipe_ft"] == takeoff["summary"]["total_pipe_ft"]
    assert listed[pid]["items_to_review"] == takeoff["summary"]["items_to_review"]
    assert listed[empty]["measured_pipe_ft"] == 0 and listed[empty]["vertical_pipe_ft"] == 0
    assert listed[empty]["items_to_review"] == 0
    builds.clear()
    client.get("/api/projects")
    client.get(f"/api/projects/{pid}")
    assert builds == []


def test_analyzing_follows_the_job_table(client):
    from app.db import new_session
    from app.models import Job

    pid = client.post("/api/projects", json={"name": "Queued"}).json()["id"]
    assert client.get(f"/api/projects/{pid}").json()["stats"]["analyzing"] is False
    with new_session() as s:
        job = Job(project_id=pid, kind="analyze_document", status="queued")
        s.add(job)
        s.commit()
        job_id = job.id
    assert client.get(f"/api/projects/{pid}").json()["stats"]["analyzing"] is True
    assert next(p for p in client.get("/api/projects").json() if p["id"] == pid)["stats"]["analyzing"] is True
    with new_session() as s:
        s.get(Job, job_id).status = "done"
        s.commit()
    assert client.get(f"/api/projects/{pid}").json()["stats"]["analyzing"] is False
