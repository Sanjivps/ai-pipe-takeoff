"""Non-pipe linework drawn in piping pens (Track C of docs/realset/PLAN.md).

Hand-built pages for each rule of ``pipe_network`` / ``pipe_styles``, each with the
negative case where the rule must not fire:

* column-grid lines (a named bubble, a long line out of it) are never pipe and never take
  a pipe label's vote; a lone bubble is a keynote, not a grid;
* unlabelled closed figures (north arrows, panels, hatch) are dropped, a labelled loop of
  real pipe stays;
* a system that comes only from label votes, or from a collapsed legend, is weak;
* equipment outlines (boxes, crossed duct openings, circles, narrow panels) that piping runs
  into are dropped, boxes made by pipes crossing or teeing are not;
* a view's own title annotation (underline, north arrow) is not pipe;
* electrical one-line views are not traced.
The synthetic variants ``plan_nonpipe*`` / ``set_nonpipe`` exercise the same conventions on
whole sheets (tests/fixtures/synth/nonpipe.py).
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from app.pipeline.pipe_network import detect_pipes
from app.pipeline.pipe_styles import SegmentTable, grid_lines
from app.pipeline.types import Legend, LegendLineType, PipeDetectionResult, View
from tests.pipe_helpers import PageBuilder, analyze_variant, combine, label, plan_view, score_page, style_key

PEN = style_key(0.5)  # a piping pen shared with other linework
CW = style_key(0.7, "#1f3fbf")
CD = style_key(0.6, "#00706a")
GRID = style_key(0.25, "#7f7f7f")  # the grid pen: thin gray, dash-dot drawn as loose pieces
H = 7.0  # label text height of these pages


def _run(pb: PageBuilder, labels, views=None, legend=None) -> PipeDetectionResult:
    return detect_pipes(pb.page(), labels, views if views is not None else [plan_view()], legend)


def _length(res: PipeDetectionResult) -> float:
    return sum(math.dist(a, b) for p in res.pipes for a, b in zip(p.points[:-1], p.points[1:]))


def _polygon(c, r, n=24):
    return [(c[0] + r * math.cos(2 * math.pi * k / n), c[1] + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


def _dash_dot(pb: PageBuilder, a, b, style=GRID, dash=6.6, dot=1.6, gap=1.6) -> None:
    """A centre (dash-dot) line printed as loose pieces: dash, gap, dot, gap ..."""
    L = math.dist(a, b)
    u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
    t, k = 0.0, 0
    while t < L - 1e-9:
        seg = dash if k % 2 == 0 else dot
        t1 = min(L, t + seg)
        pb.add_line((a[0] + u[0] * t, a[1] + u[1] * t), (a[0] + u[0] * t1, a[1] + u[1] * t1), style)
        t = t1 + gap
        k += 1


def _grid(pb: PageBuilder, names_ys, x0=80.0, x1=900.0, r=9.0) -> None:
    """Horizontal grid lines with named bubbles on the left."""
    for name, y in names_ys:
        pb.add_circle((x0 - r, y), r, GRID)
        pb.add_text(name, (x0 - r, y), 9.0)
        _dash_dot(pb, (x0, y), (x1, y))


# =========================================================================== grid lines

def test_grid_line_beside_a_labelled_pipe_is_never_pipe():
    pb = PageBuilder()
    _grid(pb, [("A", 200.0), ("B", 400.0)])
    pb.add_line((150, 402.4), (850, 402.4), PEN)  # the real main, 2.4 pt from grid line B
    labels = [label(pb, '2"G', (500, 402.4 + 7.0)), label(pb, '2"G', (300, 397.0))]
    res = _run(pb, labels)
    assert [p.system for p in res.pipes] == ["GAS"]
    (gas,) = res.pipes
    assert all(abs(y - 402.4) < 0.01 for _x, y in gas.points)
    assert abs(_length(res) - 700.0) < 1.0


def test_a_pipe_drawn_along_a_grid_line_in_the_same_pen_stays():
    """One pen for the grid and the piping (a monochrome print): a solid pipe run lying on
    a dash-dot grid line is drawn over it, not one of the grid line's dashes."""
    pb = PageBuilder()
    for name, y in [("A", 200.0), ("B", 400.0)]:
        pb.add_circle((80.0 - 9.0, y), 9.0, PEN)
        pb.add_text(name, (80.0 - 9.0, y), 9.0)
        _dash_dot(pb, (80.0, y), (900.0, y), style=PEN)
    pb.add_line((300.0, 400.0), (520.0, 400.0), PEN)  # a 3" waste run along grid line B
    pb.add_line((520.0, 400.0), (520.0, 600.0), PEN)
    labels = [label(pb, '3"W', (420.0, 394.4)), label(pb, '3"W', (525.6, 500.0), angle=90)]
    res = _run(pb, labels)
    on_grid = sum(math.dist(a, b) for p in res.pipes for a, b in zip(p.points, p.points[1:])
                  if abs(a[1] - 400.0) < 0.5 and abs(b[1] - 400.0) < 0.5)
    assert on_grid >= 219.0
    assert all(p.system == "SAN" for p in res.pipes)
    assert abs(_length(res) - 420.0) < 2.0  # the grid lines' dashes are still not pipe


