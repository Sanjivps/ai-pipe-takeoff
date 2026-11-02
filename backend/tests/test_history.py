"""Change history, takeoff approval and quantity traceability (API tests, fake pipeline)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

import pytest
from fastapi.testclient import TestClient

from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import db, jobs
from app.main import create_app
from app.models import Document
from app.models_audit import AuditEvent
from app.schemas import FittingOut, PipeOut, ProjectSettings, SheetOut, Takeoff
from app.services import approval, audit
from app.takeoff import compute


# ------------------------------------------------------------------------ fixtures

@pytest.fixture(autouse=True)
def _no_spa(monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))


@pytest.fixture()
def pipeline(monkeypatch):
    fp = standard_pipeline()
    fp.install(monkeypatch)
    return fp


@dataclass
class FakeUser:
    id: str
    name: str
    email: str
    role: str


USERS = {
    "dana": FakeUser("u-dana", "Dana Estimator", "dana@example.com", "estimator"),
    "ari": FakeUser("u-ari", "Ari Admin", "ari@example.com", "admin"),
    "vic": FakeUser("u-vic", "Vic Viewer", "vic@example.com", "viewer"),
}


@pytest.fixture()
def client(data_dir, pipeline, monkeypatch):
    """The signed-in user comes from an ``X-Test-User`` header (the accounts layer sets
    ``request.state.user``; here we stand in for it)."""
    real = audit.request_user

    def fake_user(request):
        headers = getattr(request, "headers", None)
        key = headers.get("x-test-user") if headers is not None else None
        return USERS.get(key) if key else real(request)

    monkeypatch.setattr(audit, "request_user", fake_user)
    app = create_app()
    with TestClient(app) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


def as_user(name: str) -> dict:
    return {"X-Test-User": name}


def _project(client, name="Redwood Clinic", user: Optional[str] = None) -> str:
    r = client.post("/api/projects", json={"name": name}, headers=as_user(user) if user else None)
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture()
def analyzed(client):
    pid = _project(client)
    r = upload(client, pid, make_pdf(2), filename="Plumbing Set.pdf")
    assert r.status_code == 201, r.text
    job = wait_job(client, r.json()["job"]["id"])
    assert job["status"] == "done", job
    sheets = client.get(f"/api/projects/{pid}/sheets").json()
    return {"pid": pid, "doc": r.json()["document"], "plan": sheets[0], "raster": sheets[1]}


def history(client, pid: str, **params) -> list[dict]:
    r = client.get(f"/api/projects/{pid}/history", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def latest(client, pid: str) -> dict:
    return history(client, pid, limit=1)[0]


def detail(client, sid: str) -> dict:
    return client.get(f"/api/sheets/{sid}").json()


def pipe_of(d: dict, system: str) -> dict:
    return next(p for p in d["pipes"] if p["system"] == system)


# --------------------------------------------------------------- project & upload

def test_project_upload_and_analysis_are_recorded(client, analyzed):
    events = history(client, analyzed["pid"])
    actions = [(e["entity_type"], e["action"]) for e in events]
    # newest first
    assert actions == [("document", "analyze"), ("document", "upload"), ("project", "create")]
    analyzed_ev, upload_ev, create_ev = events
    assert create_ev["summary"] == 'Created the project "Redwood Clinic"'
    assert upload_ev["summary"] == "Uploaded Plumbing Set.pdf (2 sheets)"
    assert upload_ev["actor_name"] == "Unknown user" and upload_ev["actor_id"] is None
    assert analyzed_ev["actor_name"] == "System"
    # the takeoff's figures (the job message's and the project header's), not raw detections
    assert analyzed_ev["summary"] == "Analyzed Plumbing Set.pdf: 1 of 2 sheets analyzed, 16 LF of pipe, 2 fittings and 1 fixture"
    assert analyzed_ev["entity_id"] == analyzed["doc"]["id"]
    assert events[0]["id"] > events[1]["id"] > events[2]["id"]


def test_actor_comes_from_the_signed_in_user(client):
    pid = _project(client, user="dana")
    ev = latest(client, pid)
    assert (ev["actor_id"], ev["actor_name"]) == ("u-dana", "Dana Estimator")


def test_project_edit_and_settings_are_recorded(client):
    pid = _project(client)
    client.patch(f"/api/projects/{pid}", json={"name": "Redwood Clinic Phase 2"})
    assert latest(client, pid)["summary"] == 'Renamed the project to "Redwood Clinic Phase 2"'
    client.patch(f"/api/projects/{pid}", json={"client": "ACME", "notes": "Bid due Friday"})
    ev = latest(client, pid)
    assert ev["summary"] == 'Updated the project: client → "ACME", notes edited'
    assert ev["before"] == {"client": None, "notes": None}
    n = len(history(client, pid))
    client.patch(f"/api/projects/{pid}", json={"client": "ACME"})  # no change -> no event
    assert len(history(client, pid)) == n

    settings = client.get(f"/api/projects/{pid}/settings").json()
    client.put(f"/api/projects/{pid}/settings", json={**settings, "waste_factor_pct": 15})
    ev = latest(client, pid)
    assert (ev["entity_type"], ev["action"]) == ("settings", "update")
    assert ev["summary"] == "Changed the waste factor from 10% to 15%"
    assert ev["before"] == {"waste_factor_pct": 10.0} and ev["after"] == {"waste_factor_pct": 15.0}
    settings = client.get(f"/api/projects/{pid}/settings").json()
    client.put(f"/api/projects/{pid}/settings", json={**settings, "hanger_spacing_ft": 0, "include_existing": True})
    assert latest(client, pid)["summary"] == (
        "Changed the project settings: existing work included, hangers off"
    )
    n = len(history(client, pid))
    client.put(f"/api/projects/{pid}/settings", json=client.get(f"/api/projects/{pid}/settings").json())
    assert len(history(client, pid)) == n  # saving unchanged settings records nothing


def test_settings_events_name_heights_levels_and_couplings(client):
    pid = _project(client)
    settings = client.get(f"/api/projects/{pid}/settings").json()
    heights = {**(settings.get("vertical_heights") or {}), "piping_elevation_ft": 12,
               "rough_in": [{"fixture_type": "mop_sink", "rim_ft": 1.5}]}
    client.put(f"/api/projects/{pid}/settings",
               json={**settings, "waste_factor_pct": 15, "vertical_heights": heights})
    ev = latest(client, pid)
    assert ev["summary"].startswith("Changed the project settings: waste factor 10% → 15%, single-storey heights (")
    assert "overhead piping 10 ft (default) → 12 ft" in ev["summary"]
    assert "mop / janitor sink rim default → 1.5 ft" in ev["summary"]
    assert "vertical_heights" in ev["before"] and "vertical_heights" in ev["after"]

    settings = client.get(f"/api/projects/{pid}/settings").json()
    client.put(f"/api/projects/{pid}/settings", json={
        **settings, "vertical_heights": {**settings["vertical_heights"], "piping_elevation_ft": 14}})
    assert latest(client, pid)["summary"] == "Changed the single-storey heights: overhead piping 12 ft → 14 ft"

    settings = client.get(f"/api/projects/{pid}/settings").json()
    client.put(f"/api/projects/{pid}/settings", json={
        **settings, "levels": [{"name": "LEVEL 2", "elevation_ft": 14}], "typical_floor_height_ft": 13,
        "couplings": False})
    assert latest(client, pid)["summary"] == (
        "Changed the project settings: floor elevations edited, typical floor height not set → 13 ft, couplings off"
    )
    settings = client.get(f"/api/projects/{pid}/settings").json()
    rules = settings["coupling_rules"] or [{"name": "Copper", "match": ["COPPER"]}]
    client.put(f"/api/projects/{pid}/settings", json={**settings, "coupling_rules": rules[:1]})
    assert latest(client, pid)["summary"] == "Edited the coupling rules"


def test_document_retry_and_delete_are_recorded_and_history_survives(client, analyzed):
    pid, did, sid = analyzed["pid"], analyzed["doc"]["id"], analyzed["plan"]["id"]
    client.patch(f"/api/sheets/{sid}", json={"reviewed": True})
    with db.session_scope() as s:
        s.get(Document, did).status = "error"
    r = client.post(f"/api/documents/{did}/reanalyze")
    assert r.status_code == 202, r.text
    wait_job(client, r.json()["id"])
    retry = next(e for e in history(client, pid) if e["action"] == "reanalyze" and e["entity_type"] == "document")
    assert retry["summary"] == "Started the analysis of Plumbing Set.pdf again"

    assert client.delete(f"/api/documents/{did}").status_code == 204
    ev = latest(client, pid)
    assert (ev["entity_type"], ev["action"]) == ("document", "delete")
    assert ev["summary"].startswith("Deleted Plumbing Set.pdf and its 2 sheets (")
    assert ev["before"]["sheets"] == 2 and ev["before"]["pipes"] >= 3
    # The sheet is gone but what happened on it is kept in the project history.
    assert any(e["sheet_id"] == sid and e["summary"] == "Marked P1.0 as reviewed" for e in history(client, pid))


# ------------------------------------------------------------------------ items

def test_pipe_create_update_verify_delete(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    vent = pipe_of(detail(client, sid), "VENT")

    client.patch(f"/api/pipes/{vent['id']}", json={"size_in": 3})
    ev = latest(client, pid)
    assert ev["summary"] == 'Changed 2" Vent pipe to 3"'
    assert (ev["entity_type"], ev["entity_id"], ev["action"]) == ("pipe", vent["id"], "update")
    assert ev["sheet_id"] == sid and ev["sheet_label"] == "P1.0"
    assert ev["before"] == {"size_in": 2.0, "status": "auto"} and ev["after"] == {"size_in": 3.0, "status": "edited"}

    client.patch(f"/api/pipes/{vent['id']}", json={"system": "SAN", "size_in": 4})
    assert latest(client, pid)["summary"] == 'Changed 3" Vent pipe to 4" Sanitary / Waste'

    client.patch(f"/api/pipes/{vent['id']}", json={"existing": True})
    assert latest(client, pid)["summary"] == 'Marked 4" Sanitary / Waste pipe as existing'

    client.patch(f"/api/pipes/{vent['id']}", json={"points": [[100, 200], [100, 380]]})
    ev = latest(client, pid)
    assert ev["summary"] == 'Redrew existing 4" Sanitary / Waste pipe (5.0 LF → 10.0 LF)'
    assert ev["before"]["points"] == [[100.0, 200.0], [100.0, 290.0]]

    client.patch(f"/api/pipes/{vent['id']}", json={"status": "verified"})
    ev = latest(client, pid)
    assert (ev["action"], ev["summary"]) == ("verify", 'Verified existing 4" Sanitary / Waste pipe')

    n = len(history(client, pid))
    client.patch(f"/api/pipes/{vent['id']}", json={"status": "verified"})  # nothing changes
    assert len(history(client, pid)) == n

    client.patch(f"/api/pipes/{vent['id']}", json={"material": "Cast iron", "notes": "check"})
    assert latest(client, pid)["summary"] == (
        'Edited existing 4" Sanitary / Waste pipe: material → Cast iron, note edited'
    )

    new = client.post(f"/api/sheets/{sid}/pipes",
                      json={"points": [[300, 600], [480, 600]], "system": "CW", "size_in": 0.75}).json()
    ev = latest(client, pid)
    assert (ev["action"], ev["entity_id"]) == ("create", new["id"])
    assert ev["summary"] == 'Drew 3/4" Domestic Cold Water pipe (10.0 LF)'
    assert ev["after"]["system"] == "CW" and ev["before"] is None

    assert client.delete(f"/api/pipes/{new['id']}").status_code == 204
    ev = latest(client, pid)
    assert (ev["action"], ev["summary"]) == ("delete", 'Deleted 3/4" Domestic Cold Water pipe (10.0 LF)')
    assert ev["before"]["length_ft"] == 10.0

    # The item's own history, newest first
    own = history(client, pid, entity_id=vent["id"])
    assert [e["summary"] for e in own][-1] == 'Changed 2" Vent pipe to 3"'
    assert all(e["entity_id"] == vent["id"] for e in own)


def test_pipe_edit_mentions_fittings_that_followed(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    san = pipe_of(detail(client, sid), "SAN")
    client.patch(f"/api/pipes/{san['id']}", json={"size_in": 6})
    ev = latest(client, pid)
    assert ev["summary"].startswith('Changed 4" Sanitary / Waste pipe to 6"')
    assert "fitting" in ev["summary"] and "updated to match" in ev["summary"]
    # Its own clause, never a second bracket after the first.
    assert re.search(r"; \d+ fittings? updated to match$", ev["summary"]), ev["summary"]
    assert ") (" not in ev["summary"]


def test_fitting_and_fixture_edits(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    d = detail(client, sid)
    tee = next(f for f in d["fittings"] if f["type"] == "tee")
    client.patch(f"/api/fittings/{tee['id']}", json={"type": "wye"})
    ev = latest(client, pid)
    assert ev["summary"] == 'Changed 4" x 2" Sanitary / Waste tee to 4" x 2" Sanitary / Waste wye'
    assert ev["before"]["type"] == "tee" and ev["after"]["type"] == "wye"
    client.patch(f"/api/fittings/{tee['id']}", json={"x": 290, "y": 100})
    assert latest(client, pid)["summary"] == 'Moved 4" x 2" Sanitary / Waste wye'
    assert client.delete(f"/api/fittings/{tee['id']}").status_code == 204
    ev = latest(client, pid)
    assert (ev["action"], ev["entity_type"], ev["entity_id"]) == ("delete", "fitting", tee["id"])
    assert ev["summary"] == 'Deleted 4" x 2" Sanitary / Waste wye'

    f = client.post(f"/api/sheets/{sid}/fittings", json={"x": 100, "y": 290, "type": "elbow_90", "system": "VENT",
                                                         "size_in": 2}).json()
    assert latest(client, pid)["summary"] == 'Added 2" Vent 90° elbow'
    assert latest(client, pid)["entity_id"] == f["id"]

    wc = d["fixtures"][0]
    client.patch(f"/api/fixtures/{wc['id']}", json={"tag": "WC-1"})
    assert latest(client, pid)["summary"] == "Changed water closet (WC) to water closet (WC-1)"
    fx = client.post(f"/api/sheets/{sid}/fixtures", json={"bbox": [400, 400, 420, 420], "type": "floor_drain",
                                                          "tag": "FD"}).json()
    assert latest(client, pid)["summary"] == "Added floor drain (FD)"
    client.delete(f"/api/fixtures/{fx['id']}")
    assert latest(client, pid)["summary"] == "Deleted floor drain (FD)"


def test_bulk_operations_record_one_event_linked_to_every_item(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    d = detail(client, sid)
    pipe_ids = [p["id"] for p in d["pipes"] if p["system"] in ("SAN", "VENT")]
    fitting_ids = [f["id"] for f in d["fittings"]]

    r = client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "verify", "pipe_ids": pipe_ids,
                                                           "fitting_ids": fitting_ids})
    assert r.status_code == 200
    ev = latest(client, pid)
    assert (ev["action"], ev["entity_type"]) == ("verify", "sheet")
    assert ev["summary"] == "Verified 2 pipes and 2 fittings"
    assert ev["item_count"] == 4 and set(ev["item_ids"]) == {*pipe_ids, *fitting_ids}

    n = len(history(client, pid))
    client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "verify", "pipe_ids": pipe_ids})
    assert len(history(client, pid)) == n  # already verified: nothing to record

    client.post(f"/api/sheets/{sid}/items/bulk",
                json={"op": "update", "pipe_ids": pipe_ids, "system": "SAN", "size_in": 3})
    ev = latest(client, pid)
    assert (ev["action"], ev["entity_type"]) == ("bulk", "pipe")
    assert ev["summary"].startswith('Changed 2 pipes to 3" Sanitary / Waste')
    assert ev["after"] == {"system": "SAN", "size_in": 3.0}
    vent_id = next(p["id"] for p in d["pipes"] if p["system"] == "VENT")
    assert ev["before"][vent_id]["system"] == "VENT" and ev["before"][vent_id]["size_in"] == 2.0

    client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "update", "pipe_ids": pipe_ids, "existing": True})
    assert latest(client, pid)["summary"].startswith("Marked 2 pipes as existing")

    client.post(f"/api/sheets/{sid}/items/bulk", json={"op": "delete", "fitting_ids": fitting_ids})
    ev = latest(client, pid)
    assert (ev["action"], ev["summary"]) == ("delete", "Deleted 2 fittings")
    assert ev["entity_type"] == "fitting" and ev["before"][fitting_ids[0]]["kind"] == "fitting"

    # A bulk event shows up in each item's own history and in the sheet history.
    own = history(client, pid, entity_id=vent_id)
    assert [e["action"] for e in own][:3] == ["bulk", "bulk", "verify"]
    sheet_events = client.get(f"/api/sheets/{sid}/history").json()
    assert {e["id"] for e in own} <= {e["id"] for e in sheet_events}


def test_find_similar_records_one_event(client, analyzed, pipeline):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    pipeline.similar = lambda page, bbox, target: [bbox, (600, 500, 620, 520), (700, 500, 720, 520)]
    r = client.post(f"/api/sheets/{sid}/fixtures/find-similar",
                    json={"bbox": [400, 600, 420, 620], "type": "floor_drain", "tag": "FD"})
    assert r.status_code == 200, r.text
    created = r.json()["created"]
    assert len(created) == 3
    ev = latest(client, pid)
    assert (ev["action"], ev["entity_type"]) == ("find_similar", "fixture")
    assert ev["summary"] == "Counted 3 floor drains (FD) by example"
    assert set(ev["item_ids"]) == {c["id"] for c in created}
    # one event only (not one per fixture)
    assert sum(1 for e in history(client, pid) if e["entity_type"] == "fixture") == 1
    assert history(client, pid, entity_id=created[1]["id"])[0]["id"] == ev["id"]

    n = len(history(client, pid))
    pipeline.similar = lambda page, bbox, target: []
    client.post(f"/api/sheets/{sid}/fixtures/find-similar", json={"bbox": [400, 600, 420, 620], "type": "floor_drain"})
    assert len(history(client, pid)) == n  # nothing found, nothing changed


# ------------------------------------------------------------------- sheets & scale

def test_sheet_edits_are_recorded(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["raster"]["id"]
    client.patch(f"/api/sheets/{sid}", json={"included": False})
    ev = latest(client, pid)
    assert (ev["entity_type"], ev["summary"]) == ("sheet", "Excluded Sheet 2 (unnumbered) from the takeoff")
    assert ev["before"] == {"included": True} and ev["after"] == {"included": False}
    client.patch(f"/api/sheets/{sid}", json={"sheet_number": "P2.0", "title": "Second floor"})
    assert latest(client, pid)["summary"] == 'Updated Sheet 2 (unnumbered): number → P2.0, title → "Second floor"'
    client.patch(f"/api/sheets/{sid}", json={"reviewed": True})
    ev = latest(client, pid)
    assert (ev["action"], ev["summary"]) == ("verify", "Marked P2.0 as reviewed")
    client.patch(f"/api/sheets/{sid}", json={"included": True, "reviewed": False})
    assert latest(client, pid)["summary"] == "Updated P2.0: included in the takeoff, marked not reviewed"
    n = len(history(client, pid))
    client.patch(f"/api/sheets/{sid}", json={"included": True})
    assert len(history(client, pid)) == n
    client.patch(f"/api/sheets/{sid}", json={"discipline": "plumbing", "sheet_type": "enlarged_plan"})
    assert latest(client, pid)["summary"] == "Updated P2.0: discipline → Plumbing, type → Enlarged plan"


def test_scale_changes_are_recorded(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    r = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/8" = 1\'-0"'})
    assert r.status_code == 200, r.text
    ev = latest(client, pid)
    assert (ev["entity_type"], ev["action"]) == ("scale", "scale")
    assert ev["summary"] == "Set the scale of P1.0 to 1/8\" = 1'-0\""
    assert ev["before"]["pts_per_ft"] == 18.0 and ev["after"]["pts_per_ft"] == 9.0

    client.post(f"/api/sheets/{sid}/scale", json={"p1": [0, 0], "p2": [180, 0], "distance_ft": 10})
    assert latest(client, pid)["summary"] == "Calibrated the scale of P1.0 to 1/4\" = 1'-0\" (two points 10 ft apart)"

    client.post(f"/api/sheets/{sid}/scale", json={"view_id": 2, "preset": '1/2" = 1\'-0"'})
    ev = latest(client, pid)
    assert ev["summary"] == 'Set the scale of view "WATER RISER" on P1.0 to 1/2" = 1\'-0"'
    assert ev["before"] == {"scale": "not to scale", "pts_per_ft": None, "source": "text", "view_id": 2}

    client.post(f"/api/sheets/{sid}/scale", json={"preset": "NTS"})
    assert latest(client, pid)["summary"] == "Set P1.0 to not to scale"


def test_reanalysis_records_one_summary_event(client, analyzed, pipeline):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    vent = pipe_of(detail(client, sid), "VENT")
    client.delete(f"/api/pipes/{vent['id']}")
    r = client.post(f"/api/sheets/{sid}/reanalyze", json={"style_overrides": {"w1.00|#000000|6 3|": "VENT"}},
                    headers=as_user("dana"))
    assert r.status_code == 202
    assert wait_job(client, r.json()["id"])["status"] == "done"
    ev = latest(client, pid)
    assert (ev["entity_type"], ev["action"], ev["sheet_id"]) == ("sheet", "reanalyze", sid)
    assert ev["actor_name"] == "Dana Estimator"  # the person who asked for it
    assert ev["summary"].startswith("Re-analyzed P1.0: 3 → 4 pipes, 2 fittings and 1 fixture")
    assert ev["summary"].endswith("after reclassifying 1 line style")
    assert ev["before"]["pipes"] == 3 and ev["after"]["pipes"] == 4


def test_failed_jobs_are_recorded(client, analyzed, monkeypatch):
    from app.pipeline import orchestrator

    pid, sid, did = analyzed["pid"], analyzed["plan"]["id"], analyzed["doc"]["id"]

    def broken(*args, **kwargs):
        raise RuntimeError("detector crashed")

    monkeypatch.setattr(orchestrator, "reanalyze_sheet", broken)
    job = wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={}).json()["id"])
    assert job["status"] == "error"
    ev = latest(client, pid)
    assert (ev["action"], ev["summary"]) == ("reanalyze", "Re-analysis of P1.0 did not finish")
    assert ev["after"]["failed"] is True

    monkeypatch.setattr(orchestrator, "analyze_document", broken)
    with db.session_scope() as s:
        s.get(Document, did).status = "error"
    job = wait_job(client, client.post(f"/api/documents/{did}/reanalyze").json()["id"])
    assert job["status"] == "error"
    ev = latest(client, pid)
    assert (ev["action"], ev["actor_name"]) == ("analyze", "System")
    assert ev["summary"] == "The analysis of Plumbing Set.pdf did not finish"


# ------------------------------------------------------------------- query & paging

def test_history_paging_and_filters(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    d = detail(client, sid)
    for size in (3, 4, 6):
        client.patch(f"/api/pipes/{pipe_of(d, 'VENT')['id']}", json={"size_in": size}, headers=as_user("dana"))
    client.patch(f"/api/sheets/{sid}", json={"reviewed": True}, headers=as_user("ari"))

    everything = history(client, pid, limit=200)
    page1 = history(client, pid, limit=3)
    page2 = history(client, pid, limit=3, before=page1[-1]["id"])
    assert [e["id"] for e in page1 + page2] == [e["id"] for e in everything][:6]

    pipes = history(client, pid, entity_type="pipe")
    assert len(pipes) == 3 and all(e["entity_type"] == "pipe" for e in pipes)
    both = history(client, pid, entity_type="pipe,sheet")
    assert len(both) == 4
    assert [e["summary"] for e in history(client, pid, actor="Ari Admin")] == ["Marked P1.0 as reviewed"]
    assert len(history(client, pid, actor="u-dana")) == 3
    assert len(history(client, pid, sheet_id=analyzed["raster"]["id"])) == 0

    people = client.get(f"/api/projects/{pid}/history/people").json()
    assert people[0] == {"actor_id": "u-dana", "actor_name": "Dana Estimator", "events": 3}
    assert {p["actor_name"] for p in people} == {"Dana Estimator", "Ari Admin", "Unknown user", "System"}

    assert client.get(f"/api/projects/{pid}/history", params={"entity_type": "duct"}).status_code == 422
    assert client.get(f"/api/projects/{pid}/history", params={"limit": 0}).status_code == 422
    assert client.get("/api/projects/0123/history").status_code == 404
    assert client.get("/api/sheets/0123/history").status_code == 404


def test_history_is_failure_safe(client, analyzed, monkeypatch):
    """A broken history must never block the estimator's edit."""
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    vent = pipe_of(detail(client, sid), "VENT")
    n = len(history(client, pid))

    def boom(*a, **k):
        raise RuntimeError("history is broken")

    monkeypatch.setattr(audit, "AuditEvent", boom)
    r = client.patch(f"/api/pipes/{vent['id']}", json={"size_in": 3})
    assert r.status_code == 200 and r.json()["size_in"] == 3
    r = client.patch(f"/api/sheets/{sid}", json={"reviewed": True})
    assert r.status_code == 200 and r.json()["reviewed"] is True
    r = client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/8" = 1\'-0"'})
    assert r.status_code == 200
    assert len(history(client, pid)) == n


