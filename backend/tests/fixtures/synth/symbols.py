"""Plan symbols and annotation: fixture blocks, tags, keyed notes, view titles,
revision clouds, north arrows and notes blocks.

Fixture blocks are drawn in the plan's model space (feet) in a local frame attached to
the wall: ``a`` runs along the wall, ``b`` points from the wall into the room
(``facing``). Each block returns its connection points (``waste``, ``cw``, ``hw``,
``vent`` ...) in model space so the piping can be routed to them exactly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional, Sequence

from shapely.geometry import LineString, box

from .canvas import text_width
from .geom import BBox, Pt, bbox_of, bbox_union, dist, inflate
from .layout import HARD
from .model import FixtureRec

if TYPE_CHECKING:
    from .context import SheetContext, ViewContext

TAG_SIZE = 6.5  # pt, fixture tag text
FACING = {"S": (0.0, 1.0), "N": (0.0, -1.0), "E": (1.0, 0.0), "W": (-1.0, 0.0)}

# plan symbol key -> (FIXTURE_TYPES code, default tag)
FIXTURE_KINDS: dict[str, tuple[str, str]] = {
    "WC": ("water_closet", "WC"),
    "UR": ("urinal", "UR"),
    "LV": ("lavatory", "LV"),
    "FD": ("floor_drain", "FD"),
    "CO": ("cleanout", "CO"),
    "WCO": ("cleanout", "WCO"),
    "JS": ("mop_sink", "JS"),
    "SINK": ("sink", "SINK"),
    "EWC": ("drinking_fountain", "EWC"),
    "WH": ("water_heater", "WH"),
    "ET": ("expansion_tank", "ET"),
    "HU": ("humidifier", "HU"),
    "TP": ("trap_primer", "TP"),
    "HB": ("hose_bibb", "HB"),
    "RD": ("roof_drain", "RD"),
    "RP": ("backflow_preventer", "RP"),
}


class _Local:
    """Local wall frame -> model -> sheet, with bbox tracking."""

    def __init__(self, vc: "ViewContext", at: Pt, facing: str) -> None:
        self.vc = vc
        self.at = at
        self.f = FACING[facing]
        self.t = (self.f[1], -self.f[0])  # along the wall (local +a)
        self.boxes: list[BBox] = []

    def m(self, a: float, b: float) -> Pt:
        return (self.at[0] + a * self.t[0] + b * self.f[0], self.at[1] + a * self.t[1] + b * self.f[1])

    def s(self, a: float, b: float) -> Pt:
        return self.vc.P(self.m(a, b))

    def poly(self, ab: Sequence[tuple[float, float]], closed: bool = False, fill=None) -> None:
        pts = [self.s(a, b) for a, b in ab]
        self.vc.poly(pts, "fixture", closed=closed, fill=fill)
        self.boxes.append(bbox_of(pts))

    def rect(self, a0: float, b0: float, a1: float, b1: float) -> None:
        self.poly([(a0, b0), (a1, b0), (a1, b1), (a0, b1)], closed=True)

    def oval(self, a0: float, b0: float, a1: float, b1: float) -> None:
        p, q = self.s(a0, b0), self.s(a1, b1)
        bb = (min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1]))
        self.vc.oval(bb, "fixture")
        self.boxes.append(bb)

    def circle(self, a: float, b: float, r_ft: float, fill=None) -> None:
        c = self.s(a, b)
        r = self.vc.L(r_ft)
        self.vc.circle(c, r, "fixture", fill=fill)
        self.boxes.append((c[0] - r, c[1] - r, c[0] + r, c[1] + r))

    @property
    def bbox(self) -> BBox:
        return bbox_union(self.boxes)


@dataclass
class Fixture:
    rec: FixtureRec
    points: dict[str, Pt] = field(default_factory=dict)  # model-space connection points

    def __getitem__(self, key: str) -> Pt:
        return self.points[key]


def fixture(vc: "ViewContext", kind: str, at: Pt, facing: str = "S", *, tag: Optional[str] | bool = True,
            prefer: Optional[str] = None, max_dist: float = 34.0) -> Fixture:
    """Draw a plan fixture block at ``at`` (model ft, on the wall line) and register it."""
    ftype, default_tag = FIXTURE_KINDS[kind]
    lo = _Local(vc, at, facing)
    pts: dict[str, Pt] = {}
    if kind == "WC":
        lo.rect(-0.85, 0.0, 0.85, 0.72)  # tank
        lo.rect(-0.62, 0.12, 0.62, 0.30)  # tank lid line
        lo.oval(-0.62, 0.62, 0.62, 2.35)  # bowl
        lo.oval(-0.42, 0.95, 0.42, 2.15)  # seat opening
        pts = {"waste": lo.m(0.0, 1.30), "cw": lo.m(-0.55, 0.72), "vent": lo.m(0.55, 0.72)}
    elif kind == "UR":
        lo.poly([(-0.72, 0.0), (0.72, 0.0), (0.72, 0.55), (0.45, 1.15), (-0.45, 1.15), (-0.72, 0.55)], closed=True)
        lo.oval(-0.42, 0.20, 0.42, 0.95)
        pts = {"waste": lo.m(0.0, 0.60), "cw": lo.m(0.0, 0.10), "vent": lo.m(0.45, 0.30)}
    elif kind == "LV":
        lo.rect(-0.90, 0.0, 0.90, 1.55)
        lo.oval(-0.62, 0.38, 0.62, 1.32)
        lo.poly([(-0.25, 0.18), (0.25, 0.18)])
        pts = {"waste": lo.m(0.0, 0.85), "cw": lo.m(-0.40, 0.30), "hw": lo.m(0.40, 0.30), "vent": lo.m(0.0, 0.30)}
    elif kind == "FD":
        lo.circle(0.0, 0.0, 0.42)
        lo.poly([(-0.26, -0.26), (0.26, -0.26), (0.26, 0.26), (-0.26, 0.26)], closed=True)
        lo.poly([(-0.26, 0.0), (0.26, 0.0)])
        lo.poly([(0.0, -0.26), (0.0, 0.26)])
        pts = {"waste": lo.m(0.0, 0.0)}
    elif kind in ("CO", "WCO"):
        lo.circle(0.0, 0.0, 0.33)
        if kind == "CO":
            lo.circle(0.0, 0.0, 0.13, fill=lo.vc.pen("fixture").color)
        else:
            lo.poly([(-0.33, 0.0), (0.33, 0.0)])
        pts = {"waste": lo.m(0.0, 0.0)}
    elif kind == "JS":
        lo.rect(-1.10, 0.0, 1.10, 2.20)
        lo.rect(-0.88, 0.22, 0.88, 1.98)
        lo.circle(0.0, 1.10, 0.15)
        pts = {"waste": lo.m(0.0, 1.10), "cw": lo.m(-0.45, 0.15), "hw": lo.m(0.45, 0.15), "vent": lo.m(0.0, 0.15)}
    elif kind == "SINK":
        lo.rect(-1.45, 0.0, 1.45, 1.85)
        lo.rect(-1.28, 0.32, -0.08, 1.70)
        lo.rect(0.08, 0.32, 1.28, 1.70)
        lo.circle(-0.68, 1.05, 0.10)
        lo.circle(0.68, 1.05, 0.10)
        pts = {"waste": lo.m(0.0, 1.05), "cw": lo.m(-0.35, 0.16), "hw": lo.m(0.35, 0.16), "vent": lo.m(0.0, 0.16)}
    elif kind == "EWC":
        lo.poly([(-0.80, 0.0), (0.80, 0.0), (0.80, 1.05), (0.55, 1.35), (-0.55, 1.35), (-0.80, 1.05)], closed=True)
        lo.rect(-0.52, 0.25, 0.52, 1.05)
        lo.circle(0.0, 0.42, 0.09)
        pts = {"waste": lo.m(0.0, 0.70), "cw": lo.m(0.40, 0.12), "vent": lo.m(-0.40, 0.12)}
    elif kind == "WH":
        r = 1.15
        lo.circle(0.0, 0.0, r)
        lo.circle(0.0, 0.0, 0.92)
        pts = {"cw": lo.m(-0.5, math.sqrt(r * r - 0.25)), "hw": lo.m(0.5, math.sqrt(r * r - 0.25)),
               "gas": lo.m(0.0, -r), "hwr": lo.m(r, 0.0), "side": lo.m(-r, 0.0)}
    elif kind == "ET":
        lo.circle(0.0, 0.0, 0.45)
        lo.poly([(-0.30, 0.0), (0.30, 0.0)])
        pts = {"cw": lo.m(0.45, 0.0)}
    elif kind == "HU":
        lo.rect(-0.6, -0.6, 0.6, 0.6)
        lo.poly([(-0.6, -0.6), (0.6, 0.6)])
        pts = {"cw": lo.m(0.6, 0.0), "waste": lo.m(-0.6, 0.0)}
    elif kind == "TP":
        lo.rect(-0.38, -0.24, 0.38, 0.24)
        lo.poly([(-0.38, 0.0), (0.38, 0.0)])
        pts = {"cw": lo.m(0.0, -0.24), "out": lo.m(0.0, 0.24)}
    elif kind == "HB":
        lo.rect(-0.30, 0.0, 0.30, 0.35)
        lo.circle(0.0, 0.55, 0.18)
        pts = {"cw": lo.m(0.0, 0.0)}
    elif kind == "RD":
        lo.circle(0.0, 0.0, 0.75)
        lo.circle(0.0, 0.0, 0.45)
        for k in range(6):
            a = math.radians(30 + 60 * k)
            lo.poly([(0.45 * math.cos(a), 0.45 * math.sin(a)), (0.75 * math.cos(a), 0.75 * math.sin(a))])
        pts = {"waste": lo.m(0.0, 0.0)}
    elif kind == "RP":
        lo.rect(-0.9, -0.35, 0.9, 0.35)
        lo.poly([(-0.9, -0.35), (0.0, 0.35), (0.9, -0.35)])
        pts = {"in": lo.m(-0.9, 0.0), "out": lo.m(0.9, 0.0)}
    else:  # pragma: no cover - guarded by FIXTURE_KINDS
        raise KeyError(kind)
    rec = FixtureRec(type=ftype, tag=default_tag if tag is True else (tag or default_tag), bbox=lo.bbox,
                     view_index=vc.view.index)
    vc.add_fixture(rec, None if tag is False else rec.tag, prefer=prefer, max_dist=max_dist)
    return Fixture(rec, pts)


# ---------------------------------------------------------------------- tags
def tag_size(text: str, shape: str, second: Optional[str] = None) -> tuple[float, float]:
    w = text_width(text, TAG_SIZE)
    if shape == "hexagon":
        w2 = text_width(second or "", TAG_SIZE)
        return max(w, w2) + 14.0, 22.0
    if shape == "circle":
        d = max(w + 6.0, 12.0)
        return d, d
    return w + 9.0, 11.0


def draw_tag_shape(sc_or_vc, center: Pt, text: str, shape: str = "oval", second: Optional[str] = None,
                   role: str = "tag") -> BBox:
    """Draw a tag (oval / hexagon / circle with text) centred at ``center`` (sheet)."""
    cv = sc_or_vc.cv
    pen = sc_or_vc.opts.pen(role)
    w, h = tag_size(text, shape, second)
    x0, y0, x1, y1 = center[0] - w / 2, center[1] - h / 2, center[0] + w / 2, center[1] + h / 2
    if shape == "oval":
        r = h / 2
        cv.polyline([(x0 + r, y0), (x1 - r, y0)], pen)
        cv.polyline([(x0 + r, y1), (x1 - r, y1)], pen)
        cv.arc((x1 - r, center[1]), r, -90, 90, pen)
        cv.arc((x0 + r, center[1]), r, 90, 270, pen)
        cv.text(center, text, TAG_SIZE, anchor="c", valign="mid", role="tag")
    elif shape == "hexagon":
        k = h / 2
        cv.polyline([(x0, center[1]), (x0 + k * 0.6, y0), (x1 - k * 0.6, y0), (x1, center[1]), (x1 - k * 0.6, y1),
                     (x0 + k * 0.6, y1)], pen, closed=True)
        cv.polyline([(x0 + 0.5, center[1]), (x1 - 0.5, center[1])], pen)
        cv.text((center[0], center[1] - h / 4), text, TAG_SIZE, anchor="c", valign="mid", role="tag")
        cv.text((center[0], center[1] + h / 4), second or "", TAG_SIZE, anchor="c", valign="mid", role="tag")
    else:
        cv.circle(center, w / 2, pen)
        cv.text(center, text, TAG_SIZE, anchor="c", valign="mid", role="tag")
    return (x0, y0, x1, y1)


_DIRS = {"N": (0, -1), "NE": (1, -1), "E": (1, 0), "SE": (1, 1), "S": (0, 1), "SW": (-1, 1), "W": (-1, 0),
         "NW": (-1, -1)}


def place_and_draw_tag(vc: "ViewContext", text: str, target: BBox, *, shape: str = "oval",
                       second: Optional[str] = None, prefer: Optional[str] = None, max_dist: float = 34.0) -> BBox:
    """Find a clear spot next to ``target`` for a tag, draw it (with a leader if it
    sits away from the symbol) and register it as an obstacle. Returns the tag bbox."""
    w, h = tag_size(text, shape, second)
    cx, cy = (target[0] + target[2]) / 2, (target[1] + target[3]) / 2
    hw_t, hh_t = (target[2] - target[0]) / 2, (target[3] - target[1]) / 2
    order = list(_DIRS)
    if prefer:
        order.remove(prefer)
        order.insert(0, prefer)
    best = None
    gaps = [g for g in (3.0, 7.0, 12.0, 18.0, 26.0, 34.0, 44.0, 56.0) if g <= max_dist] or [3.0]
    for rank, dname in enumerate(order):
        dx, dy = _DIRS[dname]
        for gap in gaps:
            px = cx + dx * (hw_t + gap + w / 2)
            py = cy + dy * (hh_t + gap + h / 2)
            tb = (px - w / 2, py - h / 2, px + w / 2, py + h / 2)
            score = vc.obs.score(box(*inflate(tb, 0.8))) - gap * 0.05 - rank * (0.9 if prefer else 0.25)
            leader = _leader_between(tb, target) if gap > 9.0 else None
            if leader:
                hard, soft = vc.obs.hits(LineString(leader))
                score -= 1.6 * hard + 0.4 * soft
            if best is None or score > best[0]:
                best = (score, tb, leader)
    assert best is not None
    _, tb, leader = best
    center = ((tb[0] + tb[2]) / 2, (tb[1] + tb[3]) / 2)
    draw_tag_shape(vc, center, text, shape, second)
    vc.obs.add_box(inflate(tb, 1.0), HARD)
    vc.track(tb)
    if leader:
        vc.cv.line(leader[0], leader[1], vc.pen("leader"))
        vc.obs.add_polyline(leader, HARD)
    return tb


def _leader_between(tb: BBox, target: BBox) -> Optional[list[Pt]]:
    """Leader from the tag edge towards the target centre, stopping at the target bbox."""
    c1 = ((tb[0] + tb[2]) / 2, (tb[1] + tb[3]) / 2)
    c2 = ((target[0] + target[2]) / 2, (target[1] + target[3]) / 2)
    a = _clip_to_box_edge(c1, c2, tb)
    b = _clip_to_box_edge(c2, c1, target)
    if dist(a, b) < 3.0:
        return None
    return [a, b]


def _clip_to_box_edge(inside: Pt, toward: Pt, b: BBox) -> Pt:
    dx, dy = toward[0] - inside[0], toward[1] - inside[1]
    ts = []
    if dx:
        ts += [(b[0] - inside[0]) / dx, (b[2] - inside[0]) / dx]
    if dy:
        ts += [(b[1] - inside[1]) / dy, (b[3] - inside[1]) / dy]
    t = min((t for t in ts if t > 0), default=0.0)
    return (inside[0] + dx * t, inside[1] + dy * t)


# ---------------------------------------------------------------------- annotation
def arrow_leader(vc_or_sc, tail: Pt, tip: Pt, role: str = "leader") -> None:
    pen = vc_or_sc.opts.pen(role)
    vc_or_sc.cv.line(tail, tip, pen)
    L = dist(tail, tip)
    ux, uy = (tip[0] - tail[0]) / L, (tip[1] - tail[1]) / L
    base = (tip[0] - ux * 5.0, tip[1] - uy * 5.0)
    vc_or_sc.cv.polyline([tip, (base[0] - uy * 1.6, base[1] + ux * 1.6), (base[0] + uy * 1.6, base[1] - ux * 1.6)],
                         pen, closed=True, fill=pen.color)


def hexagon_pts(c: Pt, r: float) -> list[Pt]:
    return [(c[0] + r * math.cos(math.radians(a)), c[1] + r * math.sin(math.radians(a))) for a in range(0, 360, 60)]


def keyed_note(vc: "ViewContext", number: str, target: Pt, *, prefer: Pt = (26.0, -22.0), shape: str = "hexagon",
               prefix: str = "") -> BBox:
    """Keyed note: number in a hexagon (or ``shape='circle'``) with an arrow leader to
    ``target`` (sheet). ``prefix``: the discipline letters of a combined set's keys ('P'
    draws 'P1').

    The hexagon goes to the clearest spot around the target (``prefer`` = favourite
    offset); run it after labels are placed (``ViewContext.after_layout``)."""
    number = f"{prefix}{number}"
    r = 7.5
    pa = math.atan2(prefer[1], prefer[0])
    best = None
    for k in range(16):
        ang = pa + math.radians(22.5 * ((k + 1) // 2) * (1 if k % 2 else -1))
        for d in (30.0, 40.0, 52.0, 66.0):
            c = (target[0] + math.cos(ang) * d, target[1] + math.sin(ang) * d)
            b = (c[0] - r, c[1] - r, c[0] + r, c[1] + r)
            score = vc.obs.score(box(*inflate(b, 1.0))) - d * 0.03 - k * 0.15
            hard, soft = vc.obs.hits(LineString([c, target]).buffer(0.2))
            score -= 1.2 * max(0, hard - 1) + 0.3 * soft
            if best is None or score > best[0]:
                best = (score, c)
    assert best is not None
    c = best[1]
    if shape == "circle":
        vc.cv.circle(c, r, vc.pen("note"))
    else:
        vc.cv.polyline(hexagon_pts(c, r), vc.pen("note"), closed=True)
    vc.cv.text(c, number, 6.5 if len(number) < 3 else 5.5, anchor="c", valign="mid", role="note")
    L = dist(c, target)
    tail = (c[0] + (target[0] - c[0]) / L * r, c[1] + (target[1] - c[1]) / L * r)
    arrow_leader(vc, tail, target)
    b = (c[0] - r, c[1] - r, c[0] + r, c[1] + r)
    vc.track(b)
    vc.obs.add_box(b, HARD)
    vc.obs.add_polyline([tail, target], HARD)
    return b


def delta(sc_or_vc, c: Pt, rev: str = "1", side: float = 15.0) -> BBox:
    h = side * math.sqrt(3) / 2
    pts = [(c[0], c[1] - h * 2 / 3), (c[0] + side / 2, c[1] + h / 3), (c[0] - side / 2, c[1] + h / 3)]
    sc_or_vc.cv.polyline(pts, sc_or_vc.opts.pen("cloud"), closed=True)
    sc_or_vc.cv.text((c[0], c[1] + h * 0.08), rev, 6.5, anchor="c", valign="mid", role="anno")
    return bbox_of(pts)


def revision_cloud(vc: "ViewContext", poly: Sequence[Pt], delta_at: Pt, rev: str = "1") -> None:
    """Revision cloud + delta. Call BEFORE ``finish()`` so labels and tags avoid it."""
    vc.cv.cloud(poly, vc.pen("cloud"), bump=10.0)
    vc.track_pts(poly)
    ring = list(poly) + [poly[0]]
    for a, b in zip(ring, ring[1:]):
        vc.obs.add_polygon(_band(a, b, 6.0), HARD)
    db = delta(vc, delta_at, rev)
    vc.obs.add_box(inflate(db, 1.0), HARD)


def _band(a: Pt, b: Pt, half: float) -> list[Pt]:
    L = dist(a, b)
    nx, ny = -(b[1] - a[1]) / L * half, (b[0] - a[0]) / L * half
    return [(a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny), (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny)]


def north_arrow(sc_or_vc, c: Pt, r: float = 11.0) -> None:
    pen = sc_or_vc.opts.pen("anno")
    sc_or_vc.cv.circle(c, r, pen)
    sc_or_vc.cv.polyline([(c[0], c[1] - r - 3), (c[0] + 4.5, c[1] + r * 0.6), (c[0], c[1] + r * 0.25)], pen,
                         closed=True, fill=pen.color)
    sc_or_vc.cv.polyline([(c[0], c[1] - r - 3), (c[0] - 4.5, c[1] + r * 0.6), (c[0], c[1] + r * 0.25)], pen,
                         closed=True)
    sc_or_vc.cv.text((c[0] + r + 3, c[1] - r + 2), "N", 7.0, anchor="l", valign="mid", role="anno", bold=True)


def view_title(sc: "SheetContext", x: float, y: float, number: str, title: str, scale_text: str,
               *, north: bool = False) -> BBox:
    """View title: number bubble, underlined title and 'SCALE: ...' beneath.
    (x, y) = centre-left of the bubble."""
    r = 12.0
    c = (x + r, y)
    pen = sc.opts.pen("anno")
    in_pipe_pen = sc.opts.title_underline_in_pipe_pen
    if not in_pipe_pen:
        sc.cv.circle(c, r, pen)
    sc.cv.text(c, number, 11.0, anchor="c", valign="mid", role="anno", bold=True)
    tx = x + 2 * r + 6.0
    tb = sc.cv.text((tx, y - 2.0), title, 11.0, anchor="l", valign="base", role="anno", bold=True)
    w = text_width(title, 11.0, bold=True)
    if in_pipe_pen:
        from .nonpipe import title_bubble_and_underline

        title_bubble_and_underline(sc, c, r, (x + 2 * r, y + 2.0), (tx + w + 36.0, y + 2.0))
    else:
        sc.cv.polyline([(x + 2 * r, y + 2.0), (tx + w + 36.0, y + 2.0)], type(pen)(1.0, pen.color, (), pen.layer))
    sb = sc.cv.text((tx, y + 11.0), f"SCALE: {scale_text}", 6.5, anchor="l", valign="base", role="anno")
    boxes = [(x, y - r, x + 2 * r, y + r), tb, sb]
    if north and sc.opts.north_arrow_style == "hatched":
        from .nonpipe import hatched_north_arrow

        hatched_north_arrow(sc, (tx + w + 60.0, y))
        boxes.append((tx + w + 46.0, y - 15.0, tx + w + 80.0, y + 12.0))
    elif north:
        north_arrow(sc, (tx + w + 60.0, y))
        boxes.append((tx + w + 46.0, y - 15.0, tx + w + 80.0, y + 12.0))
    return bbox_union(boxes)


def wrap(text: str, size: float, width: float) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for wd in words:
        trial = f"{cur} {wd}".strip()
        if cur and text_width(trial, size) > width:
            lines.append(cur)
            cur = wd
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def notes_block(sc: "SheetContext", x: float, y: float, width: float, heading: str, items: Sequence[str],
                *, size: float = 6.0, numbered: bool = True, hexagons: bool = False, marker_prefix: str = "",
                keys: Optional[Sequence[str]] = None) -> float:
    """Heading (underlined, bold) + numbered wrapped items. Returns the y below the block.

    ``marker_prefix``: items keyed like a combined set's notes ('P1 LANDLORD SHALL ...');
    ``keys``: the item keys to print (default 1, 2, 3 ...), e.g. to leave one out."""
    pen = sc.opts.pen("anno")
    sc.cv.text((x, y), heading, 7.5, role="note", bold=True)
    sc.cv.polyline([(x, y + 2.0), (x + text_width(heading, 7.5, True), y + 2.0)], pen)
    yy = y + 14.0
    lead = size * 1.35
    for i, item in enumerate(items, 1):
        indent = 14.0
        key = str(keys[i - 1]) if keys is not None else str(i)
        if marker_prefix:
            sc.cv.text((x, yy), f"{marker_prefix}{key}", size, role="note")
            indent = 18.0
        elif hexagons:
            c = (x + 5.0, yy - size * 0.36)
            sc.cv.polyline(hexagon_pts(c, 5.2), sc.opts.pen("note"), closed=True)
            sc.cv.text(c, str(i), 5.0, anchor="c", valign="mid", role="note")
        elif numbered:
            sc.cv.text((x, yy), f"{i}.", size, role="note")
        for j, line in enumerate(wrap(item, size, width - indent)):
            sc.cv.text((x + indent, yy), line, size, role="note")
            yy += lead
        yy += lead * 0.45
    return yy
