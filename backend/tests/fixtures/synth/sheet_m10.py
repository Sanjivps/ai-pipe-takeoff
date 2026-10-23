"""M1.0 — MECHANICAL PLAN (building A, 1/4" = 1'-0").

Rectangular ductwork (parallel double lines 12-27 pt apart with size text such as
18x12), diffusers / grilles and three rooftop units — none of which is pipe — plus
the piping that IS counted: existing gas to the RTUs (with CFH loads) and condensate
drains (one existing, with its tonnage).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

from . import building_a
from .frame import frame
from .geom import Pt
from .layout import HARD, SOFT
from .model import Label
from .symbols import keyed_note, notes_block, view_title

if TYPE_CHECKING:
    from .context import SheetContext, ViewContext

SHEET_NUMBER = "M1.0"
TITLE = "MECHANICAL PLAN"
SCALE_TEXT = "1/4\" = 1'-0\""
PPF = 18.0
ORIGIN = (150.0, 190.0)

RTUS = {"1": (64.0, 25.5, 72.5, 31.0), "2": (14.0, 29.0, 22.5, 34.5), "3": (80.0, 9.0, 88.5, 14.5)}
NOTES = [
    "ALL DUCT DIMENSIONS SHOWN ARE INSIDE CLEAR DIMENSIONS (WIDTH x DEPTH, INCHES).",
    "EXISTING ROOFTOP UNITS TO REMAIN. CLEAN COILS AND REPLACE FILTERS PRIOR TO TURNOVER.",
    "GAS PIPING IS EXISTING TO REMAIN. LOADS SHOWN IN CFH FOR VERIFICATION ONLY.",
    "ROUTE CONDENSATE TO NEAREST ROOF DRAIN OR INDIRECT WASTE RECEPTOR WITH AIR GAP.",
]


def build(sc: "SheetContext") -> None:
    area = frame(sc, SHEET_NUMBER, [TITLE])
    vc = sc.view("MECHANICAL PLAN", "plan", ORIGIN, number="1", scale_text=SCALE_TEXT, pts_per_ft=PPF)
    building_a.background(vc, dims=True)
    for num, b in RTUS.items():
        _rtu(vc, num, b)

    # supply / return ductwork: (centreline, width ft, size text)
    _duct(vc, [(64.0, 28.0), (38.0, 28.0), (38.0, 39.5)], 1.5, "18x12")
    _duct(vc, [(54.0, 28.0), (54.0, 39.5)], 0.83, "10x8", tee=True)
    _duct(vc, [(46.0, 28.0), (46.0, 39.5)], 0.83, "10x8", tee=True)
    _duct(vc, [(68.0, 31.0), (68.0, 38.5)], 1.33, "16x10")
    _duct(vc, [(14.0, 31.5), (9.0, 31.5), (9.0, 43.0)], 1.17, "14x10")
    _duct(vc, [(19.0, 34.5), (19.0, 43.0)], 1.0, "12x8")
    _duct(vc, [(80.0, 12.0), (70.0, 12.0)], 0.67, "8x6")
    for c in ((38.0, 41.0), (54.0, 41.0), (46.0, 41.0), (9.0, 44.5), (19.0, 44.5), (68.8, 12.0)):
        _diffuser(vc, c, supply=True)
    _diffuser(vc, (68.0, 40.0), supply=False)

    net = vc.net
    net.add("GAS", 1.25, [(93.0, 22.6), (40.0, 22.6)], existing=True, riser_start=True, name="gas_main",
            labels=[Label(pref=0.3, extra="(306.0 CFH)"), Label(pref=0.85)])
    net.add("GAS", 1.0, [(40.0, 22.6), (20.0, 22.6), (20.0, 29.0)], existing=True, name="gas_rtu2",
            labels=Label(pref=0.4, seg=0, extra="(84.5 CFH)"))
    net.add("GAS", 1.0, [(68.0, 22.6), (68.0, 25.5)], existing=True, name="gas_rtu1",
            labels=Label(mode="leader", extra="(137.0 CFH)"))
    net.add("GAS", 1.0, [(84.0, 22.6), (84.0, 14.5)], existing=True, name="gas_rtu3",
            labels=Label(pref=0.5, extra="(84.5 CFH)"))
    net.add("CD", 0.75, [(16.0, 34.5), (16.0, 38.0), (4.0, 38.0)], existing=True, riser_end=True, name="cd_rtu2",
            labels=Label(pref=0.55, seg=1, extra="(7.5 TON)"))
    net.add("CD", 0.75, [(86.0, 9.0), (86.0, 4.0), (70.0, 4.0)], riser_end=True, name="cd_rtu3",
            labels=Label(pref=0.5, seg=1))

    def annotate() -> None:
        keyed_note(vc, "1", vc.P((93.0, 22.6)), prefer=(18.0, -24.0))
        keyed_note(vc, "2", vc.P((4.0, 38.0)), prefer=(-10.0, 28.0))

    vc.after_layout(annotate)
    vc.finish()
    ext = vc.view.extent
    assert ext is not None
    view_title(sc, ORIGIN[0], ext[3] + 34.0, "1", "MECHANICAL PLAN", SCALE_TEXT, north=True)
    x_notes = ORIGIN[0] + 96.0 * PPF + 46.0
    y = notes_block(sc, x_notes, area[1] + 40.0, area[2] - x_notes, "MECHANICAL GENERAL NOTES:", NOTES)
    y = notes_block(sc, x_notes, y + 18.0, area[2] - x_notes, "MECHANICAL PLAN NOTES:", [
        "EXISTING GAS METER AND REGULATOR TO REMAIN.",
        "EXISTING 3/4\" CONDENSATE DOWN TO EXISTING INDIRECT RECEPTOR. VERIFY OPERATION.",
    ], hexagons=True)
    if sc.opts.electrical_one_line_view:
        from .nonpipe import one_line

        one_line(sc, x_notes, y + 90.0, area[2] - x_notes)


def _rtu(vc: "ViewContext", num: str, b: tuple[float, float, float, float]) -> None:
    x0, y0, x1, y1 = b
    vc.mrect(x0, y0, x1, y1, "equip", obstacle=HARD)
    vc.mrect(x0 + 0.6, y0 + 0.6, x0 + 3.6, y1 - 0.6, "equip")
    for k in range(2):
        c = vc.P((x0 + 5.0 + 2.2 * k, (y0 + y1) / 2))
        vc.circle(c, vc.L(0.9), "equip")
        vc.poly([(c[0] - vc.L(0.9), c[1]), (c[0] + vc.L(0.9), c[1])], "equip")
    p0, p1 = vc.P((x0, y0)), vc.P((x1, y1))
    vc.tag("RTU", (p0[0], p0[1], p1[0], p1[1]), shape="hexagon", second=num, prefer="NE")


def _duct(vc: "ViewContext", center: Sequence[Pt], width_ft: float, size: str, *, tee: bool = False) -> None:
    """Double-line rectangular duct along a centreline (ft) with its size written inside."""
    h = width_ft / 2.0
    left: list[Pt] = []
    right: list[Pt] = []
    n = len(center)
    for i, p in enumerate(center):
        # offset each vertex along the bisector of its adjacent segments (mitred corners)
        dirs = []
        if i > 0:
            dirs.append((p[0] - center[i - 1][0], p[1] - center[i - 1][1]))
        if i < n - 1:
            dirs.append((center[i + 1][0] - p[0], center[i + 1][1] - p[1]))
        nx = ny = 0.0
        for dx, dy in dirs:
            L = (dx * dx + dy * dy) ** 0.5
            nx += -dy / L
            ny += dx / L
        L = (nx * nx + ny * ny) ** 0.5
        nx, ny = nx / L, ny / L
        scale = 1.0
        if len(dirs) == 2:
            d0 = dirs[0]
            l0 = (d0[0] ** 2 + d0[1] ** 2) ** 0.5
            scale = 1.0 / abs(nx * (-d0[1] / l0) + ny * (d0[0] / l0))
        left.append((p[0] + nx * h * scale, p[1] + ny * h * scale))
        right.append((p[0] - nx * h * scale, p[1] - ny * h * scale))
    vc.mpoly(left, "duct", obstacle=SOFT)
    vc.mpoly(right, "duct", obstacle=SOFT)
    if not tee:
        vc.mline(left[0], right[0], "duct")
    vc.mline(left[-1], right[-1], "duct")
    # size text on the longest segment, inside the duct
    best = max(range(n - 1), key=lambda i: abs(center[i + 1][0] - center[i][0]) + abs(center[i + 1][1] - center[i][1]))
    a, b = center[best], center[best + 1]
    mid = vc.P(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    vertical = abs(b[0] - a[0]) < abs(b[1] - a[1])
    vc.text(mid, size, 6.0, anchor="c", valign="mid", role="anno", angle=90.0 if vertical else 0.0)


def _diffuser(vc: "ViewContext", c: Pt, *, supply: bool) -> None:
    s = 1.0
    x0, y0, x1, y1 = c[0] - s, c[1] - s, c[0] + s, c[1] + s
    vc.mrect(x0, y0, x1, y1, "equip", obstacle=HARD)
    vc.mline((x0, y0), (x1, y1), "equip")
    if supply:
        vc.mline((x0, y1), (x1, y0), "equip")
