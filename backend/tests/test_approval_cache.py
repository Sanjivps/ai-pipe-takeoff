"""The project list caches the "changed since approval" check and the takeoff figures
(fake pipeline): memory, a file per project, and a background warmer."""
from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import jobs
from app.main import create_app
from app.services import approval, takeoff_cache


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


class Builds(list):
    """Project ids of the full takeoff builds made for the cache, in order; ``by_warmer``
    those the background warmer made."""

    def __init__(self) -> None:
        super().__init__()
        self.by_warmer: list[str] = []

    def clear(self) -> None:
        super().clear()
        self.by_warmer.clear()


@pytest.fixture()
def builds(monkeypatch):
    """Counts full takeoff builds made for the approval check / project figures by requests
    and by the warmer (an analysis job's own count of its items is left out)."""
    calls = Builds()
    real = approval.default_takeoff

    def counting(session, project):
        thread = threading.current_thread().name
        if thread == takeoff_cache._WARMER_THREAD:
            calls.by_warmer.append(project.id)
        elif not thread.startswith("takeoff-job"):  # an analysis counts its own items: not the cache
            calls.append(project.id)
        return real(session, project)

    monkeypatch.setattr(approval, "default_takeoff", counting)
    return calls


def idle() -> None:
    """Wait for the warmer (an edit is rebuilt after a short debounce)."""
    time.sleep(takeoff_cache.DEBOUNCE_S + 0.05)
    assert takeoff_cache.wait_idle(30)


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

    idle()
    first = _listed(client)
    assert first[unapproved] is None
    assert first[a]["stale"] is False and first[b]["stale"] is False
    builds.clear()
    assert _listed(client) == first
    assert builds == [] and builds.by_warmer == []  # nothing changed: no takeoff rebuilt

    # A quantity change on A: only A is rebuilt (once, by the request or the warmer,
    # whichever comes first), and it is now stale.
    assert client.post(f"/api/sheets/{sid_a}/scale", json={"preset": '1/8" = 1\'-0"'}).status_code == 200
    builds.clear()
    after = _listed(client)
    idle()
    assert builds + builds.by_warmer == [a]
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


def test_expired_entries_are_served_and_rebuilt_in_the_background(client, builds, monkeypatch):
    """Past the TTL an entry whose data version is unchanged is still served (the list does
    not wait for a build) and the warmer rebuilds it once."""
    pid, _ = _approved_project(client, "A")
    idle()
    first = _listed(client)
    monkeypatch.setattr(takeoff_cache, "TTL_S", -1.0)
    builds.clear()
    assert _listed(client) == first
    assert builds == []  # not built on the request
    idle()
    assert builds.by_warmer[:1] == [pid]


def test_expired_entries_are_rebuilt_on_the_request_without_a_warmer(client, builds, monkeypatch):
    pid, _ = _approved_project(client, "A")
    _listed(client)
    takeoff_cache.stop()
    monkeypatch.setattr(takeoff_cache, "TTL_S", -1.0)
    builds.clear()
    _listed(client)
    assert builds == [pid]


def test_warmer_rebuilds_after_an_edit_and_after_an_analysis(client, builds):
    """The list after an edit or an analysis finds the takeoff ready: the warmer built it."""
    pid = client.post("/api/projects", json={"name": "A"}).json()["id"]
    builds.clear()
    job = wait_job(client, upload(client, pid, make_pdf(2)).json()["job"]["id"])
    assert job["status"] == "done"
    idle()
    assert builds == [] and builds.by_warmer == [pid]
    builds.clear()
    listed = {p["id"]: p["stats"] for p in client.get("/api/projects").json()}
    assert builds == [] and listed[pid]["measured_pipe_ft"] > 0

    sid = client.get(f"/api/projects/{pid}/sheets").json()[0]["id"]
    assert client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/8" = 1\'-0"'}).status_code == 200
    idle()
    assert builds == [] and builds.by_warmer == [pid]
    builds.clear()
    after = {p["id"]: p["stats"] for p in client.get("/api/projects").json()}
    assert builds == []
    assert after[pid]["measured_pipe_ft"] == client.get(f"/api/projects/{pid}/takeoff").json()["summary"]["total_pipe_ft"]
    assert after[pid]["measured_pipe_ft"] != listed[pid]["measured_pipe_ft"]


