"""One count for "items need review": the approval's open issues read the takeoff's own figures.

The Approve dialog and "Before you export" show the takeoff's "N items still need review"
warning; the approval toast shows ``POST /approve``'s warnings, the sheet cards and the
viewer show the same number per sheet. Items the takeoff leaves out (items in riser / detail
views, existing work when it is not included) must not be counted by one and not the other;
a symbol-detector suggestion is not counted until accepted but waits for review everywhere.
"""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import db, jobs
from app.main import create_app
from app.models import Fitting, Fixture, Pipe, Project
from app.services import approval
from app.takeoff import compute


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


def _lead(pattern: str, warnings: list[str]) -> int:
    """The leading number of the one warning matching ``pattern``."""
    found = [w for w in warnings if re.search(pattern, w)]
    assert len(found) == 1, warnings
    return int(found[0].split()[0].replace(",", ""))


def test_approval_counts_what_the_takeoff_counts(client):
    pid = client.post("/api/projects", json={"name": "Counts"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    plan = client.get(f"/api/projects/{pid}/sheets").json()[0]
    with db.session_scope() as s:
        # a symbol-detector suggestion: not counted until accepted, but waiting for review
        s.add(Fixture(sheet_id=plan["id"], bbox=[400, 400, 420, 420], type="floor_drain", tag="FD",
                      confidence=0.5, source="detector", status="auto"))
        # existing pipe, left out while the project does not include existing work
        s.add(Pipe(sheet_id=plan["id"], points=[[100, 500], [280, 500]], system="SAN", size_in=4.0,
                   existing=True, length_ft=10.0, view_id=1, confidence=0.3))
        # an unsized pipe in the riser view (NTS): shown, not counted on this sheet
        s.add(Pipe(sheet_id=plan["id"], points=[[950, 100], [950, 400]], system="CW", size_in=None,
                   view_id=2, confidence=0.3))
        # and one counted plan pipe that needs review
        s.add(Pipe(sheet_id=plan["id"], points=[[100, 600], [280, 600]], system="UNKNOWN", size_in=2.0,
                   length_ft=10.0, view_id=1, confidence=0.3))

    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    in_takeoff = _lead(r"\bstill needs? review\b", takeoff["warnings"])
    assert in_takeoff == takeoff["summary"]["items_to_review"] >= 1

    # every flagged item on the included sheets (the old rule) is more: the test means something
    with db.session_scope() as s:
        _t, items = approval.default_takeoff(s, s.get(Project, pid))
        raw = sum(1 for kind, rows in (("pipe", items.pipes), ("fitting", items.fittings), ("fixture", items.fixtures))
                  for item in rows if compute.needs_review(kind, item))
    assert raw > in_takeoff

    body = client.post(f"/api/projects/{pid}/approve", json={}).json()
    assert _lead(r"\bstill needs? review\b", body["warnings"]) == in_takeoff
    assert _lead(r"\bnot marked reviewed\b", body["warnings"]) == _lead(r"\bnot marked reviewed\b", takeoff["warnings"])


def test_sheet_card_counts_what_the_takeoff_counts(client):
    """The sheet card's "need review" chip (``counts.needs_review``, in the sheet list and
    the sheet detail) is the takeoff's per-sheet number: riser-view items and excluded
    existing work are shown on the drawing but are not items to review; a suggestion waits
    for the estimator to accept or dismiss it, so it is. Including existing work brings the
    existing pipe in, on the card and in the takeoff alike."""
    pid = client.post("/api/projects", json={"name": "Cards"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    plan = client.get(f"/api/projects/{pid}/sheets").json()[0]
    before = plan["counts"]["needs_review"]
    with db.session_scope() as s:
        s.add(Fixture(sheet_id=plan["id"], bbox=[400, 400, 420, 420], type="floor_drain", tag="FD",
                      confidence=0.5, source="detector", status="auto"))
        s.add(Pipe(sheet_id=plan["id"], points=[[100, 500], [280, 500]], system="SAN", size_in=4.0,
                   existing=True, length_ft=10.0, view_id=1, confidence=0.3))
        s.add(Pipe(sheet_id=plan["id"], points=[[950, 100], [950, 400]], system="CW", size_in=None,
                   view_id=2, confidence=0.3))
        s.add(Pipe(sheet_id=plan["id"], points=[[100, 600], [280, 600]], system="UNKNOWN", size_in=2.0,
                   length_ft=10.0, view_id=1, confidence=0.3))

    def card() -> int:
        listed = next(s for s in client.get(f"/api/projects/{pid}/sheets").json() if s["id"] == plan["id"])
        detail = client.get(f"/api/sheets/{plan['id']}").json()
        assert listed["counts"]["needs_review"] == detail["sheet"]["counts"]["needs_review"]
        return listed["counts"]["needs_review"]

    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    assert card() == before + 2 == takeoff["summary"]["items_to_review"]

    settings = client.get(f"/api/projects/{pid}/settings").json()
    assert client.put(f"/api/projects/{pid}/settings", json={**settings, "include_existing": True}).status_code == 200
    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    assert card() == before + 3 == takeoff["summary"]["items_to_review"]


def test_riser_diagram_items_the_takeoff_counts_are_on_the_card(client):
    """On a single-storey job the takeoff counts a riser diagram's drop pieces (vertical pipe) and
    its riser-only fittings: their flags are items to review on the sheet card, in the sheet
    detail (``diagram_items`` tells the viewer which they are) and in the takeoff alike. A tee the
    plan shows (the top of the drop) still repeats the plans. With two named floors the plans'
    riser marks carry the vertical pipe and the diagram's items leave the count again."""
    pid = client.post("/api/projects", json={"name": "Diagram"}).json()["id"]
    r = upload(client, pid, make_pdf(2))
    assert wait_job(client, r.json()["job"]["id"])["status"] == "done"
    plan = client.get(f"/api/projects/{pid}/sheets").json()[0]
    before = plan["counts"]["needs_review"]
    riser_view = next(v["id"] for v in plan["views"] if v["kind"] == "riser")

    def drop(top, bottom, y, **kw):
        info = {"kind": "drop", "top": top, "bottom": bottom, "chain": 0, "span": list(y), "em": 3.0}
        return Fitting(sheet_id=plan["id"], x=950.0, y=sum(y) / 2, type="riser", system="VENT", view_id=riser_view,
                       meta={"riser": {**info, **kw.pop("riser", {})}}, **kw)

    with db.session_scope() as s:
        low = drop("overhead", "floor", (100.0, 300.0), size_in=2.0, confidence=0.5, riser={"order": 0})
        unsized = drop("floor", "below_slab", (300.0, 400.0), size_in=None, confidence=0.9, riser={"order": 1})
        cleanout = Fitting(sheet_id=plan["id"], x=950.0, y=200.0, type="tee", system="UNKNOWN", size_in=2.0,
                           view_id=riser_view, confidence=0.9)
        shown = Fitting(sheet_id=plan["id"], x=950.0, y=100.0, type="tee", system="UNKNOWN", size_in=2.0,
                        view_id=riser_view, confidence=0.9)
        s.add_all([low, unsized, cleanout, shown])
        s.flush()
        ids = {low.id, unsized.id, cleanout.id}

    def card() -> int:
        listed = next(s for s in client.get(f"/api/projects/{pid}/sheets").json() if s["id"] == plan["id"])
        detail = client.get(f"/api/sheets/{plan['id']}").json()
        assert listed["counts"]["needs_review"] == detail["sheet"]["counts"]["needs_review"]
        return listed["counts"]["needs_review"], set(detail["diagram_items"])

    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    assert card() == (before + 3, ids) and takeoff["summary"]["items_to_review"] == before + 3

    settings = client.get(f"/api/projects/{pid}/settings").json()
    levels = [{"name": "LEVEL 1", "elevation_ft": 0.0}, {"name": "LEVEL 2", "elevation_ft": 12.0}]
    assert client.put(f"/api/projects/{pid}/settings", json={**settings, "levels": levels}).status_code == 200
    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    assert card() == (before, set()) and takeoff["summary"]["items_to_review"] == before
