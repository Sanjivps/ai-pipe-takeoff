"""What the review queue asks the estimator to look at (docs/realset/REVIEW_CHECK.md).

The reasons (``app.takeoff.compute.review_reasons``, the viewer's ``reviewReasons``) and which
flagged items are items to review (``counts_for_review``): every size the pipe network inferred,
fittings with no size, and on a single-storey job the riser-diagram items whose quantities the
takeoff counts (the drop marks behind its vertical pipe, the riser-only fittings), which the
review count lost when Wave 3 started counting them.
"""
from __future__ import annotations

import pytest
from takeoff_helpers import fitting, fixture, pipe, settings, sheet, view

from app.schemas_risers import LevelSetting, RiserInfo
from app.takeoff import vertical_drops
from app.takeoff.compute import (
    REVIEW_REASONS,
    ReviewScope,
    build_takeoff,
    blocking_review,
    counts_for_review,
    needs_review,
    review_reasons,
)

# ----------------------------------------------------------------------------- reasons

#: Every note app.pipeline.pipe_network writes for a size it did not read from a label.
INFERRED_NOTES = [
    "size from an identical labeled branch",
    "size from the fixture connection schedule (LV)",
    "size of the matching hot/cold connection at the same fixture",
    "typical WC connection size (not labeled)",
    "size assumed (not labeled): no larger than the pipe it branches from; system from the pipe it branches from",
]


@pytest.mark.parametrize("notes", INFERRED_NOTES)
def test_every_inferred_size_is_flagged_until_touched(notes):
    p = pipe("s", 4.0, "CW", 0.5).model_copy(update={"notes": notes})
    assert review_reasons("pipe", p) == ["inferred-size"]
    assert not needs_review("pipe", p.model_copy(update={"status": "edited"}))
    assert not needs_review("pipe", p.model_copy(update={"status": "verified"}))


@pytest.mark.parametrize("notes", [
    # a leader landing on a junction is scored and noted, but on the client set every such
    # pipe carried the label it names: flagging it would be noise
    "the label's leader points at a junction of several pipes: check which one it names",
    "existing: drawn in the existing-work line weight",
    "system from the pipe it branches from",  # a branch carries its main's system
    "new: drawn in the new-work line weight",
])
def test_notes_that_are_not_review_reasons(notes):
    assert review_reasons("pipe", pipe("s", 4.0, "CW", 0.5).model_copy(update={"notes": notes})) == []


def test_a_fitting_without_a_size_is_flagged_but_not_blocking():
    tee = fitting("s", "tee", "HWR", None)
    assert review_reasons("fitting", tee) == ["no-size"]
    assert not blocking_review("fitting", tee)  # a verify accepts it as drawn
    assert not needs_review("fitting", tee.model_copy(update={"status": "verified"}))
    assert not needs_review("fitting", fitting("s", "reducer", "CW", None, 1.0))  # one size read
    # a riser mark with no size gives vertical pipe with no size
    assert review_reasons("fitting", fitting("s", "riser", "ID", None)) == ["no-size"]


def test_reason_codes_match_the_viewer():
    """REVIEW_REASONS are the viewer's ReviewReason codes (frontend review.ts)."""
    seen = set()
    items = [("pipe", pipe("s", 1.0, "UNKNOWN", None)), ("fitting", fitting("s", "tee", "UNKNOWN", None)),
             ("fixture", fixture("s", "other", "TS")),
             ("pipe", pipe("s", 1.0, "CW", 0.5).model_copy(update={"notes": INFERRED_NOTES[0], "confidence": 0.3})),
             ("fitting", fitting("s", "tee", "CW", 1.0, source="detector").model_copy(update={"confidence": 0.3})),
             ("pipe", pipe("s", 1.0, "SAN", 3.0).model_copy(
                 update={"notes": 'Fixture schedule: WCO SAN 4"; drawn 3". Check the branch size.'}))]
    for kind, item in items:
        seen.update(review_reasons(kind, item))
    assert seen == set(REVIEW_REASONS)


# ----------------------------------------------------------------------------- riser diagrams

