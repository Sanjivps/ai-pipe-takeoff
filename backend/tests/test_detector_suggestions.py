"""Symbol-detector finds are review suggestions until an estimator accepts them.

``raster_extract.add_detected_symbols`` marks every find of the trained symbol detector as a
suggestion (unless ``DETECTOR_AUTO_COUNT`` is on); they are stored with source ``"detector"``,
flagged for review, left out of the takeoff, counted once verified (or edited) and removed by
deleting them (fake pipeline, see tests/api_helpers.py).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api_helpers import make_pdf, standard_pipeline, upload, wait_job
from app import jobs
from app.main import create_app
from app.pipeline import orchestrator
from app.pipeline import raster_extract as rx
from app.pipeline.types import (
    DetectedFitting,
    DetectedFixture,
    PageData,
    ScaleInfo,
    SheetAnalysis,
    SheetMeta,
)
from app.services import persistence
from app.takeoff.compute import build_takeoff, is_suggestion, needs_review
from tests.takeoff_helpers import fitting, fixture, settings, sheet

SUGGESTED = {"suggestion": rx.SUGGESTION, "score": 0.9}


@pytest.fixture(autouse=True)
def _no_spa(monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path / "no-dist"))


@pytest.fixture()
def client(data_dir, monkeypatch):
    fp = standard_pipeline()
    fp.fixtures[0] = [
        DetectedFixture(bbox=(300, 300, 320, 320), type="water_closet", tag="WC", view_id=1),
        DetectedFixture(bbox=(500, 300, 520, 320), type="floor_drain", view_id=1, confidence=0.5,
                        source="detector", meta=dict(SUGGESTED)),
    ]
    fp.fittings[0] = [
        DetectedFitting(x=100, y=100, type="elbow_90", system="SAN", size_in=4.0, view_id=1),
        DetectedFitting(x=200, y=100, type="ball_valve", system="SAN", size_in=4.0, view_id=1, confidence=0.5,
                        meta={**SUGGESTED, "detector": "symbol_detector"}),
    ]
    fp.install(monkeypatch)
    with TestClient(create_app()) as c:
        yield c
    jobs.wait_all(10)
    jobs.shutdown(wait=True)


def _fixture_lines(takeoff: dict) -> dict[str, float]:
    return {ln["item_type"]: ln["quantity"] for ln in takeoff["lines"] if ln["category"] == "fixture"}


def _fitting_types(takeoff: dict) -> set[str]:
    return {ln["item_type"] for ln in takeoff["lines"] if ln["category"] == "fitting"}


def test_suggestions_are_stored_flagged_and_left_out_until_accepted(client):
    pid = client.post("/api/projects", json={"name": "Scan"}).json()["id"]
    body = upload(client, pid, make_pdf(2)).json()
    assert wait_job(client, body["job"]["id"])["status"] == "done"
    plan = client.get(f"/api/projects/{pid}/sheets").json()[0]
    detail = client.get(f"/api/sheets/{plan['id']}").json()

    drain = next(f for f in detail["fixtures"] if f["type"] == "floor_drain")
    valve = next(f for f in detail["fittings"] if f["type"] == "ball_valve")
    assert (drain["source"], drain["status"]) == ("detector", "auto")
    assert (valve["source"], valve["status"]) == ("detector", "auto")
    wc = next(f for f in detail["fixtures"] if f["type"] == "water_closet")
    assert wc["source"] == "auto"

    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    assert _fixture_lines(takeoff) == {"water_closet": 1}
    assert "ball_valve" not in _fitting_types(takeoff)
    assert any("1 fixture suggestion from the symbol detector is not counted until accepted" in w
               for w in takeoff["warnings"])
    assert any("1 fitting suggestion" in w for w in takeoff["warnings"])

    # accept the drain (mark verified): counted; dismiss the valve (delete): gone
    r = client.patch(f"/api/fixtures/{drain['id']}", json={"status": "verified"})
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "detector"
    assert client.delete(f"/api/fittings/{valve['id']}").status_code == 204

    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    assert _fixture_lines(takeoff) == {"water_closet": 1, "floor_drain": 1}
    assert not any("suggestion" in w for w in takeoff["warnings"])
    detail = client.get(f"/api/sheets/{plan['id']}").json()
    assert all(f["type"] != "ball_valve" for f in detail["fittings"])


def test_bulk_update_never_accepts_suggestions(client):
    """A lasso selection followed by 'set system' must not count unreviewed suggestions: only an
    explicit verify accepts them."""
    pid = client.post("/api/projects", json={"name": "Scan bulk"}).json()["id"]
    body = upload(client, pid, make_pdf(2)).json()
    assert wait_job(client, body["job"]["id"])["status"] == "done"
    plan = client.get(f"/api/projects/{pid}/sheets").json()[0]
    detail = client.get(f"/api/sheets/{plan['id']}").json()
    drain = next(f for f in detail["fixtures"] if f["type"] == "floor_drain")
    valve = next(f for f in detail["fittings"] if f["type"] == "ball_valve")
    pipe = next(p for p in detail["pipes"] if p["system"] == "CW")

    r = client.post(f"/api/sheets/{plan['id']}/items/bulk", json={
        "op": "update", "pipe_ids": [pipe["id"]], "fitting_ids": [valve["id"]], "fixture_ids": [drain["id"]],
        "system": "SAN"})
    assert r.status_code == 200, r.text
    detail = client.get(f"/api/sheets/{plan['id']}").json()
    d = next(f for f in detail["fixtures"] if f["id"] == drain["id"])
    v = next(f for f in detail["fittings"] if f["id"] == valve["id"])
    p = next(x for x in detail["pipes"] if x["id"] == pipe["id"])
    assert (d["source"], d["status"]) == ("detector", "auto")
    assert (v["source"], v["status"], v["system"]) == ("detector", "auto", "SAN")
    assert (p["system"], p["status"]) == ("SAN", "edited")
    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    assert _fixture_lines(takeoff) == {"water_closet": 1}
    assert "ball_valve" not in _fitting_types(takeoff)
    assert any("1 fixture suggestion" in w for w in takeoff["warnings"])
    assert any("1 fitting suggestion" in w for w in takeoff["warnings"])

    # A no-op update leaves a verified item verified (nothing changed on it).
    client.patch(f"/api/pipes/{pipe['id']}", json={"status": "verified"})
    client.post(f"/api/sheets/{plan['id']}/items/bulk", json={"op": "update", "pipe_ids": [pipe["id"]], "system": "SAN"})
    assert next(x for x in client.get(f"/api/sheets/{plan['id']}").json()["pipes"]
                if x["id"] == pipe["id"])["status"] == "verified"

    r = client.post(f"/api/sheets/{plan['id']}/items/bulk", json={
        "op": "verify", "fitting_ids": [valve["id"]], "fixture_ids": [drain["id"]]})
    assert r.status_code == 200, r.text
    takeoff = client.get(f"/api/projects/{pid}/takeoff").json()
    assert _fixture_lines(takeoff) == {"water_closet": 1, "floor_drain": 1}
    assert "ball_valve" in _fitting_types(takeoff)
    assert not any("suggestion" in w for w in takeoff["warnings"])


def test_suggestion_rules_in_the_takeoff_engine():
    s = sheet()
    suggested = fixture(s.id, "floor_drain", None, source="detector")
    edited = fixture(s.id, "floor_drain", None, source="detector").model_copy(update={"status": "edited"})
    valve = fitting(s.id, "ball_valve", source="detector")
    assert is_suggestion(suggested) and is_suggestion(valve) and not is_suggestion(edited)
    assert needs_review("fixture", suggested) and needs_review("fitting", valve)
    # accepted (verified): no longer flagged
    verified = suggested.model_copy(update={"status": "verified"})
    assert not needs_review("fixture", verified)

    t = build_takeoff("p", [s], [], [valve], [suggested, edited], settings())
    assert [(ln.item_type, ln.quantity) for ln in t.lines if ln.category == "fixture"] == [("floor_drain", 1)]
    assert not [ln for ln in t.lines if ln.category == "fitting"]


def test_persistence_maps_suggestions_to_the_detector_source():
    fx = persistence.fixture_row("s", DetectedFixture(bbox=(0, 0, 10, 10), type="floor_drain", source="detector",
                                                      meta=dict(SUGGESTED)))
    ft = persistence.fitting_row("s", DetectedFitting(x=1, y=1, type="ball_valve", system="CW",
                                                      meta=dict(SUGGESTED)))
    plain = persistence.fixture_row("s", DetectedFixture(bbox=(0, 0, 10, 10), type="floor_drain", source="symbol"))
    assert (fx.source, ft.source, plain.source) == ("detector", "detector", "auto")
    assert fx.meta["detector"] == "detector" and fx.meta["suggestion"] == rx.SUGGESTION


@pytest.mark.parametrize("auto_count", [False, True])
def test_orchestrator_counts_detector_finds_only_with_auto_count(monkeypatch, auto_count):
    page = PageData(index=0, width=100, height=100, rotation=0, has_vector=True, is_raster=True, image="",
                    image_dpi=0, thumb="")
    monkeypatch.setenv("DETECTOR_AUTO_COUNT", "true" if auto_count else "false")
    from app.config import get_settings

    get_settings.cache_clear()
    seen = {}

    def fake_add(analysis, image_path, pg, *, suggest=True):
        seen["suggest"] = suggest
        return 0

    monkeypatch.setattr(orchestrator, "analyze_page",
                        lambda *a, **k: SheetAnalysis(meta=SheetMeta(), views=[], scale=ScaleInfo()))
    monkeypatch.setattr(rx, "add_detected_symbols", fake_add)
    try:
        orchestrator._analyze_any_page(page, SheetMeta(), None, None, [], lambda *a, **k: None,
                                       image_path="sheet.png")
    finally:
        get_settings.cache_clear()
    assert seen == {"suggest": not auto_count}
