"""Count-by-example as a background job (fake pipeline)."""
from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from api_helpers import FakePipeline, make_pdf, standard_pipeline, upload, wait_job
from app import jobs
from app.main import create_app
from app.services import audit
from app.services import find_similar as service


@pytest.fixture(autouse=True)
def _no_spa(monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))


@pytest.fixture()
def pipeline(monkeypatch) -> FakePipeline:
    fp = standard_pipeline()
    fp.install(monkeypatch)
    return fp


@pytest.fixture()
def client(data_dir, pipeline):
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


@pytest.fixture()
def analyzed(client):
    pid = client.post("/api/projects", json={"name": "Redwood Clinic"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    sheets = client.get(f"/api/projects/{pid}/sheets").json()
    return {"pid": pid, "plan": sheets[0], "raster": sheets[1]}


def _finish(client, job_id: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        body = client.get(f"/api/jobs/{job_id}/find-similar").json()
        if body["job"]["status"] in ("done", "error"):
            return body
        assert time.monotonic() < deadline, body
        time.sleep(0.02)


def _two_sheet_matches(page, bbox, target):
    return [bbox] if target is None else [(100, 100, 110, 110), (200, 100, 210, 110)]


def test_project_scope_runs_as_a_job(client, analyzed, pipeline):
    sid, rid, pid = analyzed["plan"]["id"], analyzed["raster"]["id"], analyzed["pid"]
    pipeline.similar = _two_sheet_matches
    r = client.post(f"/api/sheets/{sid}/fixtures/find-similar/jobs",
                    json={"bbox": [700, 700, 712, 712], "type": "floor_drain", "scope": "project"})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["kind"] == "find_similar" and job["sheet_id"] == sid and job["project_id"] == pid
    body = _finish(client, job["id"])
    assert body["job"]["status"] == "done" and body["job"]["progress"] == 1.0
    assert body["job"]["message"] == "Found 3 matches on 2 sheets"
    res = body["result"]
    assert res["matched_sheets"] == 2 and len(res["created"]) == 3
    assert {f["sheet_id"] for f in res["created"]} == {sid, rid}
    # the fixtures exist, and one history event covers them
    assert sum(f["type"] == "floor_drain" for f in client.get(f"/api/sheets/{rid}").json()["fixtures"]) == 2
    ev = client.get(f"/api/projects/{pid}/history", params={"limit": 1}).json()[0]
    assert ev["action"] == "find_similar" and "across 2 sheets" in ev["summary"]
    # the job is not part of the project's analysis strip, but it is in the full job list
    assert client.get(f"/api/projects/{pid}/jobs", params={"active": True}).json() == []
    assert any(j["id"] == job["id"] for j in client.get(f"/api/projects/{pid}/jobs").json())
    # plain job endpoint works too
    assert client.get(f"/api/jobs/{job['id']}").json()["kind"] == "find_similar"


def test_same_result_as_the_synchronous_endpoint(client, analyzed, pipeline):
    sid = analyzed["plan"]["id"]
    pipeline.similar = _two_sheet_matches
    req = {"bbox": [700, 700, 712, 712], "type": "floor_drain", "scope": "project"}
    background = _finish(client, client.post(f"/api/sheets/{sid}/fixtures/find-similar/jobs", json=req).json()["id"])
    again = client.post(f"/api/sheets/{sid}/fixtures/find-similar", json=req).json()
    assert background["result"]["created"] and again == {"created": [], "matched_sheets": 0, "already_counted": 3}


def test_bad_requests_are_refused_before_queueing(client, analyzed):
    sid, pid = analyzed["plan"]["id"], analyzed["pid"]
    url = f"/api/sheets/{sid}/fixtures/find-similar/jobs"
    assert client.post(url, json={"bbox": [1, 1, 5, 5], "type": "spaceship"}).status_code == 422
    assert client.post(url, json={"bbox": [1, 1, 5, 5], "type": "cleanout", "threshold": 0}).status_code == 422
    assert client.post("/api/sheets/nope/fixtures/find-similar/jobs",
                       json={"bbox": [1, 1, 5, 5], "type": "cleanout"}).status_code == 404
    assert client.get(f"/api/projects/{pid}/jobs").json()[0]["kind"] == "analyze_document"


def test_one_job_per_project_at_a_time(client, analyzed, pipeline):
    sid = analyzed["plan"]["id"]
    gate = threading.Event()

    def slow(page, bbox, target):
        gate.wait(10)
        return []

    pipeline.similar = slow
    url = f"/api/sheets/{sid}/fixtures/find-similar/jobs"
    req = {"bbox": [1, 1, 5, 5], "type": "cleanout", "scope": "project"}
    first = client.post(url, json=req)
    assert first.status_code == 202
    second = client.post(url, json=req)
    assert second.status_code == 409 and second.json()["detail"] == service.BUSY_MESSAGE
    running = client.get(f"/api/jobs/{first.json()['id']}/find-similar").json()
    assert running["result"] is None
    gate.set()
    done = _finish(client, first.json()["id"])
    assert done["job"]["message"] == "No matches found" and done["result"]["created"] == []
    assert client.post(url, json=req).status_code == 202


def test_failure_is_reported_on_the_job(client, analyzed, monkeypatch):
    sid = analyzed["plan"]["id"]

    def explode(*a, **kw):
        raise ValueError("the matcher broke")

    monkeypatch.setattr(service.fixtures, "find_similar", explode)
    job = client.post(f"/api/sheets/{sid}/fixtures/find-similar/jobs",
                      json={"bbox": [1, 1, 5, 5], "type": "cleanout"}).json()
    body = _finish(client, job["id"])
    assert body["job"]["status"] == "error" and body["job"]["error"] == "The matcher broke."
    assert body["result"] is None


def test_history_names_the_person_who_asked(client, analyzed, pipeline, monkeypatch):
    sid, pid = analyzed["plan"]["id"], analyzed["pid"]

    class User:
        id, name, email, role = "u-1", "Dana Estimator", "dana@example.com", "estimator"

    monkeypatch.setattr(audit, "request_user", lambda request: User())
    pipeline.similar = _two_sheet_matches
    job = client.post(f"/api/sheets/{sid}/fixtures/find-similar/jobs",
                      json={"bbox": [700, 700, 712, 712], "type": "floor_drain", "scope": "project"}).json()
    _finish(client, job["id"])
    ev = client.get(f"/api/projects/{pid}/history", params={"limit": 1}).json()[0]
    assert ev["action"] == "find_similar" and ev["actor_name"] == "Dana Estimator"


def test_other_job_kinds_are_not_find_similar_jobs(client, analyzed):
    analysis_job = client.get(f"/api/projects/{analyzed['pid']}/jobs").json()[0]
    assert client.get(f"/api/jobs/{analysis_job['id']}/find-similar").status_code == 404
    assert client.get("/api/jobs/missing/find-similar").status_code == 404


def test_parallel_search_matches_sequential(client, analyzed, pipeline, monkeypatch):
    sid = analyzed["plan"]["id"]
    pipeline.similar = _two_sheet_matches
    req = {"bbox": [700, 700, 712, 712], "scope": "project"}
    monkeypatch.setattr(service, "PROJECT_SEARCH_WORKERS", 1)
    one = client.post(f"/api/sheets/{sid}/fixtures/find-similar", json={**req, "type": "floor_drain"}).json()
    monkeypatch.setattr(service, "PROJECT_SEARCH_WORKERS", 4)
    many = client.post(f"/api/sheets/{sid}/fixtures/find-similar", json={**req, "type": "cleanout"}).json()
    strip = lambda r: [(f["sheet_id"], tuple(f["bbox"])) for f in r["created"]]  # noqa: E731
    assert strip(one) == strip(many) and len(strip(one)) == 3  # same matches, same order
    assert one["matched_sheets"] == many["matched_sheets"] == 2