def test_grid_lines_come_in_families_a_lone_bubble_is_a_keynote():
    pb = PageBuilder()
    _grid(pb, [("A", 200.0), ("B", 400.0)])
    pb.add_circle((300.0, 600.0), 9.0, PEN)  # a lone keynote bubble ...
    pb.add_text("1", (300.0, 600.0), 9.0)
    pb.add_line((309.0, 600.0), (700.0, 600.0), PEN)  # ... with a pipe leaving it radially
    page = pb.page()
    xy, st = [], []
    keys = sorted(page.styles)
    for s in page.segments:
        xy.append((s.x1, s.y1, s.x2, s.y2))
        st.append(keys.index(s.style))
    n = len(xy)
    table = SegmentTable(np.array(xy), np.array(st), np.array([s.curve for s in page.segments]),
                         np.array([s.path_id for s in page.segments]), np.arange(n), keys,
                         np.zeros(n, bool), np.ones(n, bool))
    g = grid_lines(page, table, H)
    assert g.bubbles == 2 and keys[next(iter(g.pens))] == GRID
    grid_y = {round(table.xy[i, 1]) for i in np.flatnonzero(g.rows)}
    assert grid_y == {200, 400}  # the keynote's line is not a grid line
    dash, dot = g.pens[keys.index(GRID)]
    assert abs(dash - 6.6) < 0.2 and abs(dot - 1.6) < 0.2


# =========================================================================== closed figures

def _north_arrow(pb: PageBuilder, c, r=14.0, style=PEN) -> None:
    pb.add_polyline(_polygon(c, r), style, closed=True)
    tip, left, right, foot = (c[0], c[1] - r - 3), (c[0] - 6, c[1] + 0.6 * r), (c[0] + 6, c[1] + 0.6 * r), \
        (c[0], c[1] + 0.25 * r)
    pb.add_polyline([tip, right, foot, left], style, closed=True)
    pb.add_line(tip, foot, style)
    for k in range(1, 6):
        t = k / 6.0
        pb.add_line((c[0], tip[1] + (right[1] - tip[1]) * t), (tip[0] + (right[0] - tip[0]) * t,
                                                                 tip[1] + (right[1] - tip[1]) * t), style)


