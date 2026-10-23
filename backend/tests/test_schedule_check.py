"""Fixture connection schedule vs the branch sizes drawn: review flags, never changes."""
from __future__ import annotations

from app.pipeline import schedule_check as sc
from app.pipeline.types import (DetectedFitting, DetectedFixture, DetectedPipe, FixtureTagInfo, Legend, PageData,
                                ScaleInfo, TextSpan, View)

LEGEND = Legend(fixture_tags={
    "WC": FixtureTagInfo("WC", "water_closet", connections={"CW": 1.0, "SAN": 3.0, "VENT": 2.0}),
    "LV": FixtureTagInfo("LV", "lavatory", connections={"CW": 0.5, "HW": 0.5, "SAN": 2.0}),
})
VIEWS = [View(0, (0, 0, 1000, 800), "PLAN", kind="plan", scale=ScaleInfo(pts_per_ft=18.0)),
         View(1, (1000, 0, 2000, 800), "RISER", kind="riser", scale=ScaleInfo(nts=True)),
         View(2, (0, 800, 1000, 1600), "Enlarged plan area", kind="plan", scale=ScaleInfo(pts_per_ft=18.0),
              reference={"kind": "enlarged", "sheet": "P1.1"})]


def _span(i: int, text: str, x: float, y: float) -> TextSpan:
    return TextSpan(i, text, (x, y, x + 3.5 * len(text), y + 6), 6.0, 0.0)


def _setup():
    texts = [_span(1, '3/4"CW', 230, 92), _span(2, '3"W', 230, 192), _span(3, '1 1/4"CW', 120, 92)]
    page = PageData(0, 2000, 1600, 0, True, False, "", 150, "", texts=texts)
    main = DetectedPipe([(100, 100), (100, 400)], "CW", 1.25, view_id=0, label_ids=[3], confidence=0.95)
    wc_cw = DetectedPipe([(100, 100), (300, 100)], "CW", 0.75, view_id=0, label_ids=[1], confidence=0.95)
    wc_san = DetectedPipe([(100, 200), (300, 200)], "SAN", 3.0, view_id=0, label_ids=[2], confidence=0.95)
    lv_cw = DetectedPipe([(100, 300), (300, 300)], "CW", 0.5, view_id=0, confidence=0.82,
                         notes="size from the fixture connection schedule (LV)")
    pipes = [main, wc_cw, wc_san, lv_cw]
    fixtures = [DetectedFixture((305, 95, 325, 110), "water_closet", tag="WC", view_id=0),
                DetectedFixture((305, 195, 325, 210), "water_closet", tag="WC", view_id=0),
                DetectedFixture((305, 295, 325, 310), "lavatory", tag="LV", view_id=0)]
    return page, pipes, fixtures


def test_mismatch_is_flagged_not_changed():
    page, pipes, fixtures = _setup()
    checks = sc.check_connections(pipes, fixtures, LEGEND, VIEWS, "P2.0", page)
    by = {(c.fixture_tag, c.system, c.pipe_index): c for c in checks}
    assert set(by) == {("WC", "CW", 1), ("WC", "SAN", 2)}  # the LV branch's size came from the schedule
    bad = by[("WC", "CW", 1)]
    assert bad.mismatch and bad.schedule_size_in == 1.0 and bad.drawn_size_in == 0.75
    assert bad.reason == 'Fixture schedule (P2.0): WC Domestic Cold Water 1"; drawn 3/4". Check the branch size.'
    assert not by[("WC", "SAN", 2)].mismatch
    assert sc.flag_pipes(pipes, checks) == 1
    p = pipes[1]
    assert p.size_in == 0.75 and p.points == [(100, 100), (300, 100)]  # nothing changed but the flag
    assert p.confidence == sc.FLAG_CONFIDENCE and p.notes == bad.reason
    assert p.meta["schedule_checks"][0]["drawn_size_in"] == 0.75
    assert pipes[2].confidence == 0.95 and not pipes[2].meta
    assert sc.warning_for(1).startswith("1 branch size differs from the fixture connection schedule")
    assert sc.warning_for(0) is None


