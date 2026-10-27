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
* sloppy corners close the same way whatever else is on the sheet;
* dashed curved tubing (separate dashes along an arc) is one run with no fittings, also
  leaving an elbow-down symbol and ending on a floor drain's grate bar; dashed symbols,
  irregular strokes and straight dashed lines are not chained as tubing;
* a line broken tight around a pipe of another pen is one pipe; a vent 45 from a drain to a
  vent header is vent.

The synthetic generator draws the same conventions on whole sheets (RenderOptions
``fitting_end_ticks``, ``crossing_gap_pt``, ``elbow_down_style``, ``valve_handle_flags``,
``curved_tubing``).
"""
from __future__ import annotations

import math
from collections import Counter

import numpy as np
import pytest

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


# =========================================================================== dashed curved tubing

def _arc_pts(c, r, a0, a1, step=3.0):
    """Points of a circular arc (screen degrees, y down) about ``step`` apart."""
    n = max(2, int(math.ceil(abs(math.radians(a1 - a0)) * r / step)))
    return [(c[0] + r * math.cos(math.radians(a0 + (a1 - a0) * k / n)),
             c[1] - r * math.sin(math.radians(a0 + (a1 - a0) * k / n))) for k in range(n + 1)]


def _dashed(pb: PageBuilder, pts, style=CW, on=7.0, off=3.2, gaps=None):
    """Lay dashes along the polyline ``pts``, each dash its own little polyline (an exploded
    dashed curve, as the client's print draws trap-primer tubing). ``gaps``: one gap length
    per gap instead of ``off``. Returns the drawn length."""
    cum = [0.0]
    for a, b in zip(pts[:-1], pts[1:]):
        cum.append(cum[-1] + math.dist(a, b))

    def at(s):
        for k in range(len(pts) - 1):
            if s <= cum[k + 1] or k == len(pts) - 2:
                t = (s - cum[k]) / max(cum[k + 1] - cum[k], 1e-9)
                return (pts[k][0] + (pts[k + 1][0] - pts[k][0]) * t, pts[k][1] + (pts[k + 1][1] - pts[k][1]) * t)

    s, k, drawn = 0.0, 0, 0.0
    while s < cum[-1] - 1e-6:
        s1 = min(cum[-1], s + on)
        dash = [at(s)] + [p for p, c in zip(pts, cum) if s < c < s1] + [at(s1)]
        pb.add_polyline(dash, style)
        drawn += s1 - s
        s = s1 + (gaps[k % len(gaps)] if gaps else off)
        k += 1
    return cum[-1]


def _tubing(res: PipeDetectionResult):
    return [p for p in res.pipes if len(p.points) > 3]


def test_dashed_curved_tubing_is_one_run_with_no_fittings():
    """Trap-primer tubing drawn as separate short dashes along an arc (each dash a little
    polyline of its own): one run, its length the arc's, no elbows at its vertices, the label
    beside its top naming all of it."""
    pb = PageBuilder()
    pts = _arc_pts((300, 400), 90, 150, 30)
    length = _dashed(pb, pts)
    pb.add_line((100, 600), (400, 600), CW)  # the pen's other work, labelled: a cold-water pen
    res = _run(pb, [label(pb, '1/2"T', (300, 302)), label(pb, '1"CW', (170, 594.4)), label(pb, '1"CW', (330, 594.4))])
    assert _types(res) == Counter()
    (tube,) = _tubing(res)
    assert tube.system == "CW" and tube.size_in == 0.5
    assert abs(_length(res) - 300 - length) < 0.02 * length


def test_tubing_leaving_an_elbow_down_symbol_keeps_the_elbow_and_ends_quietly_at_a_drain():
    """The client's trap primer: a cold-water pipe turns down at an open C (elbow_90); two
    dashed arcs leave the symbol for two floor drains, each ending on a drain's grate bar.
    Still one elbow_90: the tubing starts at the primer under the symbol (not a tee), and it
    has no fitting where it meets the grate bar."""
    pb = PageBuilder()
    c = (300.0, 300.0)
    pb.add_line((300, 180), (300, 300), CW)
    _c_symbol(pb, c, 90.0)  # opening toward the pipe (north)
    west = _arc_pts((240.0, 270.0), 67.1, -26.6, -153.4)  # from the C to the west drain
    east = [(2 * c[0] - x, y) for x, y in west]  # and its mirror image to the east drain
    west[0] = (c[0] - 0.5, c[1] + 0.4)
    east[0] = (c[0] + 0.5, c[1] + 0.4)
    for arc in (west, east):
        _dashed(pb, arc)
        end = arc[-1]
        pb.add_polyline([(end[0] - 2.1, end[1] - 1.5), (end[0] + 2.1, end[1] - 1.5)], CW)  # grate bar
        pb.add_circle((end[0], end[1] - 2.5), 4.4, "w0.35|#000000||")
    labels = [label(pb, '1/2"CW', (305.6, 240), angle=90), label(pb, '1/2"T', (240, 345)),
              label(pb, '1/2"T', (360, 345))]
    res = _run(pb, labels)
    assert _types(res) == Counter({"elbow_90": 1}), _types(res)
    (f,) = res.fittings
    assert math.dist((f.x, f.y), c) < 1.5
    tubes = _tubing(res)
    assert len(tubes) == 2 and all(p.system == "CW" and p.size_in == 0.5 for p in tubes)


@pytest.mark.parametrize("on, off", [(4.0, 2.0), (7.0, 1.6), (3.0, 1.5), (7.0, 1.0)])
def test_tight_dash_gaps_are_tubing_too(on, off):
    """A tubing linetype whose gaps are within the snap tolerance (2.5 pt at text height 7):
    the graph joins the dashes by itself, so the chain needs no connector, but its dashes are
    still tubing (``member``), and the run has no fittings at the vertices where the dashes
    meet. Gaps at or under the join tolerance (3/1.5, 7/1.0) are dashes too, not one long
    stroke."""
    from app.pipeline.pipe_graph import Tolerances, dash_curve_links

    tol = Tolerances.build(H, 2.5, 36.0, 6.0)  # the pipeline's defaults
    assert off <= tol.snap
    pb = PageBuilder()
    length = _dashed(pb, _arc_pts((300, 400), 68, 150, 30), on=on, off=off)
    xy = np.array([(s.x1, s.y1, s.x2, s.y2) for s in pb.segments])
    path = np.array([s.path_id for s in pb.segments])
    links, _g, member = dash_curve_links(xy, np.zeros(len(xy), np.int64), path, tol)
    assert len(links) == 0 and member.all()
    pb.add_line((100, 600), (400, 600), CW)
    res = _run(pb, [label(pb, '1/2"T', (300, 322)), label(pb, '1"CW', (170, 594.4)), label(pb, '1"CW', (330, 594.4))])
    assert _types(res) == Counter(), _types(res)
    (tube,) = _tubing(res)
    assert tube.system == "CW" and tube.size_in == 0.5
    assert abs(_length(res) - 300 - length) < 0.02 * length


def test_dashed_symbols_and_irregular_strokes_are_not_chained_as_tubing():
    """Controls: a small dashed circle (a symbol), dashes along an arc whose gaps follow no
    pattern, and a straight dashed line drawn unevenly get no curve links."""
    from app.pipeline.pipe_graph import Tolerances, dash_curve_links

    tol = Tolerances.build(7.0, 1.2, 16.0, 2.0)

    def links(pb):
        xy = np.array([(s.x1, s.y1, s.x2, s.y2) for s in pb.segments])
        path = np.array([s.path_id for s in pb.segments])
        return len(dash_curve_links(xy, np.zeros(len(xy), np.int64), path, tol)[0])

    pb = PageBuilder()  # the real thing first: an arc of equal dashes is linked
    _dashed(pb, _arc_pts((300, 400), 90, 150, 30))
    assert links(pb) > 5
    pb = PageBuilder()  # a dashed circle 6 pt across
    _dashed(pb, _arc_pts((300, 400), 6, 0, 359), on=3.0, off=1.5)
    assert links(pb) == 0
    pb = PageBuilder()  # irregular gaps
    _dashed(pb, _arc_pts((300, 400), 90, 150, 30), gaps=[1.0, 6.0, 2.5, 8.0])
    assert links(pb) == 0
    pb = PageBuilder()  # a straight dashed line, each dash a degree or so off
    for k in range(12):
        a = (100 + 10.2 * k, 300.0 + 0.1 * (k % 2))
        pb.add_line(a, (a[0] + 7.0, 300.0 + 0.1 * ((k + 1) % 2)), CW)
    assert links(pb) == 0


# =========================================================================== narrow crossing breaks, vents

def test_a_line_broken_tight_around_a_pipe_of_another_pen_is_one_pipe():
    """A drain broken only 0.6 pt each side of a water pipe drawn over it (and, further
    on, broken from that crossing right up to its own label): one drain, its full length, no
    fitting. Control: two branches of the main's own pen drawn to its centre line are a cross."""
    pb = PageBuilder()
    pb.add_line((300, 100), (300, 500), CW)
    half = 0.35 + 0.6  # half the water pen plus the clear space
    pb.add_line((100, 300), (300 - half, 300), SAN)
    pb.add_line((300 + half, 300), (500, 300), SAN)
    pb.add_line((400, 100), (400, 500), CW)
    pb.add_line((100, 200), (400 - half, 200), SAN)  # broken from the crossing to its label
    pb.add_line((400 + 30, 200), (600, 200), SAN)
    labels = [label(pb, '4"S', (180, 294.4)), label(pb, '4"S', (450, 294.4)), label(pb, '1"CW', (305.6, 180), angle=90),
              label(pb, '1"CW', (405.6, 420), angle=90), label(pb, '3"S', (415, 200)), label(pb, '3"S', (200, 194.4))]
    from app.pipeline.pipe_network import PipelineSettings, _Detector

    det = _Detector(pb.page(), labels, [plan_view()], None, PipelineSettings())
    res = det.run()
    assert _types(res) == Counter(), _types(res)
    near = [nd for nd in range(det.graph.n_nodes) if math.dist(det.graph.nodes[nd], (300, 300)) < 3.0]
    assert near == [], "the drain passes under the water pipe: no junction node there"
    san = sum(math.dist(a, b) for p in res.pipes if p.system == "SAN" for a, b in zip(p.points[:-1], p.points[1:]))
    assert abs(san - 400.0 - 500.0) < 0.5, san
    pb = PageBuilder()  # control: a cross of one pen
    pb.add_line((300, 100), (300, 500), CW)
    pb.add_line((100, 300), (300, 300), CW)
    pb.add_line((300, 300), (500, 300), CW)
    res = _run(pb, [label(pb, '1"CW', (305.6, 180), angle=90), label(pb, '1/2"CW', (180, 294.4)),
                    label(pb, '1/2"CW', (420, 294.4))])
    assert _types(res) == Counter({"cross": 1})


def test_a_pipe_from_a_drain_to_a_vent_header_is_vent():
    """One pen for waste and vent: an unlabelled 45 degree pipe from a 4" drain up to a 2" vent
    header is vent (waste never runs into a vent), sized like its labelled twin. Control: an
    unlabelled branch between two drains stays waste."""
    pb = PageBuilder()
    pb.add_line((100, 400), (500, 400), SAN)  # 4" drain
    pb.add_line((360, 150), (360, 380), SAN)  # 2" vent header
    pb.add_line((300, 400), (360, 340), SAN)  # the unlabelled vent 45
    pb.add_line((480, 340), (420, 400), SAN)  # and its mirror image, drawn from the vent end
    pb.add_line((480, 150), (480, 380), SAN)
    pb.add_line((150, 400), (90, 460), SAN)  # one to a header drawn below the drain
    pb.add_line((90, 420), (90, 650), SAN)
    pb.add_line((200, 400), (260, 340), SAN)  # its labelled twin to a dead end
    pb.add_line((100, 600), (500, 600), SAN)  # control: a branch between two drains
    pb.add_line((100, 700), (500, 700), SAN)
    pb.add_line((250, 600), (250, 700), SAN)
    pb.add_line((700, 100), (700, 700), SAN)  # more vents in the same pen: the pen names no one system
    pb.add_line((800, 100), (800, 700), SAN)
    labels = [label(pb, '4"S', (150, 394.4)), label(pb, '4"S', (450, 394.4)), label(pb, '2"V', (365.6, 200), angle=90),
              label(pb, '2"V', (225, 365), angle=-45), label(pb, '4"S', (150, 594.4)), label(pb, '4"S', (150, 694.4))]
    labels += [label(pb, '2"V', (x + 5.6, y), angle=90) for x in (700, 800) for y in (200, 500)]
    labels += [label(pb, '2"V', (485.6, 200), angle=90), label(pb, '2"V', (95.6, 600), angle=90)]
    res = _run(pb, labels)
    for foot in ((300, 400), (420, 400), (150, 400)):
        (vent45,) = [p for p in res.pipes if math.dist(p.points[0], foot) < 1 or math.dist(p.points[-1], foot) < 1]
        assert vent45.system == "VENT" and vent45.size_in == 2.0, (foot, vent45.system, vent45.size_in)
    (ctl,) = [p for p in res.pipes if abs(p.points[0][0] - 250) < 1 and abs(p.points[-1][0] - 250) < 1]
    assert ctl.system == "SAN"