def test_unlabelled_closed_figures_are_dropped_a_labelled_loop_stays():
    pb = PageBuilder()
    _north_arrow(pb, (700.0, 600.0))  # loops of a symbol in the piping pen
    panel = [(500.0, 500.0), (508.0, 500.0), (508.0, 560.0), (500.0, 560.0)]  # panel with breaker ticks
    pb.add_polyline(panel, PEN, closed=True)
    for y in range(510, 560, 10):
        pb.add_line((500.0, y), (508.0, y), PEN)
    # a real looped header: a rectangle of pipe with its labels
    pb.add_polyline([(100.0, 100.0), (400.0, 100.0), (400.0, 200.0)], PEN)
    pb.add_polyline([(400.0, 200.0), (100.0, 200.0), (100.0, 100.0)], PEN)
    labels = [label(pb, '1 1/2"CW', (250.0, 94.4)), label(pb, '1 1/2"CW', (250.0, 194.4))]
    res = _run(pb, labels)
    assert {p.system for p in res.pipes} == {"CW"}
    assert abs(_length(res) - 800.0) < 1.0
    assert all(f.x < 450 for f in res.fittings) and len(res.fittings) == 4  # the loop's four elbows


def test_an_unlabelled_tree_in_a_legend_pen_stays():
    pb = PageBuilder()
    pb.add_line((100.0, 300.0), (600.0, 300.0), CW)
    pb.add_line((300.0, 300.0), (300.0, 250.0), CW)
    legend = Legend(line_types=[LegendLineType("CW", "DOMESTIC COLD WATER", (0, 0, 1, 1), CW)])
    res = _run(pb, [], legend=legend)
    assert {p.system for p in res.pipes} == {"CW"} and abs(_length(res) - 550.0) < 1.0


def test_a_system_from_label_votes_alone_is_weak():
    """Short unlabelled scraps of a pen whose system only labels gave are dropped; the same
    scraps of a pen the legend names are kept."""
    def page(legend):
        pb = PageBuilder()
        pb.add_line((100.0, 300.0), (600.0, 300.0), CW)
        labels = [label(pb, '1"CW', (300.0, 294.4)), label(pb, '1"CW', (500.0, 294.4))]
        pb.add_line((800.0, 600.0), (830.0, 600.0), CW)  # an unlabelled scrap, 30 pt
        pb.add_line((830.0, 600.0), (830.0, 620.0), CW)
        return _run(pb, labels, legend=legend)

    assert len(page(None).pipes) == 1
    legend = Legend(line_types=[LegendLineType("CW", "DOMESTIC COLD WATER", (0, 0, 1, 1), CW)])
    assert len(page(legend).pipes) == 2


def test_a_collapsed_legend_does_not_make_a_pen_strong():
    """Legend samples of 4 or more systems on 2 pens or fewer (or 3 systems on one pen):
    the pen is pipe, but its unlabelled scraps need evidence of their own."""
    def page(lts):
        pb = PageBuilder()
        pb.add_line((100.0, 300.0), (600.0, 300.0), PEN)
        labels = [label(pb, '1"CW', (300.0, 294.4))]
        pb.add_line((800.0, 600.0), (830.0, 600.0), PEN)
        pb.add_line((830.0, 600.0), (830.0, 620.0), PEN)
        return _run(pb, labels, legend=Legend(line_types=lts))

    sam = style_key(0.6)
    collapsed = [LegendLineType(s, s, (0, 0, 1, 1), PEN) for s in ("CW", "HW", "HWR", "GAS")] + \
        [LegendLineType(s, s, (0, 0, 1, 1), sam) for s in ("SAN", "VENT")]
    assert len(page(collapsed).pipes) == 1
    assert len(page([LegendLineType(s, s, (0, 0, 1, 1), PEN) for s in ("CW", "HW", "HWR")]).pipes) == 1
    assert len(page([LegendLineType("CW", "CW", (0, 0, 1, 1), PEN)]).pipes) == 2


# =========================================================================== equipment outlines

def _box(pb, x0, y0, x1, y1, style=CD, cross=False):
    pb.add_polyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], style, closed=True)
    if cross:
        pb.add_line((x0, y0), (x1, y1), style)
        pb.add_line((x1, y0), (x0, y1), style)


