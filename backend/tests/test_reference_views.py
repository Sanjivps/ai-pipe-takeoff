"""Reference-only views in the takeoff (app.schemas_views + app.takeoff.compute) and their
round trip through persistence: items counted elsewhere are shown but never counted twice."""
from __future__ import annotations

import pytest

from app.schemas import ViewOut
from app.schemas_views import (ViewReference, discipline_designator, fixture_repeats, normalize_sheet_number,
                               reference_view_ids)
from app.services.persistence import _views_json
from app.takeoff.compute import build_takeoff
from app.pipeline.types import ScaleInfo, View

from takeoff_helpers import QUARTER_INCH, fixture, pipe, settings, sheet


def _enlarged(vid: int, target: str = "P1.1", bbox=(500.0, 0.0, 800.0, 300.0)) -> ViewOut:
    return ViewOut(id=vid, bbox=bbox, kind="plan", scale=QUARTER_INCH,
                   reference=ViewReference(kind="enlarged", sheet=target, note="drawn enlarged on P1.1"))


def _plan(vid: int, bbox=(0.0, 0.0, 1200.0, 800.0), reference=None) -> ViewOut:
    return ViewOut(id=vid, bbox=bbox, kind="plan", scale=QUARTER_INCH, reference=reference)


def _sum(t, category: str) -> float:
    return sum(line.quantity for line in t.lines if line.category == category)


def test_enlarged_area_counts_only_when_its_sheet_is_out_of_the_takeoff():
    main = sheet("P1.0B", views=[_enlarged(0), _plan(1)])
    enlarged = sheet("P1.1", views=[_plan(0)])
    items = [pipe(main.id, 10.0, view_id=1), pipe(main.id, 4.0, view_id=0),  # 4 LF inside the callout
             pipe(enlarged.id, 5.0, view_id=0)]
    fx = [fixture(main.id, view_id=0), fixture(enlarged.id, view_id=0)]
    t = build_takeoff("p", [main, enlarged], items, [], fx, settings())
    assert _sum(t, "pipe") == pytest.approx(15.0) and _sum(t, "fixture") == 1
    # the enlarged plan left out: the main plan's own items count
    off = sheet("P1.1", id=enlarged.id, included=False, views=[_plan(0)])
    t = build_takeoff("p", [main, off], items, [], fx, settings())
    assert _sum(t, "pipe") == pytest.approx(14.0) and _sum(t, "fixture") == 1


def test_hand_drawn_items_in_a_reference_view_always_count():
    main = sheet("P1.0B", views=[_enlarged(0), _plan(1)])
    enlarged = sheet("P1.1", views=[_plan(0)])
    t = build_takeoff("p", [main, enlarged], [pipe(main.id, 4.0, view_id=0, source="manual")], [], [], settings())
    assert _sum(t, "pipe") == pytest.approx(4.0)


def test_duplicate_plan_repeats_only_the_fixtures_drawn_on_both():
    dup = ViewReference(kind="duplicate", view=0, items="fixtures", tags=["WC", "LV"], note="same rooms")
    s = sheet("P1.1", views=[_plan(0, bbox=(0, 0, 500, 400)), _plan(1, bbox=(500, 0, 1000, 400), reference=dup)])
    pipes = [pipe(s.id, 6.0, "CW", 0.5, view_id=0), pipe(s.id, 8.0, "SAN", 4.0, view_id=1)]
    fx = [fixture(s.id, "water_closet", "WC", view_id=0), fixture(s.id, "water_closet", "WC", view_id=1),
          fixture(s.id, "lavatory", "LV", view_id=0), fixture(s.id, "lavatory", "LV", view_id=1),
          fixture(s.id, "cleanout", "WCO", view_id=1),  # only on the waste plan: counts
          fixture(s.id, "floor_drain", None, view_id=1)]  # untagged symbol: repeats
    t = build_takeoff("p", [s], pipes, [], fx, settings())
    assert _sum(t, "pipe") == pytest.approx(14.0)  # both plans' pipe counts
    counts = {(ln.description.split(" ")[0], ln.tag): ln.quantity for ln in t.lines if ln.category == "fixture"}
    assert sum(counts.values()) == 3