def test_edits_in_quick_succession_are_built_once(client, builds):
    pid = client.post("/api/projects", json={"name": "A"}).json()["id"]
    assert wait_job(client, upload(client, pid, make_pdf(2)).json()["job"]["id"])["status"] == "done"
    idle()
    sid = client.get(f"/api/projects/{pid}/sheets").json()[0]["id"]
    pipe = client.get(f"/api/sheets/{sid}").json()["pipes"][0]["id"]
    builds.clear()
    for note in ("one", "two", "three"):  # an item edit answers with the item: no takeoff on the request
        assert client.patch(f"/api/pipes/{pipe}", json={"notes": note}).status_code == 200
    idle()
    assert builds == [] and builds.by_warmer == [pid]


def test_a_restarted_server_starts_warm(data_dir, monkeypatch, builds):
    """Entries are kept next to the project's drawings: a new process reuses them while the
    data and the code are unchanged, and rebuilds (in the background) when the code changed."""
    standard_pipeline().install(monkeypatch)
    approval.clear_cache()
    with TestClient(create_app()) as c:
        pid = c.post("/api/projects", json={"name": "A"}).json()["id"]
        assert wait_job(c, upload(c, pid, make_pdf(2)).json()["job"]["id"])["status"] == "done"
        idle()
        before = {p["id"]: p["stats"] for p in c.get("/api/projects").json()}
    jobs.wait_all(10)
    jobs.shutdown(wait=True)
    assert (data_dir / "projects" / pid / takeoff_cache.FILE_NAME).is_file()

    # A new process, after downtime longer than the TTL (a deploy): the saved entry is still
    # current (same data, same code), so nothing is rebuilt at startup or on the first load.
    path = data_dir / "projects" / pid / takeoff_cache.FILE_NAME
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["built_at"] -= takeoff_cache.TTL_S + 3600
    path.write_text(json.dumps(saved), encoding="utf-8")
    takeoff_cache.clear(persisted=False)  # nothing in memory
    builds.clear()
    with TestClient(create_app()) as c:
        idle()
        again = {p["id"]: p["stats"] for p in c.get("/api/projects").json()}
        idle()
    assert builds == [] and builds.by_warmer == []
    assert again == before

    takeoff_cache.clear(persisted=False)
    monkeypatch.setattr(takeoff_cache, "code_version", lambda: "another build")
    with TestClient(create_app()) as c:
        idle()
        assert builds.by_warmer == [pid]  # prepared at startup
        builds.clear()
        assert {p["id"]: p["stats"] for p in c.get("/api/projects").json()} == before
        assert builds == []
    jobs.wait_all(10)
    jobs.shutdown(wait=True)
    approval.clear_cache()


def test_deleted_project_leaves_no_cache_file(client, data_dir):
    pid = client.post("/api/projects", json={"name": "A"}).json()["id"]
    assert wait_job(client, upload(client, pid, make_pdf(2)).json()["job"]["id"])["status"] == "done"
    idle()
    assert client.delete(f"/api/projects/{pid}").status_code == 204
    idle()
    assert not (data_dir / "projects" / pid).exists()


def test_list_measured_pipe_is_cached_for_every_project(client, builds):
    """Unapproved projects with sheets get their measured pipe from the takeoff too, built
    once and reused until the project changes; a project with no sheets costs nothing."""
    pid = client.post("/api/projects", json={"name": "Unapproved"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    empty = client.post("/api/projects", json={"name": "Empty"}).json()["id"]
    idle()
    assert builds + builds.by_warmer == [pid]
    builds.clear()
    listed = {p["id"]: p["stats"] for p in client.get("/api/projects").json()}
    assert builds == []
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