def test_equipment_outlines_that_piping_runs_into_are_dropped():
    pb = PageBuilder()
    # rooftop unit: curb box, a crossed duct opening and a fan, all in the condensate pen
    _box(pb, 500.0, 300.0, 600.0, 360.0)
    _box(pb, 570.0, 305.0, 595.0, 330.0, cross=True)
    pb.add_polyline(_polygon((520.0, 345.0), 9.0), CD, closed=True)
    pb.add_line((300.0, 330.0), (500.0, 330.0), CD)  # condensate into the unit's side
    # a pump circle and a narrow panel box at the ends of the other branch
    pb.add_line((300.0, 330.0), (300.0, 500.0), CD)
    pb.add_polyline(_polygon((300.0, 512.0), 12.0), CD, closed=True)
    pb.add_line((300.0, 420.0), (380.0, 420.0), CD)
    _box(pb, 380.0, 400.0, 388.0, 440.0)
    labels = [label(pb, '3/4"CD', (400.0, 324.4)), label(pb, '3/4"CD', (305.6, 450.0), 90.0)]
    res = _run(pb, labels)
    assert {p.system for p in res.pipes} == {"CD"}
    assert abs(_length(res) - (200.0 + 170.0 + 80.0)) < 2.0  # the pipes keep their length ...
    assert all(f.x < 390 and f.y < 430 for f in res.fittings)  # ... and nothing in the outlines counts


def test_boxes_made_by_pipes_are_not_equipment():
    pb = PageBuilder()
    # a ladder: two parallel mains joined by two branches (tees), all labelled pipe
    pb.add_line((100.0, 300.0), (600.0, 300.0), PEN)
    pb.add_line((100.0, 360.0), (600.0, 360.0), PEN)
    pb.add_line((250.0, 300.0), (250.0, 360.0), PEN)
    pb.add_line((400.0, 300.0), (400.0, 360.0), PEN)
    # two pipes crossing two others (no junction at the crossings)
    pb.add_line((100.0, 600.0), (600.0, 600.0), CW)
    pb.add_line((100.0, 650.0), (600.0, 650.0), CW)
    pb.add_line((250.0, 550.0), (250.0, 700.0), CD)
    pb.add_line((330.0, 550.0), (330.0, 700.0), CD)
    labels = [label(pb, '2"CW', (500.0, 294.4)), label(pb, '1"CW', (500.0, 354.4)),
              label(pb, '1"CW', (150.0, 594.4)), label(pb, '1"CW', (150.0, 644.4)),
              label(pb, '3/4"CD', (255.6, 560.0), 90.0), label(pb, '3/4"CD', (335.6, 560.0), 90.0)]
    res = _run(pb, labels)
    assert abs(_length(res) - (2 * 500.0 + 2 * 60.0 + 2 * 500.0 + 2 * 150.0)) < 2.0


# =========================================================================== view annotation

def test_a_views_title_annotation_is_not_pipe():
    pb = PageBuilder()
    pb.add_line((100.0, 300.0), (800.0, 300.0), PEN)
    labels = [label(pb, '1"CW', (300.0, 294.4))]
    pb.add_text("PLUMBING PLAN", (400.0, 700.0), 11.0)
    pb.add_line((330.0, 708.0), (520.0, 708.0), PEN)  # title underline in the piping pen
    pb.add_line((540.0, 690.0), (548.0, 712.0), PEN)  # a north arrow's strokes beside it
    pb.add_line((548.0, 712.0), (556.0, 690.0), PEN)
    view = View(0, (50.0, 50.0, 1000.0, 750.0), "PLUMBING PLAN", "1", "plan", plan_view().scale,
                annotation=(320.0, 690.0, 525.0, 720.0))
    res = _run(pb, labels, views=[view])
    assert len(res.pipes) == 1 and abs(_length(res) - 700.0) < 1.0
    # without the annotation box the underline would be (unlabelled, long) pipe
    res2 = _run(pb, labels, views=[View(0, view.bbox, view.title, "1", "plan", view.scale)])
    assert len(res2.pipes) > 1