def test_duplicate_plan_with_all_items():
    dup = ViewReference(kind="duplicate", view=0, items="all", note="same plan twice")
    s = sheet("P1.1", views=[_plan(0, bbox=(0, 0, 500, 400)), _plan(1, bbox=(500, 0, 1000, 400), reference=dup)])
    t = build_takeoff("p", [s], [pipe(s.id, 6.0, view_id=0), pipe(s.id, 6.0, view_id=1)], [],
                      [fixture(s.id, view_id=0), fixture(s.id, view_id=1)], settings())
    assert _sum(t, "pipe") == pytest.approx(6.0) and _sum(t, "fixture") == 1


def test_reference_view_ids_rules():
    views = [{"id": 0, "reference": {"kind": "enlarged", "sheet": "p-1.1", "items": "all"}},
             {"id": 1, "reference": {"kind": "duplicate", "view": 2, "items": "fixtures", "tags": ["wc"]}},
             {"id": 2, "reference": None},
             {"id": 3, "reference": {"kind": "enlarged", "sheet": "P1.0", "items": "all"}}]  # itself
    all_ids, fx = reference_view_ids(views, "P1.0", ["P1.0", "P1.1"])
    assert all_ids == frozenset({0}) and fx == {1: frozenset({"WC"})}
    assert reference_view_ids(views, "P1.0", ["P1.0"])[0] == frozenset()
    assert normalize_sheet_number(" p-1.1 ") == "P1.1"
    assert fixture_repeats(frozenset({"WC"}), "wc") and not fixture_repeats(frozenset({"WC"}), "WCO")
    assert fixture_repeats(frozenset({"WC"}), None) and fixture_repeats(None, "X")


def test_reference_survives_persistence_and_the_api_model():
    ref = {"kind": "enlarged", "sheet": "P1.1", "view": None, "items": "all", "tags": None, "note": "n"}
    stored = _views_json([View(0, (1.0, 2.0, 3.0, 4.0), "Enlarged plan area (see P1.1)", None, "plan",
                               ScaleInfo(pts_per_ft=18.0, source="text"), reference=ref),
                          View(1, (0.0, 0.0, 9.0, 9.0), "PLAN", "1", "plan", ScaleInfo())])
    assert stored[0]["reference"] == ref and stored[1]["reference"] is None
    out = ViewOut.model_validate(stored[0])
    assert out.reference is not None and out.reference.sheet == "P1.1"


def test_matchline_strip_is_reference_while_a_continuing_sheet_is_included():
    unnamed = [{"id": 0, "reference": None},
               {"id": 1, "reference": {"kind": "matchline", "sheet": None, "items": "all"}}]
    # no sheet named: another sheet with the same discipline letters continues the plan
    assert reference_view_ids(unnamed, "P1.0A", ["P1.0A", "P1.0B"])[0] == frozenset({1})
    assert reference_view_ids(unnamed, "P1.0A", ["P1.0A", "M1.0A"])[0] == frozenset()  # only another discipline
    assert reference_view_ids(unnamed, "P1.0A", ["P1.0A"])[0] == frozenset()  # the plan's only sheet
    named = [{"id": 1, "reference": {"kind": "matchline", "sheet": "P1.0B", "items": "all"}}]
    assert reference_view_ids(named, "P1.0A", ["P1.0A", "P1.0B"])[0] == frozenset({1})
    assert reference_view_ids(named, "P1.0A", ["P1.0A", "P1.1"])[0] == frozenset()  # P1.0B left out
    assert discipline_designator("MP-1.0") == "MP" and discipline_designator("101") == ""


def test_matchline_strip_counts_once_in_the_takeoff():
    strip = ViewReference(kind="matchline", sheet=None, note="beyond the matchline")
    a = sheet("P1.0A", views=[_plan(0), _plan(1, bbox=(1100.0, 0.0, 1200.0, 800.0), reference=strip)])
    b = sheet("P1.0B", views=[_plan(0)])
    items = [pipe(a.id, 10.0, view_id=0), pipe(a.id, 3.0, view_id=1), pipe(b.id, 7.0, view_id=0)]
    t = build_takeoff("p", [a, b], items, [], [], settings())
    assert _sum(t, "pipe") == pytest.approx(17.0)
    alone = build_takeoff("p", [a, sheet("P1.0B", id=b.id, included=False, views=[_plan(0)])], items, [], [],
                          settings())
    assert _sum(alone, "pipe") == pytest.approx(13.0)  # nothing continues it: the strip counts here
