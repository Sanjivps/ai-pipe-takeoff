"""Fitting graph (Track D of docs/realset/PLAN.md): one hand-built page per drafting cause of
false or mistyped fittings, each with the control where the rule must not fire.

* fitting-end ticks are joint marks, never pipe; a short real stub (an arrester stub, a riser
  offset) stays pipe;
* a valve's handle flag beside the pipe is not pipe; a short branch touching the pipe is;
* two systems crossing, one drawn broken around the other, is no fitting; branches meeting
  a stack end to end stay a cross;
* small open arcs are symbols: an elbow-down "C" with the pipe into its centre is one
  elbow_90 (with or without an arrester stub beyond it), a pipe through a circle drawn as two
  brackets is a tee, a large filleted bend is still one elbow;
* a bend split by a joint stroke is one elbow; curved tubing drawn as a polyline has none;
* a size change at the tick just past a tee is that tee's reducing outlet, not a reducer;
* a point in two overlapping view boxes belongs to the view whose box holds it;
* sloppy corners close the same way whatever else is on the sheet.

The synthetic generator draws the same conventions on whole sheets (RenderOptions
``fitting_end_ticks``, ``crossing_gap_pt``, ``elbow_down_style``, ``valve_handle_flags``).
"""
from __future__ import annotations

import math
from collections import Counter

from app.pipeline.pipe_network import detect_pipes
from app.pipeline.types import PipeDetectionResult
from tests.pipe_helpers import PageBuilder, label, plan_view, style_key

CW = style_key(0.7, "#1f3fbf")
HW = style_key(0.7, "#bf1f1f")
SAN = style_key(1.4)
H = 7.0  # label text height of these pages


def _run(pb: PageBuilder, labels, views=None) -> PipeDetectionResult:
    return detect_pipes(pb.page(), labels, views if views is not None else [plan_view()])


def _types(res: PipeDetectionResult) -> Counter:
    return Counter(f.type for f in res.fittings)


def _length(res: PipeDetectionResult) -> float:
    return sum(math.dist(a, b) for p in res.pipes for a, b in zip(p.points[:-1], p.points[1:]))


def _tick(pb: PageBuilder, c, u, style=CW, half=1.4):
    """A tick across a pipe of direction ``u`` at ``c``."""
    pb.add_line((c[0] - u[1] * half, c[1] + u[0] * half), (c[0] + u[1] * half, c[1] - u[0] * half), style)


def _c_symbol(pb: PageBuilder, c, opening_deg, r=1.7, style=CW, n=9):
    """An open C round ``c`` whose opening faces ``opening_deg`` (screen degrees, y down)."""
    a0 = math.radians(opening_deg + 45.0)
    pts = [(c[0] + r * math.cos(a0 + k * math.radians(270.0) / (n - 1)),
            c[1] - r * math.sin(a0 + k * math.radians(270.0) / (n - 1))) for k in range(n)]
    pb.add_polyline(pts, style, curve=True)


# =========================================================================== ticks

def test_ticks_across_fitting_legs_are_joint_marks_not_pipe():
    """An elbow and a tee with a tick across each leg 2.9 pt out (as some offices draw every
    fitting): one elbow and one tee, the ticks bridge into no phantom pipe, the length is the
    pipes' own."""
    pb = PageBuilder()
    pb.add_line((100, 300), (400, 300), CW)  # main
    pb.add_line((400, 300), (400, 150), CW)  # elbow up at (400, 300)
    pb.add_line((250, 300), (250, 450), CW)  # tee down at (250, 300)
    for c, u in [((397.1, 300), (1, 0)), ((400, 297.1), (0, 1)), ((247.1, 300), (1, 0)), ((252.9, 300), (1, 0)),
                 ((250, 302.9), (0, 1))]:
        _tick(pb, c, u)
    # a second tee 6 pt along, its ticks in line with the first tee's: no ladder of phantoms
    pb.add_line((256, 300), (256, 200), CW)
    _tick(pb, (258.9, 300), (1, 0))
    labels = [label(pb, '1"CW', (170, 294.4)), label(pb, '1"CW', (405.6, 220), angle=90),
              label(pb, '1/2"CW', (255.6, 400), angle=90), label(pb, '1/2"CW', (261.6, 240), angle=90)]
    res = _run(pb, labels)
    assert _types(res) == Counter({"elbow_90": 1, "tee": 2})
    assert abs(_length(res) - (300 + 150 + 150 + 100)) < 1.0


