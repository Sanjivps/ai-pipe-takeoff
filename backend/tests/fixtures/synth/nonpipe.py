"""Non-pipe linework drawn in a piping pen (Track C of docs/realset/PLAN.md).

Real sets printed through a PDF driver draw much that is not pipe with the pens the
piping uses, and draw every linetype as loose solid segments. Each convention below is a
:class:`~.styles.RenderOptions` switch (all off by default, so the committed variants
regenerate byte for byte); none of it is pipe, so the truth never changes, except for
the ``looped_header`` control, which is real (labelled) pipe that must stay:

* ``grid_exploded``: column-grid lines as loose dash and dot segments (no dash attribute).
* ``grid_beside_pipe``: an extra grid line (with its bubble) 2.4 pt beside a labelled pipe
  run, so a pipe label sits right next to it (P1.0A gas main).
* ``north_arrow_style="hatched"``: the view's north arrow as straight segments (circle as a
  polygon, arrow outline, hatch) in a piping pen.
* ``title_underline_in_pipe_pen``: the view-title bubble and underline in a piping pen.
* ``panel_outlines_in_pipe_pen``: electrical panels (narrow boxes with breaker ticks) in a
  piping pen against a wall (P1.0A office).
* ``equipment_outlines_in_pipe_pen``: the rooftop unit above P1.0A (curb outline, a crossed
  duct opening, two fans with blades) in the condensate pen, the condensate pipe starting
  inside it.
* ``legend_pens_collapsed``: every piping linetype drawn with one of two plain pens (0.5 pt
  water / gas / mechanical, 0.6 pt drainage), legend samples included.
* ``electrical_one_line_view``: an electrical one-line diagram view (switchboard, feeders,
  breakers, panels, ratings) on M1.0, its wiring in a piping pen.
* ``looped_header`` (control): a labelled looped cold-water header on P1.0A.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Sequence

from .canvas import _dash_pieces
from .geom import Pt
from .layout import HARD, SOFT
from .model import Label
from .styles import GRID_DASH, HIDDEN_DASH, Pen

if TYPE_CHECKING:
    from .context import SheetContext, ViewContext

DRAINAGE = ("SAN", "VENT", "STORM", "CD")


def collapsed_pen(system: str, base: Pen) -> Pen:
    """The two plain pens of a print whose legend line types collapsed."""
    return Pen(0.6 if system in DRAINAGE else 0.5, (0.0, 0.0, 0.0), base.dashes, base.layer)


def polygon(c: Pt, r: float, n: int = 24) -> list[Pt]:
    """A circle as straight segments (how a PDF driver flattens it)."""
    return [(c[0] + r * math.cos(2 * math.pi * k / n), c[1] + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


# ----------------------------------------------------------------------------- grid

def grid_line(vc: "ViewContext", a: Sequence[float], b: Sequence[float]) -> None:
    """One grid line: dashed with the grid linetype, or (``grid_exploded``) its loose dash
    and dot pieces in the solid grid pen."""
    if not vc.opts.grid_exploded:
        vc.mline(a, b, "grid", obstacle=SOFT)
        return
    pen = vc.pen("grid")
    solid = Pen(pen.width, pen.color, (), pen.layer)
    pa, pb = vc.P(a), vc.P(b)
    vc.cv.lines(_dash_pieces([pa, pb], GRID_DASH), solid)
    vc.track_pts([pa, pb])
    vc.obs.add_polyline([pa, pb], SOFT)


def grid_beside(vc: "ViewContext", y_ft: float, x_range: tuple[float, float], name: str, over: float = 4.0) -> None:
    """An extra horizontal grid line at ``y_ft`` (model feet) with its bubble on the left."""
    from .arch import GRID_BUBBLE_R

    gap = GRID_BUBBLE_R / (vc.view.pts_per_ft or 1.0)
    grid_line(vc, (x_range[0] - over, y_ft), (x_range[1] + over * 0.5, y_ft))
    c = vc.P((x_range[0] - over - gap, y_ft))
    vc.circle(c, GRID_BUBBLE_R, "gridtag", obstacle=HARD)
    vc.text(c, name, 9.0, anchor="c", valign="mid", role="grid")


# ----------------------------------------------------------------------------- view title

def hatched_north_arrow(sc, c: Pt, r: float = 11.0) -> None:
    """North arrow drawn with straight segments in a piping pen: a polygon circle, the
    arrow outline through it and a hatched half."""
    pen = sc.opts.pen("pipe:SAN")
    cv = sc.cv
    cv.polyline(polygon(c, r), pen, closed=True)
    tip, left, right, foot = (c[0], c[1] - r - 3), (c[0] - 4.5, c[1] + r * 0.6), (c[0] + 4.5, c[1] + r * 0.6), \
        (c[0], c[1] + r * 0.25)
    cv.polyline([tip, right, foot, left], pen, closed=True)
    cv.line(tip, foot, pen)
    for k in range(1, 6):  # hatch of the right half, parallel to the base
        t = k / 6.0
        y = tip[1] + (right[1] - tip[1]) * t
        x_edge = tip[0] + (right[0] - tip[0]) * t
        cv.line((c[0], y), (x_edge, y), pen)
    cv.text((c[0] + r + 3, c[1] - r + 2), "N", 7.0, anchor="l", valign="mid", role="anno", bold=True)


def title_bubble_and_underline(sc, c: Pt, r: float, a: Pt, b: Pt) -> None:
    pen = sc.opts.pen("pipe:SAN")
    sc.cv.polyline(polygon(c, r), pen, closed=True)
    sc.cv.line(a, b, pen)


# ----------------------------------------------------------------------------- P1.0A

def panels(vc: "ViewContext", x_wall: float, ys: Sequence[tuple[float, float]], width: float = 0.45) -> None:
    """Electrical panels against a wall (model feet): narrow boxes with breaker ticks
    across them, drawn in the cold-water pen, and a panel name beside each."""
    pen = vc.pen("pipe:CW")
    for i, (y0, y1) in enumerate(ys):
        x0, x1 = x_wall - width, x_wall
        box = [vc.P((x0, y0)), vc.P((x1, y0)), vc.P((x1, y1)), vc.P((x0, y1))]
        vc.cv.polyline(box, pen, closed=True)
        n = int((y1 - y0) / 0.5)
        vc.cv.lines([(vc.P((x0, y0 + 0.5 * k)), vc.P((x1, y0 + 0.5 * k))) for k in range(1, n)], pen)
        vc.track_pts(box)
        vc.obs.add_polyline(box + box[:1], HARD)
        vc.text(vc.P((x0 - 0.6, (y0 + y1) / 2)), f"PANEL {'AB'[i % 2]}", 6.0, anchor="r", valign="mid", role="anno")


def rtu_in_pipe_pen(vc: "ViewContext", b: tuple[float, float, float, float]) -> list[Pt]:
    """Rooftop unit above (model feet box ``b``) in the condensate pen: the curb outline
    (hidden line, loose dashes when exploded), a crossed duct opening and two fans."""
    pen = vc.pen("pipe:CD")
    cv = vc.cv
    x0, y0, x1, y1 = b
    pts = [vc.P((x0, y0)), vc.P((x1, y0)), vc.P((x1, y1)), vc.P((x0, y1))]
    if vc.opts.exploded:
        cv.pipe(pts + pts[:1], Pen(pen.width, pen.color, HIDDEN_DASH, pen.layer))
    else:
        cv.polyline(pts, pen, closed=True)
    dx0, dy0, dx1, dy1 = x1 - 2.7, y0 + 0.5, x1 - 0.5, y0 + 2.7  # duct opening, crossed
    d = [vc.P((dx0, dy0)), vc.P((dx1, dy0)), vc.P((dx1, dy1)), vc.P((dx0, dy1))]
    cv.polyline(d, pen, closed=True)
    cv.lines([(d[0], d[2]), (d[1], d[3])], pen)
    for fc in ((x0 + 1.6, y1 - 1.4), (x1 - 1.6, y1 - 1.2)):  # fans with four blades
        c, r = vc.P(fc), vc.L(0.8)
        cv.polyline(polygon(c, r), pen, closed=True)
        cv.lines([(c, (c[0] + r * math.cos(a), c[1] + r * math.sin(a))) for a in (0.4, 2.0, 3.5, 5.1)], pen)
    vc.track_pts(pts)
    return pts


def looped_header(vc: "ViewContext", x0: float, y0: float, x1: float, y1: float) -> None:
    """Control: a real looped cold-water header (two labelled runs closing a rectangle)."""
    net = vc.net
    net.add("CW", 1.5, [(x0, y0), (x1, y0), (x1, y1)], name="cw_loop_a", labels=Label(pref=0.4, seg=0))
    net.add("CW", 1.5, [(x1, y1), (x0, y1), (x0, y0)], name="cw_loop_b", labels=Label(pref=0.5, seg=0))


# ----------------------------------------------------------------------------- M1.0

ONE_LINE_RATINGS = ("1200A", "3P", "208Y/120V", "3PH", "4W", "65KAIC")


def one_line(sc: "SheetContext", x: float, y: float, width: float) -> None:
    """An electrical one-line diagram: a switchboard, three feeders with breakers to
    three panels, ratings and conductor sizes; the wiring in the cold-water pen."""
    from .symbols import view_title

    vc = sc.view("ELECTRICAL ONE-LINE DIAGRAM", "detail", (x, y), number="2", scale_text="NONE")
    pen = sc.opts.pen("pipe:CW")
    cv = sc.cv
    sw = (x + 20.0, y + 10.0, x + width - 20.0, y + 46.0)  # main switchboard
    cv.rect(sw, pen)
    vc.track(sw)
    vc.text((sw[0] + 6.0, sw[1] + 14.0), "MDP 1200A 3P", 8.0, anchor="l", valign="base", role="anno")
    vc.text((sw[0] + 6.0, sw[1] + 28.0), "208Y/120V 3PH 4W 65KAIC", 8.0, anchor="l", valign="base", role="anno")
    cv.line(((sw[0] + sw[2]) / 2, y - 20.0), ((sw[0] + sw[2]) / 2, sw[1]), pen)  # service
    vc.text(((sw[0] + sw[2]) / 2 + 6.0, y - 8.0), "4 SETS 4#500KCMIL", 7.0, anchor="l", valign="base", role="anno")
    names = ("PANEL A", "PANEL B", "PANEL C")
    amps = ("225A", "100A", "100A")
    for k, (nm, amp) in enumerate(zip(names, amps)):
        fx = sw[0] + (sw[2] - sw[0]) * (k + 1) / 4.0
        bk = (fx - 6.0, sw[3] + 22.0, fx + 6.0, sw[3] + 34.0)  # breaker
        cv.line((fx, sw[3]), (fx, bk[1]), pen)
        cv.rect(bk, pen)
        cv.line((fx, bk[3]), (fx, bk[3] + 70.0), pen)
        pn = (fx - 30.0, bk[3] + 70.0, fx + 30.0, bk[3] + 100.0)
        cv.rect(pn, pen)
        vc.track(pn)
        vc.text((bk[2] + 4.0, bk[1] + 9.0), f"{amp} 3P", 7.0, anchor="l", valign="base", role="anno")
        vc.text((fx + 4.0, bk[3] + 40.0), "4#4/0 AWG", 6.5, anchor="l", valign="base", role="anno")
        vc.text(((pn[0] + pn[2]) / 2, (pn[1] + pn[3]) / 2), f"{nm} {amp}", 7.0, anchor="c", valign="mid",
                role="anno")
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, x, ext[3] + 34.0, "2", "ELECTRICAL ONE-LINE DIAGRAM", "NONE")
