"""Orchestrator regressions (fake detectors from tests/api_helpers.py; the real pipeline is in test_e2e)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api_helpers import FakePipeline, make_pdf, standard_pipeline, upload, wait_job
from app import jobs
from app.main import create_app

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")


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


def _plan_sheet(client) -> str:
    pid = client.post("/api/projects", json={"name": "Orchestrator"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert r.status_code == 201, r.text
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    return client.get(f"/api/projects/{pid}/sheets").json()[0]["id"]


def _counts_phrase(detail: dict) -> str:
    def plural(n: int, word: str) -> str:
        return f"{n} {word}" if n == 1 else f"{n} {word}s"

    return (f"{plural(len(detail['pipes']), 'pipe run')}, {plural(len(detail['fittings']), 'fitting')}, "
            f"{plural(len(detail['fixtures']), 'fixture')}")


@pytest.mark.parametrize("keep_reviewed", [False, True])
def test_reanalyze_message_reports_the_sheets_real_counts(client, keep_reviewed):
    """The job message (shown in the success toast) must count the new detections too,
    not only the kept reviewed rows (sessions run with autoflush=False)."""
    sid = _plan_sheet(client)
    detail = client.get(f"/api/sheets/{sid}").json()
    client.patch(f"/api/pipes/{detail['pipes'][0]['id']}", json={"status": "verified"})
    client.post(f"/api/sheets/{sid}/pipes", json={"points": [[50, 700], [150, 700]], "system": "GAS"})

    job = wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={"keep_reviewed": keep_reviewed}).json()["id"])
    assert job["status"] == "done", job
    after = client.get(f"/api/sheets/{sid}").json()
    assert len(after["pipes"]) >= 3 and len(after["fittings"]) == 2 and len(after["fixtures"]) == 1
    assert job["message"] == f"Re-analyzed P1.0: {_counts_phrase(after)}"