def test_short_real_stubs_stay_pipe():
    """Controls: an arrester stub collinear with its pipe (shorter than a tick) and a 4 pt
    offset between two runs (shorter than a tick, ending on them, not crossing) are pipe."""
    pb = PageBuilder()
    pb.add_line((100, 300), (300, 300), CW)
    pb.add_line((300, 300), (301.2, 300), CW)  # 1.2 pt stub at the end (drawn as its own stroke)
    pb.add_line((100, 400), (300, 400), CW)  # a 4 pt offset (under a tick's length) between two runs
    pb.add_line((300, 400), (300, 404), CW)
    pb.add_line((300, 404), (500, 404), CW)
    labels = [label(pb, '1"CW', (170, 294.4)), label(pb, '1"CW', (170, 394.4)), label(pb, '1"CW', (420, 398.4))]
    res = _run(pb, labels)
    assert abs(_length(res) - (201.2 + 200 + 4 + 200)) < 1.0
    assert _types(res) == Counter({"elbow_90": 2})


# =========================================================================== valves

def test_valve_handle_flag_beside_the_pipe_is_not_pipe():
    """A ball valve drawn as two end ticks and an L-shaped handle flag beside the pipe (in the
    pipe's pen, not touching it): no fittings, no extra pipe. Control: a short branch that
    touches the pipe is pipe (a tee)."""
    pb = PageBuilder()
    pb.add_line((100, 300), (400, 300), CW)
    _tick(pb, (240, 300), (1, 0))
    _tick(pb, (246, 300), (1, 0))
    pb.add_polyline([(242, 298.6), (242, 297.2), (245.6, 297.2)], CW)  # the handle flag
    pb.add_line((320, 300), (320, 296.5), CW)  # control: a 3.5 pt branch touching the pipe
    pb.add_line((320, 296.5), (323, 296.5), CW)
    res = _run(pb, [label(pb, '1"CW', (170, 294.4))])
    assert _types(res) == Counter({"tee": 1, "elbow_90": 1})
    assert abs(_length(res) - (300 + 3.5 + 3)) < 1.0


# =========================================================================== crossings

def test_two_systems_crossing_with_a_broken_line_is_no_fitting():
    """Hot water drawn broken 1 pt each side of a cold-water main that runs through: a
    crossing, not a cross. Control: the same geometry with both pipes cold water stays a
    cross (a branch of one system on each side)."""
    for other, expect in ((HW, Counter()), (CW, Counter({"cross": 1}))):
        pb = PageBuilder()
        pb.add_line((100, 300), (400, 300), CW)
        pb.add_line((250, 150), (250, 298.6), other)
        pb.add_line((250, 301.4), (250, 450), other)
        sys_ = "HW" if other == HW else "CW"
        labels = [label(pb, '1"CW', (170, 294.4)), label(pb, f'1/2"{sys_}', (255.6, 220), angle=90),
                  label(pb, f'1/2"{sys_}', (255.6, 380), angle=90)]
        res = _run(pb, labels)
        assert _types(res) == expect, (other, _types(res))


# =========================================================================== symbols at pipe ends

def test_elbow_down_c_with_the_pipe_into_its_centre_is_one_elbow():
    """The pipe runs into the centre of an open C: the pipe turns down there (elbow_90 at
    the centre); with an arrester's short stub beyond the C, still one elbow_90; a small arc
    is never a pipe chord."""
    for stub in (False, True):
        pb = PageBuilder()
        pb.add_line((100, 300), (300, 300), CW)
        _c_symbol(pb, (300, 300), 180.0)  # opening toward the pipe (west)
        if stub:
            pb.add_line((302.0, 300), (304.3, 300), CW)
            pb.add_polyline([(304.3, 298.4), (307.3, 298.4), (307.3, 301.6), (304.3, 301.6)], CW, closed=True)
        res = _run(pb, [label(pb, '1/2"CW', (170, 294.4))])
        assert _types(res) == Counter({"elbow_90": 1}), (stub, _types(res))
        (f,) = res.fittings
        assert math.dist((f.x, f.y), (300, 300)) < 1.0


def test_pipe_through_a_circle_drawn_as_two_brackets_is_a_tee_down():
    """A tee with its outlet down drawn as two flattened brackets above and below a pipe
    that runs through: one tee. Control: the pipe without the symbol has no fitting."""
    for symbol in (True, False):
        pb = PageBuilder()
        pb.add_line((100, 300), (400, 300), CW)
        if symbol:
            pb.add_polyline([(248.8, 298.6), (249.4, 298.4), (250.0, 298.3), (250.6, 298.4), (251.2, 298.6)], CW)
            pb.add_polyline([(248.8, 301.4), (249.4, 301.6), (250.0, 301.7), (250.6, 301.6), (251.2, 301.4)], CW)
        res = _run(pb, [label(pb, '3/4"CW', (170, 294.4))])
        assert _types(res) == (Counter({"tee": 1}) if symbol else Counter()), (symbol, _types(res))


