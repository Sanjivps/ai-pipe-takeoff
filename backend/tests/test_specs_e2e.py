"""Materials, specifications, notes and schedule cross-checks through the HTTP API on the
extended synthetic set (``set_extended``): scored against its ground truth.
"""
from __future__ import annotations

import pytest
from e2e_helpers import run_document
from fastapi.testclient import TestClient
from pipe_helpers import GENERATED, load_truth
from specs_truth import score_materials, score_notes, score_rules, score_schedule, score_sections

from app import jobs
from app.main import create_app

pytestmark = [
    pytest.mark.filterwarnings("ignore::ResourceWarning"),
    pytest.mark.skipif(not (GENERATED / "set_extended.pdf").is_file(), reason="set_extended not generated"),
]


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data = tmp_path_factory.mktemp("specs-e2e")
    env = {"DATA_DIR": str(data), "DATABASE_URL": f"sqlite:///{data}/app.db", "LLM_DISABLED": "1",
           "ANTHROPIC_API_KEY": "", "FRONTEND_DIST": str(data / "no-dist")}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in env.items():
            mp.setenv(k, v)
        with TestClient(create_app()) as c:
            yield c
        jobs.wait_all(30)
        jobs.shutdown(wait=True)


@pytest.fixture(scope="module")
def run(client):
    return run_document(client, GENERATED / "set_extended.pdf", "set_extended specs")


@pytest.fixture(scope="module")
def truth():
    return load_truth("set_extended")


@pytest.fixture(scope="module")
def notes(client, run):
    return {s["id"]: client.get(f"/api/sheets/{s['id']}/notes").json() for s in run.sheets}


@pytest.fixture(scope="module")
def rules(client, run):
    r = client.get(f"/api/projects/{run.project_id}/material-rules")
    assert r.status_code == 200, r.text
    return r.json()


def test_spec_rules_match_the_truth(rules, truth):
    s = score_rules(truth, rules["rules"])
    assert s["recall"] == 1.0 and s["precision"] == 1.0, s
    assert all(r["source"]["sheet_number"] == "P3.0" and r["source"]["text"] for r in rules["rules"])
    assert rules["unstructured"] == []


def test_spec_sections_are_indexed(rules, truth):
    s = score_sections(truth, rules["sections"])
    assert s["sections_found"] == s["sections"] == 7, s
    assert s["paragraphs_exact"] == s["paragraphs"], s


def test_takeoff_materials_follow_labels_and_specs(run, truth):
    s = score_materials(truth, run)
    # every counted pipe gets the truth material (label > spec by location > default)
    assert s["material_acc_counted"] >= 0.99, s
    assert s["material_acc"] >= 0.85, s  # the rest is pipe the takeoff does not count
    pipe_lines = [ln for ln in run.takeoff["lines"] if ln["category"] == "pipe"]
    names = {ln["material"] for ln in pipe_lines}
    assert "Cast Iron No-Hub (CISPI 301)" in names and "PVC DWV Sch 40" in names
    assert "Copper Type L (ASTM B88)" in names


def test_notes_and_keyed_markers(notes, run, truth):
    s = score_notes(truth, run, notes)
    assert s["blocks_found"] == s["blocks"] and s["kind_ok"] == s["blocks"], s
    assert s["items_exact"] == s["items"], s
    assert s["keyed_located"] == s["keyed"], s
    assert s["markers_wrong"] == 0, s


def test_schedule_mismatch_is_a_review_flag(client, notes, run, truth):
    s = score_schedule(truth, run, notes)
    assert s["found"] == s["mismatches"] == 1 and s["false_flags"] == 0, s
    flag = next(f for n in notes.values() for f in n["schedule_flags"])
    assert not flag["resolved"]
    body = next(p for d in run.details.values() for p in d["pipes"] if p["id"] == flag["pipe_id"])
    # never a silent change: the drawn size stays, the pipe is flagged for review with the reason
    assert body["size_in"] == flag["drawn_size_in"] and body["confidence"] < 0.6
    assert "schedule" in (body["notes"] or "").lower()
    sheet = next(s for s in run.sheets if s["sheet_number"] == "P1.1")
    assert any("fixture connection schedule" in w for w in sheet["warnings"])


def test_material_rule_edit_changes_the_takeoff(client, run, rules):
    rule = next(r for r in rules["rules"] if r["system"] == "SAN" and r["location"] == "above_grade")
    key = rule["key"]
    r = client.patch(f"/api/projects/{run.project_id}/material-rules/{key}",
                     json={"material": "Cast Iron Hub & Spigot (ASTM A74)"})
    assert r.status_code == 200, r.text
    assert r.json()["edited"] and r.json()["derived_material"] == rule["material"]
    t = client.get(f"/api/projects/{run.project_id}/takeoff").json()
    assert any(ln["material"] == "Cast Iron Hub & Spigot (ASTM A74)" and ln["system"] == "SAN" for ln in t["lines"])
    # the settings PUT from an older client keeps the edit
    s = client.get(f"/api/projects/{run.project_id}/settings").json()
    s.pop("spec_rule_edits", None)
    assert client.put(f"/api/projects/{run.project_id}/settings", json=s).status_code == 200
    again = client.get(f"/api/projects/{run.project_id}/material-rules").json()
    assert next(x for x in again["rules"] if x["key"] == key)["edited"]
    # turn it off, then reset
    assert client.patch(f"/api/projects/{run.project_id}/material-rules/{key}", json={"enabled": False}).json()[
        "enabled"] is False
    r = client.delete(f"/api/projects/{run.project_id}/material-rules/{key}")
    assert r.status_code == 200 and not r.json()["edited"] and r.json()["enabled"]
    history = client.get(f"/api/projects/{run.project_id}/history").json()
    events = history["events"] if isinstance(history, dict) else history
    assert any("specification material rule" in e["summary"] for e in events)


def test_unknown_rule_is_404(client, run):
    r = client.patch(f"/api/projects/{run.project_id}/material-rules/99 99 99|1|SAN|-|0-99", json={"enabled": False})
    assert r.status_code == 404


def test_notes_endpoint_on_a_sheet_without_notes(client, run, notes):
    legend = next(s for s in run.sheets if s["sheet_number"] == "P0.1")
    body = notes[legend["id"]]
    assert body["read"] is True and body["markers"] == []
    specs_sheet = next(s for s in run.sheets if s["sheet_number"] == "P3.0")
    assert [s["number"] for s in notes[specs_sheet["id"]]["specifications"]][:2] == ["22 05 00", "22 05 23"]