def _drop(sheet_id, top, bottom, *, chain=0, order=0, system="VENT", size=2.0, y=(10.0, 50.0), conf=0.9, **kw):
    f = fitting(sheet_id, "riser", system, size, x=100.0, y=sum(y) / 2, view_id=2)
    info = RiserInfo(kind="drop", top=top, bottom=bottom, chain=chain, order=order, span=list(y), em=3.0, **kw)
    return f.model_copy(update={"riser": info, "confidence": conf})


def _diagram(sheet_id):
    """One stack on a riser diagram: roof -> overhead -> floor -> below the slab, with a header
    tee at the top of its middle piece (shown on the plan), a cleanout tee half way down (riser
    only, no system read) and a stack-base bend (riser only)."""
    drops = [_drop(sheet_id, "roof", "overhead", order=0, y=(10, 20)),
             _drop(sheet_id, "overhead", "floor", order=1, y=(20, 40), conf=0.5),  # a DOWN WALL note's piece
             _drop(sheet_id, "floor", "below_slab", order=2, y=(40, 50), size=None)]
    shown = fitting(sheet_id, "tee", "UNKNOWN", 2.0, x=100.0, y=20.0, view_id=2)
    cleanout = fitting(sheet_id, "tee", "UNKNOWN", 2.0, x=100.0, y=30.0, view_id=2)
    base = fitting(sheet_id, "elbow_90", "SAN", 4.0, x=100.4, y=50.0, view_id=2)
    return drops, shown, cleanout, base


def test_riser_diagram_items_the_takeoff_counts_are_items_to_review():
    s = sheet("P1.1", views=[view(1), view(2, "riser")])
    drops, shown, cleanout, base = _diagram(s.id)
    fits = [*drops, shown, cleanout, base]
    items = vertical_drops.review_items(fits, include_existing=False)
    assert items == {d.id for d in drops} | {cleanout.id, base.id}  # not the tee the plan shows
    t = build_takeoff("p", [s], [], fits, [], settings())
    riser_only = {r.id for x in t.lines if x.basis == vertical_drops.FITTING_BASIS for r in x.item_refs}
    assert riser_only == {cleanout.id, base.id}  # the same rule as the takeoff's lines
    # flagged: the DOWN WALL piece (low confidence), the unsized piece, the cleanout tee (no system)
    assert t.summary.items_to_review == 3
    assert t.warnings[0].startswith("3 items still need review (P1.1: 3)")
    scope = ReviewScope(repeat_views=frozenset({2}), diagram_items=frozenset(items))
    assert counts_for_review("fitting", cleanout, scope) and not counts_for_review("fitting", shown, scope)
    assert not counts_for_review("fitting", cleanout, ReviewScope(repeat_views=frozenset({2})))


def test_multi_storey_jobs_count_no_diagram_items():
    """Two named floors: the plans' riser marks give the vertical pipe and the diagrams' pieces
    are left out, so their items are not items to review either."""
    s = sheet("P1.1", views=[view(1), view(2, "riser")])
    drops, shown, cleanout, base = _diagram(s.id)
    fits = [*drops, shown, cleanout, base]
    two = settings(levels=[LevelSetting(name="LEVEL 1", elevation_ft=0.0),
                           LevelSetting(name="LEVEL 2", elevation_ft=12.0)])
    assert vertical_drops.review_items_by_sheet([s], fits, two, {s.id}, False) == {}
    assert vertical_drops.review_items_by_sheet([s], fits, settings(), {s.id}, False) == {
        s.id: vertical_drops.review_items(fits, False)}
    assert build_takeoff("p", [s], [], fits, [], two).summary.items_to_review == 0


def test_existing_diagram_items_wait_for_existing_work():
    s = sheet("P1.1", views=[view(1), view(2, "riser")])
    old = _drop(s.id, "overhead", "floor", y=(20, 40), conf=0.5).model_copy(update={"existing": True})
    assert vertical_drops.review_items([old], include_existing=False) == frozenset()
    assert vertical_drops.review_items([old], include_existing=True) == {old.id}
    assert build_takeoff("p", [s], [], [old], [], settings()).summary.items_to_review == 0
    assert build_takeoff("p", [s], [], [old], [], settings(include_existing=True)).summary.items_to_review == 1