def test_curved_tubing_has_no_elbows_and_a_jointed_bend_is_one_elbow():
    """Flexible tubing drawn as a gently curving polyline: one run, no elbows. A 90 degree
    bend whose corner is cut by a 2 pt joint stroke: one elbow_90, not two elbow_other."""
    pb = PageBuilder()
    pts = [(100 + 12 * k, 300 - 40 * math.sin(math.radians(6 * k))) for k in range(16)]
    pb.add_polyline(pts, CW)
    pb.add_line((100, 500), (300, 500), CW)
    pb.add_line((300, 500), (302, 498), CW)  # the joint stroke across the corner
    pb.add_line((302, 498), (302, 300), CW)
    labels = [label(pb, '1/2"CW', (150, 300 - 40 * math.sin(math.radians(25)) - 6)),
              label(pb, '1"CW', (170, 494.4)), label(pb, '1"CW', (307.6, 400), angle=90)]
    res = _run(pb, labels)
    assert _types(res) == Counter({"elbow_90": 1})


def test_size_change_at_the_tick_past_a_tee_is_the_tees_reducing_outlet():
    """The main changes size at the joint tick just past a tee: the tick is no joint of the
    pipe, so the size changes at the tee (a reducing tee), with no reducer of its own.
    Control: a drawn joint (polyline end) far from any fitting is a reducer."""
    pb = PageBuilder()
    pb.add_line((100, 300), (400, 300), CW)
    _tick(pb, (252.9, 300), (1, 0))
    pb.add_line((250, 300), (250, 450), CW)
    pb.add_line((100, 500), (250, 500), CW)
    pb.add_line((250, 500), (400, 500), CW)  # control: a joint with no fitting near it
    labels = [label(pb, '2"CW', (170, 294.4)), label(pb, '1-1/2"CW', (330, 294.4)),
              label(pb, '1/2"CW', (255.6, 400), angle=90),
              label(pb, '2"CW', (170, 494.4)), label(pb, '1-1/2"CW', (330, 494.4))]
    res = _run(pb, labels)
    assert _types(res) == Counter({"tee": 1, "reducer": 1})
    tee = next(f for f in res.fittings if f.type == "tee")
    assert tee.size_in == 2.0 and tee.size2_in == 0.5
    red = next(f for f in res.fittings if f.type == "reducer")
    assert abs(red.y - 500) < 1e-6


# =========================================================================== views, order

def test_fitting_in_overlapping_view_boxes_belongs_to_the_box_that_holds_it():
    """A riser diagram's box overlaps the plan's by 3 pt: an elbow 0.2 pt below the plan's
    box (inside the riser box) is the riser view's, though within the plan's 1 pt slack."""
    pb = PageBuilder()
    pb.add_line((300, 620.2), (500, 620.2), CW)
    pb.add_line((300, 620.2), (300, 700), CW)
    plan = plan_view((0, 0, 1224, 620.0), vid=0)
    riser = plan_view((0, 617.0, 1224, 792), vid=1)
    res = _run(pb, [label(pb, '1"CW', (400, 614.6))], views=[plan, riser])
    (f,) = [f for f in res.fittings if f.type == "elbow_90"]
    assert f.view_id == 1


def test_sloppy_corners_close_the_same_way_whatever_else_is_drawn():
    """Two piece ends a little too far apart to snap, near a third: the result is the same
    with unrelated linework added elsewhere on the sheet (piece order shifts)."""
    def build(extra: int) -> Counter:
        pb = PageBuilder()
        for k in range(extra):
            pb.add_line((700 + 3 * k, 100), (700 + 3 * k, 160), HW)
        pb.add_line((100, 300), (297.6, 300), CW)
        pb.add_line((300, 302.4), (300, 450), CW)
        pb.add_line((302.2, 301.0), (330, 301.0), CW)
        res = _run(pb, [label(pb, '1"CW', (170, 294.4)), label(pb, '1"CW', (305.6, 380), angle=90)])
        return Counter((f.type, round(f.x), round(f.y)) for f in res.fittings)

    base = build(0)
    assert all(build(n) == base for n in (1, 5, 17))


def test_offset_of_two_gentle_bends_turning_back_keeps_its_fittings():
    """Two 22-1/2 degree bends 15 pt apart that bring the pipe back parallel (a rolling
    offset) are two fittings, not curved tubing (tubing curves the same way)."""
    pb = PageBuilder()
    d = math.radians(22.5)
    p2 = (300 + 15 * math.cos(d), 300 + 15 * math.sin(d))
    pb.add_polyline([(100, 300), (300, 300), p2, (p2[0] + 200, p2[1])], SAN)
    res = _run(pb, [label(pb, '4"SAN', (170, 293)), label(pb, '4"SAN', (420, p2[1] - 7))])
    assert sum(_types(res).values()) == 2