def test_label_far_from_the_fixture_is_not_a_drawn_branch_size():
    page, pipes, fixtures = _setup()
    # the main's label sits on its first segment; its free end reaches the LV tag at (315, 302)
    main = DetectedPipe([(100, 92), (100, 300), (300, 300)], "CW", 1.25, view_id=0, label_ids=[3])
    checks = sc.check_connections([main], fixtures[2:], LEGEND, VIEWS, None, page)
    assert checks == []


def test_riser_and_reference_views_are_not_checked():
    page, pipes, fixtures = _setup()
    for p in pipes:
        p.view_id = 2
    for f in fixtures:
        f.view_id = 2
    assert sc.check_connections(pipes, fixtures, LEGEND, VIEWS, None, page) == []
    for p in pipes:
        p.view_id = 1
    for f in fixtures:
        f.view_id = 1
    assert sc.check_connections(pipes, fixtures, LEGEND, VIEWS, None, page) == []


def test_no_schedule_no_checks():
    page, pipes, fixtures = _setup()
    assert sc.check_connections(pipes, fixtures, None, VIEWS) == []
    assert sc.check_connections(pipes, fixtures, Legend(), VIEWS) == []


def test_a_pipe_turning_up_at_a_riser_mark_is_a_stack_not_a_fixture_branch():
    """A labelled vent stack ending at its riser circle ('VS-1 / 3"V UP') right beside a
    lavatory: its free end is within reach of the LV tag, but it turns up to the next floor
    there, so it is not the lavatory's vent branch and is never compared with the schedule."""
    legend = Legend(fixture_tags={"LV": FixtureTagInfo("LV", "lavatory", connections={"VENT": 1.5})})
    page = PageData(0, 2000, 1600, 0, True, False, "", 150, "", texts=[_span(1, '3"V', 104, 150)])
    stack = DetectedPipe([(100, 100), (100, 300)], "VENT", 3.0, view_id=0, label_ids=[1], confidence=0.95)
    lv = [DetectedFixture((120, 290, 140, 305), "lavatory", tag="LV", view_id=0)]
    flagged = sc.check_connections([stack], lv, legend, VIEWS, None, page)
    assert [(c.fixture_tag, c.mismatch) for c in flagged] == [("LV", True)]  # without the riser mark
    riser = DetectedFitting(100.0, 302.0, "riser", "VENT", 3.0, view_id=0,
                            meta={"tag": "VS-1", "riser": {"note": '3"V UP', "kind": "turn"}})
    assert sc.check_connections([stack], lv, legend, VIEWS, None, page, risers=[riser]) == []
    far = DetectedFitting(100.0, 340.0, "riser", "VENT", 3.0, view_id=0)  # another riser, not at this end
    assert len(sc.check_connections([stack], lv, legend, VIEWS, None, page, risers=[far])) == 1


def test_minimum_sizes_flag_only_smaller_branches():
    """'PIPE SIZES SHOWN ARE MINIMUM': a branch drawn larger than scheduled is no mismatch,
    a smaller one still is."""
    page, pipes, fixtures = _setup()
    pipes[1].size_in = 1.25  # WC cold water drawn 1-1/4" against a 1" minimum
    pipes[2].size_in = 2.0  # WC waste drawn 2" against a 3" minimum
    legend = Legend(fixture_tags={k: FixtureTagInfo(v.tag, v.fixture_type, connections=dict(v.connections),
                                                    sizes_minimum=True) for k, v in LEGEND.fixture_tags.items()})
    by = {(c.fixture_tag, c.system): c for c in sc.check_connections(pipes, fixtures, legend, VIEWS, "P2.0", page)}
    assert not by[("WC", "CW")].mismatch
    assert by[("WC", "SAN")].mismatch and "minimum" in by[("WC", "SAN")].reason
    # the same sizes against an exact schedule are both mismatches
    exact = {(c.fixture_tag, c.system): c for c in sc.check_connections(pipes, fixtures, LEGEND, VIEWS, "P2.0", page)}
    assert exact[("WC", "CW")].mismatch and exact[("WC", "SAN")].mismatch