# =========================================================================== electrical views

def _one_line(pb: PageBuilder, x: float, y: float) -> None:
    pb.add_polyline([(x, y), (x + 300, y), (x + 300, y + 40), (x, y + 40)], PEN, closed=True)
    pb.add_text("MDP 1200A 3P", (x + 60, y + 15), 7.0)
    pb.add_text("208Y/120V 3PH 4W 65KAIC", (x + 120, y + 30), 7.0)
    for k in range(3):
        fx = x + 75 * (k + 1)
        pb.add_line((fx, y + 40), (fx, y + 160), PEN)
        pb.add_polyline([(fx - 30, y + 160), (fx + 30, y + 160), (fx + 30, y + 190), (fx - 30, y + 190)], PEN,
                        closed=True)
        pb.add_text(f"PANEL {'ABC'[k]} 225A", (fx, y + 175), 6.0)
        pb.add_text("4#4/0 AWG", (fx + 30, y + 100), 6.0)


def test_an_electrical_one_line_view_is_not_traced_for_piping():
    pb = PageBuilder()
    _one_line(pb, 100.0, 100.0)
    legend = Legend(line_types=[LegendLineType("CW", "CW", (0, 0, 1, 1), PEN)])
    view = View(0, (50.0, 50.0, 600.0, 400.0), "ELECTRICAL ONE-LINE DIAGRAM", "2", "other", plan_view().scale)
    res = _run(pb, [], views=[view], legend=legend)
    assert res.pipes == [] and res.fittings == []
    assert any("electrical" in w for w in res.warnings)


def test_an_untitled_view_of_ratings_and_gear_is_not_traced():
    pb = PageBuilder()
    _one_line(pb, 100.0, 100.0)
    for k in range(3):
        pb.add_text(f"20A 1P 120V #12 AWG {k}", (450.0, 120.0 + 12 * k), 6.0)
    legend = Legend(line_types=[LegendLineType("CW", "CW", (0, 0, 1, 1), PEN)])
    view = View(0, (50.0, 50.0, 600.0, 400.0), "DETAIL", "3", "detail", plan_view().scale)
    res = _run(pb, [], views=[view], legend=legend)
    assert res.pipes == [] and any("electrical" in w for w in res.warnings)


def test_a_plumbing_view_with_some_electrical_words_is_traced():
    pb = PageBuilder()
    _one_line(pb, 100.0, 100.0)
    pb.add_line((100.0, 500.0), (700.0, 500.0), PEN)
    labels = [label(pb, '1"CW', (300.0, 494.4))]
    res = _run(pb, labels, views=[plan_view((50.0, 50.0, 900.0, 700.0))])
    assert any(p.system == "CW" and abs(p.points[0][1] - 500.0) < 0.5 for p in res.pipes)
    assert not any("electrical" in w for w in res.warnings)


# =========================================================================== generated sheets

@pytest.mark.parametrize("name", ["plan_nonpipe", "plan_nonpipe_same", "set_nonpipe"])
def test_generated_sheets_with_nonpipe_linework(name):
    """None of the graphics is pipe; every real pipe (the looped header included) stays."""
    runs = analyze_variant(name)
    tot = combine([score_page(r) for r in runs])
    assert tot["recall"] >= 0.99, tot["recall"]
    assert tot["fp_ratio"] < 0.01, tot["fp_ratio"]
    assert abs(tot["lf_err"]) <= 0.01, tot["lf_err"]
    assert tot["sys_acc"] >= 0.99 and tot["size_acc"] >= 0.98
    if name == "set_nonpipe":  # the electrical one-line diagram on M1.0 is not traced
        m10 = next(r for r in runs if r.truth["sheet_number"] == "M1.0")
        assert any("electrical" in w for w in m10.result.warnings)
