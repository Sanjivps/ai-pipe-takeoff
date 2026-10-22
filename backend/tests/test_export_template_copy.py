"""Reusing another project's Excel template (GET …/export-template/sources, POST …/copy).

A company uses one takeoff form; after uploading it on one project, the next project picks it
from the list instead of uploading it again (file and column mapping both carry over).
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api_helpers import standard_pipeline
from app import jobs
from app.main import create_app

TEMPLATES = Path(__file__).resolve().parent / "fixtures" / "templates"


@pytest.fixture()
def client(data_dir, monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))
    standard_pipeline().install(monkeypatch)
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


def _project(client, name: str) -> str:
    r = client.post("/api/projects", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _upload(client, pid: str, name: str) -> dict:
    r = client.post(f"/api/projects/{pid}/export-template",
                    files={"file": (name, (TEMPLATES / name).read_bytes(), "application/octet-stream")})
    assert r.status_code == 201, r.text
    return r.json()


def test_sources_list_other_projects_with_a_template(client):
    a, b, c = _project(client, "Northgate"), _project(client, "Harbor Point"), _project(client, "Lakeview")
    assert client.get(f"/api/projects/{b}/export-template/sources").json() == []
    _upload(client, a, "northwind_plumbing_estimate.xlsx")
    sources = client.get(f"/api/projects/{b}/export-template/sources").json()
    assert [(s["project_id"], s["project_name"], s["filename"]) for s in sources] == [
        (a, "Northgate", "northwind_plumbing_estimate.xlsx")]
    # A project never offers its own template, and projects without one aren't listed.
    assert client.get(f"/api/projects/{a}/export-template/sources").json() == []
    assert c not in {s["project_id"] for s in sources}


def test_copy_carries_the_file_and_the_mapping(client, data_dir):
    a, b = _project(client, "Northgate"), _project(client, "Harbor Point")
    source = _upload(client, a, "northwind_plumbing_estimate.xlsx")
    # an edited mapping on the source carries over too
    cols = dict(source["template"]["columns"])
    r = client.put(f"/api/projects/{a}/export-template", json={"add_items_sheet": False})
    assert r.status_code == 200, r.text

    r = client.post(f"/api/projects/{b}/export-template/copy", json={"source_project_id": a})
    assert r.status_code == 201, r.text
    info = r.json()
    assert info["template"]["filename"] == "northwind_plumbing_estimate.xlsx"
    assert info["template"]["columns"] == cols and info["template"]["add_items_sheet"] is False
    assert (data_dir / "projects" / b / "export_template.xlsx").read_bytes() == \
        (TEMPLATES / "northwind_plumbing_estimate.xlsx").read_bytes()
    assert client.get(f"/api/projects/{b}/settings").json()["export_template"]["sheet"] == info["template"]["sheet"]
    assert client.get(f"/api/projects/{b}/export.xlsx?template=1").status_code == 200

    # The copy is independent: removing it leaves the source's template in place.
    assert client.delete(f"/api/projects/{b}/export-template").status_code == 204
    assert client.get(f"/api/projects/{a}/export-template").status_code == 200

    history = client.get(f"/api/projects/{b}/history", params={"entity_type": "settings"}).json()
    events = history["events"] if isinstance(history, dict) else history
    assert any("from “Northgate”" in e["summary"] for e in events)


def test_copy_replaces_this_projects_template(client):
    a, b = _project(client, "Northgate"), _project(client, "Harbor Point")
    _upload(client, a, "northwind_plumbing_estimate.xlsx")
    _upload(client, b, "acme_material_takeoff.xlsx")
    r = client.post(f"/api/projects/{b}/export-template/copy", json={"source_project_id": a})
    assert r.status_code == 201, r.text
    assert client.get(f"/api/projects/{b}/export-template").json()["template"]["filename"] == \
        "northwind_plumbing_estimate.xlsx"


def test_copy_needs_a_source_with_a_template(client):
    a, b = _project(client, "Northgate"), _project(client, "Harbor Point")
    r = client.post(f"/api/projects/{b}/export-template/copy", json={"source_project_id": a})
    assert r.status_code == 404 and "has no Excel template" in r.json()["detail"]
    assert client.post(f"/api/projects/{b}/export-template/copy",
                       json={"source_project_id": "missing"}).status_code == 404
    _upload(client, a, "northwind_plumbing_estimate.xlsx")
    own = client.post(f"/api/projects/{a}/export-template/copy", json={"source_project_id": a})
    assert own.status_code == 422
    assert own.json()["detail"] == "That’s this project’s own template. Pick a template from another project."
    assert client.get(f"/api/projects/{b}/export-template").status_code == 404
