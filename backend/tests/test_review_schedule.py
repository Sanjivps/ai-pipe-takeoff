"""Review flags on pipes the fixture-schedule check disputed: the takeoff's ``needs_review``
matches the viewer (``frontend/src/features/viewer/lib/review.ts``): changing the size
resolves the flag, an edit that keeps the drawn size does not, and the confidence the check
lowered never flags the pipe on its own."""
from __future__ import annotations

from types import SimpleNamespace

from app.takeoff.compute import needs_review

NOTE = 'Fixture schedule (P2.0): WC Sanitary / Waste 4"; drawn 3". Check the branch size.'


def _pipe(**kw):
    base = dict(status="auto", source="auto", system="SAN", size_in=3.0, confidence=0.55, notes=NOTE)
    base.update(kw)
    return SimpleNamespace(**base)


def test_unedited_mismatch_needs_review():
    assert needs_review("pipe", _pipe())


def test_size_changed_from_the_drawn_size_resolves_it():
    assert not needs_review("pipe", _pipe(status="edited", size_in=4.0))


def test_edit_keeping_the_drawn_size_stays_flagged():
    assert needs_review("pipe", _pipe(status="edited", system="VENT"))


def test_fractional_drawn_sizes():
    note = 'Fixture schedule (P2.0): LAV Domestic Cold Water 1/2"; drawn 1-1/2". Check the branch size.'
    assert needs_review("pipe", _pipe(status="edited", size_in=1.5, notes=note))
    assert not needs_review("pipe", _pipe(status="edited", size_in=0.5, notes=note))


def test_other_low_confidence_pipes_still_flagged():
    assert needs_review("pipe", _pipe(status="edited", size_in=4.0, notes=None))
    assert not needs_review("pipe", _pipe(status="verified"))


def test_verified_but_incomplete_items_stay_flagged():
    """'Verified' means complete: a verified pipe with no size, or a verified pipe or fitting
    with no system, stays up for review (the export still flags it)."""
    assert needs_review("pipe", _pipe(status="verified", size_in=None, notes=None))
    assert needs_review("pipe", _pipe(status="verified", system="UNKNOWN", notes=None))
    fitting = SimpleNamespace(status="verified", source="auto", system="UNKNOWN", confidence=0.9)
    assert needs_review("fitting", fitting)
    # Everything else a verify clears: low confidence, the schedule mismatch, an inferred size.
    assert not needs_review("pipe", _pipe(status="verified", notes="size from an identical labeled branch"))
    fixture = SimpleNamespace(status="verified", source="auto", type="other", confidence=0.3)
    assert not needs_review("fixture", fixture)