def test_project_delete_removes_its_history(client, analyzed):
    pid = analyzed["pid"]
    assert history(client, pid)
    assert client.delete(f"/api/projects/{pid}").status_code == 204
    with db.session_scope() as s:
        assert s.query(AuditEvent).filter(AuditEvent.project_id == pid).count() == 0


# ------------------------------------------------------------------------ approval

def test_approve_then_change_makes_it_stale(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    assert client.get(f"/api/projects/{pid}").json()["approval"] is None
    assert client.get(f"/api/projects/{pid}/takeoff").json()["approval"] is None

    r = client.post(f"/api/projects/{pid}/approve", json={"note": "Checked against the bid set"},
                    headers=as_user("dana"))
    assert r.status_code == 200, r.text
    body = r.json()
    a = body["approval"]
    assert a["approved"] is True and a["stale"] is False
    assert a["approved_by"] == "Dana Estimator" and a["note"] == "Checked against the bid set"
    assert len(a["takeoff_hash"]) == 64 and a["approved_at"]
    # open review work is reported, approval still given
    assert any("not marked reviewed (" in w and "P1.0" in w for w in body["warnings"])
    assert any("still need review" in w or "still needs review" in w for w in body["warnings"])

    ev = latest(client, pid)
    assert (ev["entity_type"], ev["action"], ev["actor_name"]) == ("approval", "approve", "Dana Estimator")
    assert ev["summary"].startswith("Approved the takeoff (16 LF of pipe, 2 fittings, 1 fixture)")  # integers
    # the open work, counted: "… with 2 items still needing review and 1 sheet not reviewed"
    assert a["open_sheets"] >= 1 and a["open_items"] >= 1
    assert ev["summary"].endswith(
        f"with {a['open_items']} item{'s' if a['open_items'] != 1 else ''} still needing review and "
        f"{a['open_sheets']} sheet{'s' if a['open_sheets'] != 1 else ''} not reviewed"
    )
    # the exports' stamp keeps what was open at approval
    from app.takeoff.report import approval_stamp
    stamp = approval_stamp(a)
    assert stamp.state == "approved" and stamp.open_work and stamp.open_work.startswith("open at approval: ")
    assert stamp.text.endswith(stamp.open_work) and " — open at approval: " in stamp.text

    project = client.get(f"/api/projects/{pid}").json()
    assert project["approval"] == a
    listed = next(p for p in client.get("/api/projects").json() if p["id"] == pid)
    assert listed["approval"] == a
    assert client.get(f"/api/projects/{pid}/takeoff").json()["approval"] == a
    # a filtered takeoff still reports the project's approval
    assert client.get(f"/api/projects/{pid}/takeoff", params={"sheet_ids": sid}).json()["approval"]["stale"] is False

    # Changes that keep every quantity keep the approval
    vent = pipe_of(detail(client, sid), "VENT")
    client.patch(f"/api/pipes/{vent['id']}", json={"status": "verified"})
    client.patch(f"/api/sheets/{sid}", json={"reviewed": True})
    client.patch(f"/api/projects/{pid}", json={"name": "Renamed"})
    assert client.get(f"/api/projects/{pid}").json()["approval"]["stale"] is False

    # A quantity change makes it stale
    client.patch(f"/api/pipes/{vent['id']}", json={"size_in": 3})
    assert client.get(f"/api/projects/{pid}").json()["approval"]["stale"] is True
    assert client.get(f"/api/projects/{pid}/takeoff").json()["approval"]["stale"] is True
    # ... and changing it back makes it current again (same quantities)
    client.patch(f"/api/pipes/{vent['id']}", json={"size_in": 2})
    assert client.get(f"/api/projects/{pid}").json()["approval"]["stale"] is False


@pytest.mark.parametrize("change", ["waste", "exclude", "scale", "delete_fixture"])
def test_takeoff_changes_make_approval_stale(client, analyzed, change):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    client.post(f"/api/projects/{pid}/approve", json={})
    if change == "waste":
        settings = client.get(f"/api/projects/{pid}/settings").json()
        client.put(f"/api/projects/{pid}/settings", json={**settings, "waste_factor_pct": 20})
    elif change == "exclude":
        client.patch(f"/api/sheets/{sid}", json={"included": False})
    elif change == "scale":
        client.post(f"/api/sheets/{sid}/scale", json={"preset": '1/8" = 1\'-0"'})
    else:
        fx = detail(client, sid)["fixtures"][0]
        client.delete(f"/api/fixtures/{fx['id']}")
    assert client.get(f"/api/projects/{pid}").json()["approval"]["stale"] is True


def test_reapprove_and_withdraw(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    first = client.post(f"/api/projects/{pid}/approve", json={}).json()["approval"]
    assert first["approved_by"] == "Unknown user"
    vent = pipe_of(detail(client, sid), "VENT")
    client.patch(f"/api/pipes/{vent['id']}", json={"size_in": 3})
    second = client.post(f"/api/projects/{pid}/approve", headers=as_user("ari")).json()["approval"]
    assert second["stale"] is False and second["takeoff_hash"] != first["takeoff_hash"]
    assert second["approved_by"] == "Ari Admin" and second["note"] is None
    assert latest(client, pid)["summary"].startswith("Approved the takeoff again")

    assert client.delete(f"/api/projects/{pid}/approve", headers=as_user("dana")).status_code == 204
    assert client.get(f"/api/projects/{pid}").json()["approval"] is None
    ev = latest(client, pid)
    assert (ev["action"], ev["summary"], ev["actor_name"]) == (
        "unapprove", "Withdrew the takeoff approval given by Ari Admin", "Dana Estimator",
    )
    n = len(history(client, pid))
    assert client.delete(f"/api/projects/{pid}/approve").status_code == 204  # nothing to withdraw
    assert len(history(client, pid)) == n
    approvals = [e for e in history(client, pid) if e["entity_type"] == "approval"]
    assert [e["action"] for e in approvals] == ["unapprove", "approve", "approve"]


def test_only_estimators_and_admins_approve(client, analyzed):
    pid = analyzed["pid"]
    r = client.post(f"/api/projects/{pid}/approve", json={}, headers=as_user("vic"))
    assert r.status_code == 403 and "estimator or an admin" in r.json()["detail"]
    assert client.get(f"/api/projects/{pid}").json()["approval"] is None
    assert client.post(f"/api/projects/{pid}/approve", json={}, headers=as_user("dana")).status_code == 200
    assert client.delete(f"/api/projects/{pid}/approve", headers=as_user("vic")).status_code == 403
    assert client.post(f"/api/projects/{pid}/approve", json={}, headers=as_user("ari")).status_code == 200
    assert client.post("/api/projects/0123/approve", json={}).status_code == 404


def test_approval_survives_identical_reanalysis(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    client.post(f"/api/projects/{pid}/approve", json={})
    job = wait_job(client, client.post(f"/api/sheets/{sid}/reanalyze", json={"keep_reviewed": False}).json()["id"])
    assert job["status"] == "done"
    # item ids changed, quantities did not
    assert client.get(f"/api/projects/{pid}").json()["approval"]["stale"] is False


def test_approval_survives_lf_rounding_noise(client, analyzed):
    """A re-measure that moves a pipe total by 0.01 LF (kept pipes re-measured on a re-analysis)
    keeps the approval; a real length change does not."""
    from app.models import Pipe

    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    client.post(f"/api/projects/{pid}/approve", json={})
    vent = pipe_of(detail(client, sid), "VENT")

    def nudge(ft: float) -> None:
        with db.session_scope() as s:
            row = s.get(Pipe, vent["id"])
            row.length_ft = float(row.length_ft) + ft
        approval.clear_cache()

    nudge(0.012)
    assert client.get(f"/api/projects/{pid}").json()["approval"]["stale"] is False
    assert client.get(f"/api/projects/{pid}/takeoff").json()["approval"]["stale"] is False
    nudge(0.5)
    assert client.get(f"/api/projects/{pid}").json()["approval"]["stale"] is True
    assert client.get(f"/api/projects/{pid}/takeoff").json()["approval"]["stale"] is True


def test_same_quantities_rules():
    line = ["pipe", "SAN", None, '4"', None, "PVC", False, None, "LF", 88.25, 92.66, 5, [["P1", 88.25]]]
    ea = ["fitting", "SAN", "tee", '4"', None, None, False, None, "EA", 2.0, 2.0, None, [["P1", 2.0]]]
    near = [line[:9] + [88.26, 92.67, 5, [["P1", 88.26]]], ea]
    assert approval._same_quantities([line, ea], near)
    assert not approval._same_quantities([line, ea], [line[:9] + [88.4, 92.8, 5, [["P1", 88.4]]], ea])
    assert not approval._same_quantities([line, ea], [line, ea[:9] + [3.0, 3.0, None, [["P1", 3.0]]]])
    assert not approval._same_quantities([line, ea], [line])
    assert not approval._same_quantities(None, [line])


@pytest.mark.parametrize("kind,state", [
    ("pipe", {"system": "SAN", "size_in": 3.0, "length_ft": 12.0}),
    ("fitting", {"system": "SAN", "type": "reducer", "size_in": 4.0, "branch_size_in": 3.0}),
    ("fixture", {"type": "water_closet", "tag": "WC-1"}),
])
def test_status_only_summaries_never_show_raw_status(kind, state):
    """Undo of a verify reads 'Undid verification of …', never 'Marked … as auto'."""
    def at(status):
        return {**state, "status": status}
    summaries = {
        ("auto", "verified"): audit.updated_summary(kind, at("auto"), at("verified")),
        ("edited", "verified"): audit.updated_summary(kind, at("edited"), at("verified")),
        ("verified", "auto"): audit.updated_summary(kind, at("verified"), at("auto")),
        ("verified", "edited"): audit.updated_summary(kind, at("verified"), at("edited")),
        ("auto", "edited"): audit.updated_summary(kind, at("auto"), at("edited")),
        ("edited", "auto"): audit.updated_summary(kind, at("edited"), at("auto")),
    }
    subject = audit.item_phrase(kind, at("auto"))
    assert summaries[("auto", "verified")] == f"Verified {subject}"
    assert summaries[("edited", "verified")] == f"Verified {subject}"
    assert summaries[("verified", "auto")] == f"Undid verification of {subject}"
    assert summaries[("verified", "edited")] == f"Undid verification of {subject}"
    assert summaries[("auto", "edited")] == f"Marked {subject} as edited"
    assert summaries[("edited", "auto")] == f"Marked {subject} as detected"
    for text in summaries.values():
        assert not re.search(r"\bas (auto|verified)\b", text), text
        assert " as auto" not in text


def test_riser_edits_say_what_changed():
    base = {"type": "riser", "system": "CD", "size_in": 0.75, "status": "auto",
            "riser": {"kind": "drop", "top": "overhead", "bottom": "fixture:mop_sink:receptor"}}
    subject = audit.item_phrase("fitting", base)

    def edit(**riser):
        after = {**base, "status": "edited", "riser": {**base["riser"], **riser}}
        return audit.updated_summary("fitting", base, after), after

    text, with_length = edit(length_ft=9.0)
    assert text == f"Set the vertical length of {subject} to 9 ft"
    assert "riser levels" not in text
    cleared = audit.updated_summary("fitting", with_length, {**with_length, "riser": base["riser"]})
    assert cleared.startswith(f"Cleared the vertical length of {subject}: it uses the job's heights")
    assert edit(bottom_level="LEVEL 1", top_level="LEVEL 2")[0] == (
        f"Changed the levels of {subject} to LEVEL 1 → LEVEL 2")
    assert edit(direction="up")[0] == f"Set the direction of {subject} to up"
    assert edit(direction="down", length_ft=12)[0] == (
        f"Edited {subject}: vertical length → 12 ft, direction → down")
    # a riser change beside another field is named too
    both = audit.updated_summary("fitting", base, {**base, "tag": "WS-1", "riser": {**base["riser"], "length_ft": 3}})
    assert "tag none → WS-1" in both and "vertical length → 3 ft" in both


def test_takeoff_hash_is_deterministic():
    from app.schemas import TakeoffLine, TakeoffSummary
    from datetime import datetime, timezone

    a = TakeoffLine(category="pipe", system="SAN", description='4" PVC', size_in=4, size_label='4"', quantity=10,
                    unit="LF", quantity_with_waste=11, by_sheet={"P1": 10})
    b = TakeoffLine(category="fitting", system="SAN", description="Tee", item_type="tee", quantity=2, unit="EA",
                    quantity_with_waste=2, by_sheet={"P1": 2})

    def t(lines, when):
        return Takeoff(project_id="p", generated_at=when, lines=lines, summary=TakeoffSummary())

    now = datetime.now(timezone.utc)
    h = approval.takeoff_hash(t([a, b], now))
    assert h == approval.takeoff_hash(t([b, a], datetime(2020, 1, 1, tzinfo=timezone.utc)))
    refs = a.model_copy(update={"item_refs": [{"sheet_id": "s", "sheet_label": "P1", "kind": "pipe", "id": "x"}]})
    assert approval.takeoff_hash(t([refs, b], now)) == h  # item ids are not quantities
    assert approval.takeoff_hash(t([a.model_copy(update={"quantity": 10.5}), b], now)) != h
    assert approval.takeoff_hash(t([a, b.model_copy(update={"by_sheet": {"P2": 2}})], now)) != h


# -------------------------------------------------------------------- traceability

def test_takeoff_lines_reference_their_items(client, analyzed):
    pid, sid = analyzed["pid"], analyzed["plan"]["id"]
    d = detail(client, sid)
    t = client.get(f"/api/projects/{pid}/takeoff").json()
    by_cat = {}
    for line in t["lines"]:
        by_cat.setdefault(line["category"], []).append(line)
    san = next(line for line in by_cat["pipe"] if line["system"] == "SAN")
    san_pipe = pipe_of(d, "SAN")
    assert san["item_refs"] == [{"sheet_id": sid, "sheet_label": "P1.0", "kind": "pipe", "id": san_pipe["id"]}]
    # every counted item is referenced exactly once per category, and only counted ones
    pipe_refs = [r["id"] for line in by_cat["pipe"] for r in line["item_refs"]]
    counted_pipes = {p["id"] for p in d["pipes"] if p["length_ft"]}
    assert sorted(pipe_refs) == sorted(counted_pipes)
    riser = pipe_of(d, "CW")  # NTS riser pipe: not in the takeoff, not referenced
    assert riser["id"] not in pipe_refs
    fitting_refs = {r["id"] for line in by_cat["fitting"] for r in line["item_refs"]}
    assert fitting_refs == {f["id"] for f in d["fittings"]}
    assert all(r["kind"] == "fitting" for line in by_cat["fitting"] for r in line["item_refs"])
    fixture_refs = [r for line in by_cat["fixture"] for r in line["item_refs"]]
    assert [r["id"] for r in fixture_refs] == [d["fixtures"][0]["id"]] and fixture_refs[0]["kind"] == "fixture"
    # hanger lines point at the pipes they were counted from
    hanger = next(line for line in by_cat["hanger"] if line["system"] == "SAN")
    assert [r["id"] for r in hanger["item_refs"]] == [san_pipe["id"]]


def _sheet(sid, number, *, included=True):
    return SheetOut(id=sid, project_id="p", document_id="d", page_index=0, sheet_number=number, width=100, height=100,
                    image_url="", thumb_url="", image_dpi=72, has_vector=True, is_raster=False, status="ready",
                    included=included, reviewed=True)


def test_build_takeoff_item_refs_follow_grouping():
    sheets = [_sheet("s1", "P1"), _sheet("s2", "P2"), _sheet("s3", "P3", included=False)]
    pipes = [
        PipeOut(id="a", sheet_id="s1", points=[(0, 0), (10, 0)], system="SAN", size_in=4, length_ft=10),
        PipeOut(id="b", sheet_id="s2", points=[(0, 0), (10, 0)], system="SAN", size_in=4, length_ft=6),
        PipeOut(id="c", sheet_id="s2", points=[(0, 0), (10, 0)], system="VENT", size_in=2, length_ft=4),
        PipeOut(id="d", sheet_id="s3", points=[(0, 0), (10, 0)], system="SAN", size_in=4, length_ft=99),
        PipeOut(id="e", sheet_id="s1", points=[(0, 0), (10, 0)], system="SAN", size_in=4, length_ft=5, existing=True),
    ]
    fittings = [FittingOut(id="f1", sheet_id="s1", x=0, y=0, type="tee", system="SAN", size_in=4),
                FittingOut(id="f2", sheet_id="s2", x=0, y=0, type="tee", system="SAN", size_in=4)]
    t = compute.build_takeoff("p", sheets, pipes, fittings, [], ProjectSettings())
    san = next(line for line in t.lines if line.category == "pipe" and line.system == "SAN")
    assert [(r.id, r.sheet_label, r.kind) for r in san.item_refs] == [("a", "P1", "pipe"), ("b", "P2", "pipe")]
    tee = next(line for line in t.lines if line.category == "fitting")
    assert [r.id for r in tee.item_refs] == ["f1", "f2"] and tee.quantity == 2
    hangers = {line.system: [r.id for r in line.item_refs] for line in t.lines if line.category == "hanger"}
    assert hangers == {"SAN": ["a", "b"], "VENT": ["c"]}
    all_refs = {r.id for line in t.lines for r in line.item_refs}
    assert "d" not in all_refs and "e" not in all_refs  # excluded sheet, existing work left out
    with_existing = compute.build_takeoff("p", sheets, pipes, fittings, [], ProjectSettings(), include_existing=True)
    e_line = next(line for line in with_existing.lines if line.category == "pipe" and line.existing)
    assert [r.id for r in e_line.item_refs] == ["e"]
