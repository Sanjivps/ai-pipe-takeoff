"""Architectural background: walls, doors, column grid, dimensions, room tags.

Drawn thin and gray like an xref'd architectural background on an MEP sheet. All
inputs are plan model coordinates (feet). Background linework is registered as a
*soft* obstacle (annotation may cross it if needed); text is a hard obstacle.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Sequence

from .canvas import text_width
from .geom import Pt
from .layout import HARD, SOFT

if TYPE_CHECKING:
    from .context import ViewContext

ROOM_SIZE = 8.0
GRID_BUBBLE_R = 11.0


def wall(vc: "ViewContext", a: Pt, b: Pt, t: float = 0.42, *, cap_a: bool = True, cap_b: bool = True) -> None:
    """Wall centreline a->b of thickness t (ft): two faces plus end caps at free ends."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    nx, ny = -dy / L * t / 2, dx / L * t / 2
    a1, b1 = (a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny)
    a2, b2 = (a[0] - nx, a[1] - ny), (b[0] - nx, b[1] - ny)
    segs = [(vc.P(a1), vc.P(b1)), (vc.P(a2), vc.P(b2))]
    if cap_a:
        segs.append((vc.P(a1), vc.P(a2)))
    if cap_b:
        segs.append((vc.P(b1), vc.P(b2)))
    vc.segs(segs, "wall", obstacle=SOFT)


def walls_with_openings(vc: "ViewContext", a: Pt, b: Pt, openings: Sequence[tuple[float, float]],
                        t: float = 0.42) -> None:
    """A straight wall from a to b with door openings given as (start, end) distances (ft)."""
    L = math.hypot(b[0] - a[0], b[1] - a[1])
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    cuts = [0.0]
    for s0, s1 in sorted(openings):
        cuts += [s0, s1]
    cuts.append(L)
    for i in range(0, len(cuts), 2):
        s0, s1 = cuts[i], cuts[i + 1]
        if s1 - s0 > 0.05:
            wall(vc, (a[0] + ux * s0, a[1] + uy * s0), (a[0] + ux * s1, a[1] + uy * s1), t,
                 cap_a=i > 0, cap_b=i + 2 < len(cuts))


def exterior(vc: "ViewContext", x0: float, y0: float, x1: float, y1: float, t: float = 0.67) -> None:
    for inset in (0.0, t):
        vc.mpoly([(x0 + inset, y0 + inset), (x1 - inset, y0 + inset), (x1 - inset, y1 - inset),
                  (x0 + inset, y1 - inset)], "wall", closed=True, obstacle=SOFT)


def door(vc: "ViewContext", hinge: Pt, along: Pt, into: Pt, width: float = 3.0) -> None:
    """Door leaf (open 90 deg) and swing arc. ``along`` points from the hinge across the
    opening, ``into`` points into the room the door swings into (unit vectors)."""
    leaf_end = (hinge[0] + into[0] * width, hinge[1] + into[1] * width)
    vc.mline(hinge, leaf_end, "door", obstacle=SOFT)
    c = vc.P(hinge)
    r = vc.L(width)
    a0 = math.degrees(math.atan2(-into[1], into[0]))
    a1 = math.degrees(math.atan2(-along[1], along[0]))
    if a1 - a0 > 180:
        a1 -= 360
    if a0 - a1 > 180:
        a1 += 360
    vc.arc(c, r, a0, a1, "door", obstacle=SOFT)


def room_tag(vc: "ViewContext", at: Pt, name: str, number: str) -> None:
    c = vc.P(at)
    vc.text((c[0], c[1] - 2.0), name, ROOM_SIZE, anchor="c", valign="base", role="room")
    w = text_width(number, 6.5) + 6.0
    bx = (c[0] - w / 2, c[1] + 1.5, c[0] + w / 2, c[1] + 11.5)
    vc.poly([(bx[0], bx[1]), (bx[2], bx[1]), (bx[2], bx[3]), (bx[0], bx[3])], "room", closed=True,
            obstacle=HARD)
    vc.text((c[0], (bx[1] + bx[3]) / 2), number, 6.5, anchor="c", valign="mid", role="room")


def grid(vc: "ViewContext", xs: Sequence[tuple[str, float]], ys: Sequence[tuple[str, float]],
         x_range: tuple[float, float], y_range: tuple[float, float], over: float = 4.0) -> None:
    """Column grid: dash-dot lines with lettered / numbered bubbles (top and left)."""
    gap = GRID_BUBBLE_R / (vc.view.pts_per_ft or 1.0)
    for name, x in xs:
        top = (x, y_range[0] - over)
        vc.mline(top, (x, y_range[1] + over * 0.5), "grid", obstacle=SOFT)
        c = vc.P((x, y_range[0] - over - gap))
        vc.circle(c, GRID_BUBBLE_R, "gridtag", obstacle=HARD)
        vc.text(c, name, 9.0, anchor="c", valign="mid", role="grid")
    for name, y in ys:
        left = (x_range[0] - over, y)
        vc.mline(left, (x_range[1] + over * 0.5, y), "grid", obstacle=SOFT)
        c = vc.P((x_range[0] - over - gap, y))
        vc.circle(c, GRID_BUBBLE_R, "gridtag", obstacle=HARD)
        vc.text(c, name, 9.0, anchor="c", valign="mid", role="grid")


def feet_inches(ft: float) -> str:
    inches = int(round(ft * 12))
    return f"{inches // 12}'-{inches % 12}\""


def dim_string(vc: "ViewContext", stations: Sequence[float], fixed: float, *, horizontal: bool = True) -> None:
    """Chain dimension with architectural ticks; text centred above (left of) each span."""
    pts = [((s, fixed) if horizontal else (fixed, s)) for s in stations]
    vc.mline(pts[0], pts[-1], "dim", obstacle=SOFT)
    tick = 3.5
    for p in pts:
        c = vc.P(p)
        vc.poly([(c[0] - tick, c[1] + tick), (c[0] + tick, c[1] - tick)], "dim")
        ext = (c[0], c[1] + 6.0) if horizontal else (c[0] + 6.0, c[1])
        vc.poly([(c[0], c[1] - 6.0) if horizontal else (c[0] - 6.0, c[1]), ext], "dim")
    for s0, s1 in zip(stations, stations[1:]):
        mid = vc.P((((s0 + s1) / 2), fixed) if horizontal else (fixed, (s0 + s1) / 2))
        txt = feet_inches(s1 - s0)
        if horizontal:
            vc.text((mid[0], mid[1] - 3.0), txt, 7.0, anchor="c", valign="base", role="dim")
        else:
            vc.text((mid[0] - 3.0, mid[1]), txt, 7.0, anchor="c", valign="base", role="dim", angle=90.0)
