"""The sheet detail sends each pipe with the material the takeoff orders for it (the viewer's
inspector shows it): the estimator's own, a label's or specification's, else the project
default by name. The raw label stays in ``material_label``."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api_helpers import FakePipeline, make_pdf, standard_pipeline, upload, wait_job
from app import jobs
from app.main import create_app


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


def test_sheet_detail_gives_every_pipe_the_takeoff_material(client):
    pid = client.post("/api/projects", json={"name": "Materials"}).json()["id"]
    r = upload(client, pid, make_pdf(1))
    assert r.status_code == 201, r.text
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    sid = client.get(f"/api/projects/{pid}/sheets").json()[0]["id"]
    drawn = client.post(f"/api/sheets/{sid}/pipes",
                        json={"points": [[100, 500], [100, 680]], "system": "SAN", "size_in": 4}).json()
    typed = client.post(f"/api/sheets/{sid}/pipes",
                        json={"points": [[300, 500], [300, 680]], "system": "CW", "size_in": 1,
                              "material": "Copper Type K"}).json()
    pipes = {p["id"]: p for p in client.get(f"/api/sheets/{sid}").json()["pipes"]}
    # No label or specification here: the project default, by name.
    assert pipes[drawn["id"]]["material_source"] == "Default catalog"
    assert pipes[drawn["id"]]["material"]
    # The estimator's material is kept as is.
    assert pipes[typed["id"]]["material"] == "Copper Type K"
    assert pipes[typed["id"]]["material_source"] == "Estimator"
    # Every pipe with a known system gets one.
    assert all(p["material"] for p in pipes.values() if p["system"] != "UNKNOWN")
