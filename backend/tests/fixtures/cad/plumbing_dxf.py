"""A synthetic plumbing plan as a DXF (ezdxf), with exact ground truth.

The plan is *data* (pipe runs, fixtures, labels in model feet); the DXF is drawn from it
and the truth (LF per system/size, fittings by the same topology rules as the PDF
generator in ``tests/fixtures/synth/network.py``, fixtures with their tag ovals) is
computed from the very same data, then mapped to display space through the viewport.

AIA layers: P-SANR-PIPE, P-VENT-PIPE (dashed linetype), P-DOMW-CPIP, P-DOMW-HPIP,
P-FIXT (fixture blocks with an ATTRIB tag in an ELLIPSE), P-ANNO-TEXT (pipe labels as
TEXT: ``4"S``, ``3"W``, ``2"V``, ``3/4"CW``...), A-WALL, A-ANNO-TEXT, G-ANNO-TTLB.

Variants (``VARIANTS``):

* ``layout``      paper-space layout ``P1.01`` (ARCH D, inches) with one viewport at
                  1/4" = 1'-0", a view title, general notes (MTEXT) and a title block.
* ``model_only``  the same model space, no layout viewports (the extractor fits it on
                  a sheet); ``$LTSCALE`` 48 like a model-space drafter would set.
* ``junk``        ``layout`` plus things that must be ignored gracefully: pattern and
                  solid hatches, a linear DIMENSION, an IMAGE with a missing file, an
                  XREF, points, an XLINE, a layer that is off and a frozen layer with
                  pipe-like linework, a non-plotting layer.

Run ``python -m tests.fixtures.cad.plumbing_dxf OUT_DIR`` (from ``backend/``) to write
the files for a look in a CAD viewer.
"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Sequence

import ezdxf
from ezdxf.enums import TextEntityAlignment

VARIANTS = ("layout", "model_only", "junk")

SHEET_NUMBER = "P1.01"
SHEET_TITLE = "PLUMBING PLAN"
PAPER_W, PAPER_H = 36.0, 24.0  # inches, ARCH D
SCALE = 1.0 / 48.0  # paper inches per model inch (1/4" = 1'-0")
PPF = 18.0  # display points per foot at 1/4" = 1'-0"
VP_CENTER = (13.0, 13.5)  # paper inches
VP_SIZE = (22.0, 15.0)  # paper inches
VIEW_CENTER_FT = (30.0, 20.0)  # model feet shown at the viewport centre
LABEL_CAP_IN = 3.33  # model inches: ~5 pt cap height at 1/4" (7 pt font, like the PDF sets)
TAG_CAP_IN = 3.1
GAP_PAD_IN = 2.0
BREAK_IN = 2.5  # half-width of the break in the lower pipe at a crossing

LAYERS: dict[str, dict[str, Any]] = {
    "P-SANR-PIPE": {"color": 1, "lineweight": 50},
    "P-VENT-PIPE": {"color": 3, "lineweight": 35, "linetype": "PVENT"},
    "P-DOMW-CPIP": {"color": 5, "lineweight": 35},
    "P-DOMW-HPIP": {"color": 6, "lineweight": 35},
    "P-FIXT": {"color": 8, "lineweight": 25},
    "P-ANNO-TEXT": {"color": 7, "lineweight": 18},
    "A-WALL": {"color": 8, "lineweight": 35},
    "A-ANNO-TEXT": {"color": 7, "lineweight": 18},
    "G-ANNO-TTLB": {"color": 7, "lineweight": 35},
    "G-VPRT": {"color": 9, "lineweight": 18},
}
SYSTEM_LAYER = {"SAN": "P-SANR-PIPE", "VENT": "P-VENT-PIPE", "CW": "P-DOMW-CPIP", "HW": "P-DOMW-HPIP"}
TOKEN = {"SAN": "S", "VENT": "V", "CW": "CW", "HW": "HW"}
FIXTURE_TYPES = {"WC": "water_closet", "LV": "lavatory", "FD": "floor_drain"}

Pt = tuple[float, float]


@dataclass
class Run:
    name: str
    system: str
    size_in: float
    pts: list[Pt]  # model feet
    label_at: Optional[float] = 0.5  # fraction of run length for the label (None = no label)
    token: Optional[str] = None  # label system token override ('W' for waste)


@dataclass
class FixtureDef:
    kind: str
    at: Pt  # model feet
    rotation: float = 0.0  # degrees; 0 = symbol hangs down (-y) from the wall point


@dataclass
class Plan:
    runs: list[Run] = field(default_factory=list)
    fixtures: list[FixtureDef] = field(default_factory=list)


def plan() -> Plan:
    p = Plan()
    # ---------------------------------------------------------------- zone A: restroom
    for x in (5.0, 11.0, 17.0):
        p.fixtures.append(FixtureDef("WC", (x, 40.0)))
    p.fixtures.append(FixtureDef("FD", (22.0, 26.0)))
    p.runs.append(Run("san_main", "SAN", 4, [(2.0, 30.0), (28.0, 30.0), (28.0, 4.0)], 0.12))
    for i, x in enumerate((5.0, 11.0, 17.0)):
        p.runs.append(Run(f"san_wc{i + 1}", "SAN", 3, [(x, 38.7), (x, 30.0)], 0.3, token="W"))
    p.runs.append(Run("san_fd", "SAN", 2, [(22.0, 26.0), (22.0, 30.0)], 0.45, token="W"))
    p.runs.append(Run("vent_main", "VENT", 2, [(6.5, 38.5), (6.5, 34.0), (18.5, 34.0), (18.5, 38.5)], 0.62))
    p.runs.append(Run("vent_wc2", "VENT", 2, [(12.5, 38.5), (12.5, 34.0)], 0.5))
    # ---------------------------------------------------------------- zone B: domestic water
    for x in (36.0, 42.0):
        p.fixtures.append(FixtureDef("LV", (x, 40.0)))
    for x in (38.0, 44.0):
        p.fixtures.append(FixtureDef("LV", (x, 0.0), rotation=180.0))
    p.runs.append(Run("cw_main1", "CW", 1.0, [(58.0, 8.0), (58.0, 32.0), (46.0, 32.0)], 0.4))
    p.runs.append(Run("cw_main2", "CW", 0.75, [(46.0, 32.0), (34.0, 32.0)], 0.5))
    p.runs.append(Run("cw_lv1", "CW", 0.5, [(35.6, 32.0), (35.6, 38.4)], 0.5))
    p.runs.append(Run("cw_lv2", "CW", 0.5, [(41.6, 32.0), (41.6, 38.4)], 0.5))
    p.runs.append(Run("hw_main", "HW", 0.75, [(56.0, 4.0), (56.0, 12.0), (34.0, 12.0)], 0.55))
    p.runs.append(Run("hw_lv3", "HW", 0.5, [(37.6, 12.0), (37.6, 1.6)], 0.5))
    p.runs.append(Run("hw_lv4", "HW", 0.5, [(43.6, 12.0), (43.6, 1.6)], 0.5))
    return p


# ============================================================================ geometry

def _dist(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _polylen(pts: Sequence[Pt]) -> float:
    return sum(_dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def _point_at(pts: Sequence[Pt], s: float) -> tuple[Pt, int]:
    for i in range(len(pts) - 1):
        L = _dist(pts[i], pts[i + 1])
        if s <= L or i == len(pts) - 2:
            t = 0.0 if L == 0 else max(0.0, min(1.0, s / L))
            return (pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t), i
        s -= L
    return pts[-1], len(pts) - 2


def _sub_polyline(pts: Sequence[Pt], s0: float, s1: float) -> list[Pt]:
    out: list[Pt] = [_point_at(pts, s0)[0]]
    acc = 0.0
    for i in range(len(pts) - 1):
        acc += _dist(pts[i], pts[i + 1])
        if s0 < acc < s1:
            out.append(pts[i + 1])
    out.append(_point_at(pts, s1)[0])
    return out


def _subtract(s0: float, s1: float, gaps: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pieces = [(s0, s1)]
    for g0, g1 in sorted(gaps):
        nxt = []
        for a, b in pieces:
            if g1 <= a or g0 >= b:
                nxt.append((a, b))
                continue
            if g0 > a:
                nxt.append((a, g0))
            if g1 < b:
                nxt.append((g1, b))
        pieces = nxt
    return [(a, b) for a, b in pieces if b - a > 1e-6]


def _seg_intersection(a: Pt, b: Pt, c: Pt, d: Pt) -> Optional[Pt]:
    r = (b[0] - a[0], b[1] - a[1])
    s = (d[0] - c[0], d[1] - c[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-12:
        return None
    t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den
    u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
    if 1e-6 < t < 1 - 1e-6 and 1e-6 < u < 1 - 1e-6:
        return (a[0] + r[0] * t, a[1] + r[1] * t)
    return None


def _arc_param(pts: Sequence[Pt], p: Pt) -> float:
    acc = 0.0
    best = (1e18, 0.0)
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        L = _dist(a, b)
        if L > 0:
            t = max(0.0, min(1.0, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / (L * L)))
            q = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            d = _dist(p, q)
            if d < best[0]:
                best = (d, acc + t * L)
        acc += L
    return best[1]


def _unit(a: Pt, b: Pt) -> Pt:
    L = _dist(a, b)
    return ((b[0] - a[0]) / L, (b[1] - a[1]) / L)


def _angle(u: Pt, v: Pt) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1]))))


# ============================================================================ fittings

def fittings(runs: Sequence[Run]) -> list[dict]:
    """Fittings from the run topology (the PDF generator's rules, see synth/network.py)."""
    ends: dict[tuple[float, float], list[tuple[int, str]]] = defaultdict(list)
    for ri, r in enumerate(runs):
        ends[(round(r.pts[0][0], 6), round(r.pts[0][1], 6))].append((ri, "start"))
        ends[(round(r.pts[-1][0], 6), round(r.pts[-1][1], 6))].append((ri, "end"))
    out: list[dict] = []
    for node, members in sorted(ends.items()):
        arms: list[tuple[int, Pt]] = []
        for ri, which in members:
            p = runs[ri].pts
            arms.append((ri, _unit(node, p[1] if which == "start" else p[-2])))
        mine = {ri for ri, _ in members}
        for ri, r in enumerate(runs):
            if ri in mine:
                continue
            for a, b in zip(r.pts[:-1], r.pts[1:]):
                L = _dist(a, b)
                t = ((node[0] - a[0]) * (b[0] - a[0]) + (node[1] - a[1]) * (b[1] - a[1])) / (L * L)
                q = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                if 1e-6 < t < 1 - 1e-6 and _dist(q, node) < 1e-6:
                    arms.append((ri, _unit(node, b)))
                    arms.append((ri, _unit(node, a)))
        fit = _classify(node, arms, runs)
        if fit:
            out.append(fit)
    for r in runs:
        for vi in range(1, len(r.pts) - 1):
            defl = 180.0 - _angle(_unit(r.pts[vi], r.pts[vi - 1]), _unit(r.pts[vi], r.pts[vi + 1]))
            out.append(_fit(r.pts[vi], _elbow(defl), r.system, r.size_in, None))
    return out


def _elbow(deflection: float) -> str:
    if abs(deflection - 90.0) <= 10.0:
        return "elbow_90"
    if abs(deflection - 45.0) <= 10.0:
        return "elbow_45"
    return "elbow_other"


def _fit(p: Pt, kind: str, system: str, size: float, size2: Optional[float]) -> dict:
    return {"x": p[0], "y": p[1], "type": kind, "system": system, "size_in": size, "size2_in": size2}


def _classify(node: Pt, arms: list[tuple[int, Pt]], runs: Sequence[Run]) -> Optional[dict]:
    n = len(arms)
    sizes = [runs[ri].size_in for ri, _ in arms]
    system = runs[arms[0][0]].system
    if n == 1:
        return None
    if n == 2:
        defl = 180.0 - _angle(arms[0][1], arms[1][1])
        if defl < 3.0:
            return _fit(node, "reducer", system, max(sizes), min(sizes)) if sizes[0] != sizes[1] else None
        return _fit(node, _elbow(defl), system, max(sizes), min(sizes) if sizes[0] != sizes[1] else None)
    if n == 3:
        for i in range(3):
            for j in range(i + 1, 3):
                if _angle(arms[i][1], arms[j][1]) > 175.0:
                    k = ({0, 1, 2} - {i, j}).pop()
                    b = min(_angle(arms[k][1], arms[i][1]), _angle(arms[k][1], arms[j][1]))
                    main_sys = runs[arms[i][0]].system
                    return _fit(node, "wye" if abs(b - 45.0) <= 10.0 else "tee", main_sys,
                                max(sizes[i], sizes[j]), sizes[k])
        raise ValueError(f"three-way junction without a straight main at {node}")
    if n == 4:
        return _fit(node, "cross", system, max(sizes), min(sizes))
    raise ValueError(f"{n}-way junction at {node}")


def crossings(runs: Sequence[Run]) -> list[tuple[int, int, Pt]]:
    """(over, under, point): the later run in the list is broken where two runs cross."""
    out = []
    for i, r in enumerate(runs):
        for j in range(i + 1, len(runs)):
            for a, b in zip(r.pts[:-1], r.pts[1:]):
                for c, d in zip(runs[j].pts[:-1], runs[j].pts[1:]):
                    p = _seg_intersection(a, b, c, d)
                    if p is not None:
                        out.append((i, j, p))
    return out


# ============================================================================ drawing

def _setup(doc: Any, ltscale: float) -> None:
    doc.header["$INSUNITS"] = 1  # inches
    doc.header["$MEASUREMENT"] = 0
    doc.header["$LTSCALE"] = ltscale
    doc.header["$PSLTSCALE"] = 1
    doc.linetypes.add("PVENT", pattern=[0.1875, 0.125, -0.0625], description="Vent __ __ __")
    doc.styles.add("ARIAL", font="arial.ttf")
    for name, attrs in LAYERS.items():
        doc.layers.add(name, color=attrs["color"], lineweight=attrs["lineweight"],
                       linetype=attrs.get("linetype", "Continuous"))


def _font():
    from ezdxf.fonts import fonts

    return fonts.make_font("arial.ttf", 1.0)


def _fixture_block(doc: Any, kind: str) -> tuple[list[tuple[float, float, float, float]], Pt, tuple[float, float]]:
    """Define block P-<kind> (inches, origin on the wall line, symbol hanging to -y).

    Returns (symbol boxes, tag centre, tag oval size) in block coordinates."""
    name = f"P-{kind}"
    if name in doc.blocks:
        return _BLOCK_INFO[kind]
    blk = doc.blocks.new(name)
    attrs = {"layer": "0"}
    boxes: list[tuple[float, float, float, float]] = []
    if kind == "WC":
        blk.add_lwpolyline([(-10.2, 0), (10.2, 0), (10.2, -8.6), (-10.2, -8.6)], close=True, dxfattribs=attrs)
        blk.add_ellipse((0, -17.8), major_axis=(0, 10.2), ratio=7.4 / 10.2, dxfattribs=attrs)
        blk.add_ellipse((0, -18.4), major_axis=(0, 7.2), ratio=5.0 / 7.2, dxfattribs=attrs)
        boxes.append((-10.2, -28.0, 10.2, 0.0))
        tag = (-21.0, -24.0)
    elif kind == "LV":
        blk.add_lwpolyline([(-10.8, 0), (10.8, 0), (10.8, -18.6), (-10.8, -18.6)], close=True, dxfattribs=attrs)
        blk.add_ellipse((0, -10.2), major_axis=(7.4, 0), ratio=5.6 / 7.4, dxfattribs=attrs)
        blk.add_circle((0, -10.2), 1.0, dxfattribs=attrs)
        boxes.append((-10.8, -18.6, 10.8, 0.0))
        tag = (-21.0, -12.0)
    elif kind == "FD":
        blk.add_circle((0, 0), 5.0, dxfattribs=attrs)
        blk.add_lwpolyline([(-3.1, -3.1), (3.1, -3.1), (3.1, 3.1), (-3.1, 3.1)], close=True, dxfattribs=attrs)
        blk.add_line((-3.1, 0), (3.1, 0), dxfattribs=attrs)
        blk.add_line((0, -3.1), (0, 3.1), dxfattribs=attrs)
        boxes.append((-5.0, -5.0, 5.0, 5.0))
        tag = (-16.0, 8.0)
    else:  # pragma: no cover
        raise KeyError(kind)
    w = _font().text_width(kind) * TAG_CAP_IN + 6.0
    h = 7.3
    blk.add_ellipse(tag, major_axis=(w / 2, 0), ratio=h / w, dxfattribs=attrs)
    blk.add_attdef("TAG", tag, dxfattribs={"height": TAG_CAP_IN, "style": "ARIAL", "layer": "0"}).set_placement(
        tag, align=TextEntityAlignment.MIDDLE_CENTER)
    _BLOCK_INFO[kind] = (boxes, tag, (w, h))
    return _BLOCK_INFO[kind]


_BLOCK_INFO: dict[str, Any] = {}


def _rot(p: Pt, deg: float) -> Pt:
    a = math.radians(deg)
    return (p[0] * math.cos(a) - p[1] * math.sin(a), p[0] * math.sin(a) + p[1] * math.cos(a))


def _draw_model(doc: Any, pl: Plan) -> dict[str, Any]:
    """Draw the plan into model space; returns model-space truth pieces (inches)."""
    msp = doc.modelspace()
    _BLOCK_INFO.clear()
    font = _font()
    # walls: building 0..60 x 0..40 ft (interior faces), 6" thick; partition at x=31 (y 14..40)
    def wall_rect(x0: float, y0: float, x1: float, y1: float) -> None:
        msp.add_lwpolyline([(x0 * 12, y0 * 12), (x1 * 12, y0 * 12), (x1 * 12, y1 * 12), (x0 * 12, y1 * 12)],
                           close=True, dxfattribs={"layer": "A-WALL"})
    wall_rect(0, 0, 60, 40)
    wall_rect(-0.5, -0.5, 60.5, 40.5)
    msp.add_line((31 * 12, 14 * 12), (31 * 12, 40 * 12), dxfattribs={"layer": "A-WALL"})
    msp.add_line((31.5 * 12, 14 * 12), (31.5 * 12, 40 * 12), dxfattribs={"layer": "A-WALL"})
    msp.add_line((31 * 12, 14 * 12), (31.5 * 12, 14 * 12), dxfattribs={"layer": "A-WALL"})
    # room names (architectural annotation)
    for txt, at in (("RESTROOM", (14.0, 22.0)), ("MECHANICAL", (46.0, 22.0))):
        msp.add_text(txt, height=6.0, dxfattribs={"layer": "A-ANNO-TEXT", "style": "ARIAL"}).set_placement(
            (at[0] * 12, at[1] * 12), align=TextEntityAlignment.MIDDLE_CENTER)

    # fixtures
    fixtures_truth = []
    for f in pl.fixtures:
        boxes, tag, (tw, th) = _fixture_block(doc, f.kind)
        ins = (f.at[0] * 12, f.at[1] * 12)
        ref = msp.add_blockref(f"P-{f.kind}", ins, dxfattribs={"layer": "P-FIXT", "rotation": f.rotation})
        tc = _rot(tag, f.rotation)
        tc = (ins[0] + tc[0], ins[1] + tc[1])
        ref.add_attrib("TAG", f.kind, tc, dxfattribs={"height": TAG_CAP_IN, "style": "ARIAL"}).set_placement(
            tc, align=TextEntityAlignment.MIDDLE_CENTER)
        corners = []
        for b in boxes:
            for p in ((b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])):
                q = _rot(p, f.rotation)
                corners.append((ins[0] + q[0], ins[1] + q[1]))
        sym = (min(c[0] for c in corners), min(c[1] for c in corners), max(c[0] for c in corners),
               max(c[1] for c in corners))
        fixtures_truth.append({"type": FIXTURE_TYPES[f.kind], "tag": f.kind, "bbox_in": sym,
                               "tag_bbox_in": (tc[0] - tw / 2, tc[1] - th / 2, tc[0] + tw / 2, tc[1] + th / 2)})

    # pipes: gaps for labels and for crossings (the later run is broken)
    runs_in = [[(x * 12, y * 12) for x, y in r.pts] for r in pl.runs]
    gaps: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for _over, under, p in crossings([Run(r.name, r.system, r.size_in, pts) for r, pts in zip(pl.runs, runs_in)]):
        s = _arc_param(runs_in[under], p)
        gaps[under].append((s - BREAK_IN, s + BREAK_IN))
    for ri, (r, pts) in enumerate(zip(pl.runs, runs_in)):
        total = _polylen(pts)
        if r.label_at is not None:
            text = f'{_size_text(r.size_in)}"{r.token or TOKEN[r.system]}'
            w = font.text_width(text) * LABEL_CAP_IN
            s = r.label_at * total
            c, k = _point_at(pts, s)
            a, b = pts[k], pts[k + 1]
            ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
            ang = ang + 180.0 if ang <= -90.0 or ang > 90.0 else ang
            msp.add_text(text, height=LABEL_CAP_IN, rotation=ang,
                         dxfattribs={"layer": "P-ANNO-TEXT", "style": "ARIAL"}).set_placement(
                c, align=TextEntityAlignment.MIDDLE_CENTER)
            gaps[ri].append((s - w / 2 - GAP_PAD_IN, s + w / 2 + GAP_PAD_IN))
        for s0, s1 in _subtract(0.0, total, gaps[ri]):
            msp.add_lwpolyline(_sub_polyline(pts, s0, s1), dxfattribs={"layer": SYSTEM_LAYER[r.system]})
    return {"runs_in": runs_in, "fixtures": fixtures_truth}


def _size_text(size: float) -> str:
    return {0.5: "1/2", 0.75: "3/4", 1.0: "1", 1.25: "1 1/4", 1.5: "1 1/2", 2.0: "2", 3.0: "3", 4.0: "4"}[size]


def _draw_layout(doc: Any) -> None:
    layout = doc.layouts.get("Layout1")
    doc.layouts.rename("Layout1", SHEET_NUMBER)
    layout.page_setup(size=(PAPER_W, PAPER_H), margins=(0, 0, 0, 0), units="inch")
    layout.dxf_layout.dxf.limmin = (0, 0)
    layout.dxf_layout.dxf.limmax = (PAPER_W, PAPER_H)
    vp = layout.add_viewport(center=VP_CENTER, size=VP_SIZE,
                             view_center_point=(VIEW_CENTER_FT[0] * 12, VIEW_CENTER_FT[1] * 12),
                             view_height=VP_SIZE[1] / SCALE, dxfattribs={"layer": "G-VPRT"})
    vp.dxf.status = 2
    tb = {"layer": "G-ANNO-TTLB"}
    m = 1.0 / 3.0  # border margin (24 pt)
    tbw = 200.0 / 72.0
    x0 = PAPER_W - m - tbw
    layout.add_lwpolyline([(m, m), (PAPER_W - m, m), (PAPER_W - m, PAPER_H - m), (m, PAPER_H - m)], close=True,
                          dxfattribs=tb)
    layout.add_line((x0, m), (x0, PAPER_H - m), dxfattribs=tb)
    yt = m + 150.0 / 72.0
    yn = m + 72.0 / 72.0
    layout.add_line((x0, yt), (PAPER_W - m, yt), dxfattribs=tb)
    layout.add_line((x0, yn), (PAPER_W - m, yn), dxfattribs=tb)
    cx = (x0 + PAPER_W - m) / 2

    def text(s: str, at: tuple[float, float], cap_pt: float, align=TextEntityAlignment.LEFT, rot: float = 0.0,
             layer: str = "G-ANNO-TTLB") -> None:
        layout.add_text(s, height=cap_pt / 72.0, rotation=rot,
                        dxfattribs={"layer": layer, "style": "ARIAL"}).set_placement(at, align=align)

    text("SHEET TITLE:", (x0 + 0.17, yt - 0.2), 4.0)
    text(SHEET_TITLE, (cx, yt - 0.55), 8.0, TextEntityAlignment.MIDDLE_CENTER)
    text("SHEET NO:", (x0 + 0.17, yn - 0.2), 4.0)
    text(SHEET_NUMBER, (cx, m + 0.3), 24.0, TextEntityAlignment.BOTTOM_CENTER)
    text("NORTHWIND MEP ENGINEERS", (x0 + 0.17, PAPER_H - m - 0.6), 7.0)
    text("400 CENTRAL AVE. SUITE 210 - LAKEVIEW, ST 00000", (x0 + 0.17, PAPER_H - m - 0.8), 3.5)
    text("MERIDIAN MUSIC - STORE 214", (x0 + 0.6, 9.0), 16.0, rot=90.0)
    text("DATE: 03/02/2026", (x0 + 0.17, PAPER_H - m - 1.2), 4.5)
    text("JOB NO: 2611-04", (x0 + 0.17, PAPER_H - m - 1.4), 4.5)
    # view title under the viewport
    vy = VP_CENTER[1] - VP_SIZE[1] / 2 - 0.45
    vx = VP_CENTER[0] - VP_SIZE[0] / 2 + 0.2
    layout.add_circle((vx + 0.17, vy), 0.17, dxfattribs={"layer": "A-ANNO-TEXT"})
    text("1", (vx + 0.17, vy), 8.0, TextEntityAlignment.MIDDLE_CENTER, layer="A-ANNO-TEXT")
    text(SHEET_TITLE, (vx + 0.45, vy + 0.03), 8.0, layer="A-ANNO-TEXT")
    layout.add_line((vx + 0.34, vy - 0.03), (vx + 2.6, vy - 0.03), dxfattribs={"layer": "A-ANNO-TEXT"})
    text('SCALE: 1/4" = 1\'-0"', (vx + 0.45, vy - 0.2), 4.7, layer="A-ANNO-TEXT")
    # general notes (MTEXT, wrapped to its column width)
    notes = ("PLUMBING GENERAL NOTES:\\P1. DRAWINGS ARE DIAGRAMMATIC AND INDICATE THE GENERAL ARRANGEMENT OF "
             "SYSTEMS.\\P2. SLOPE SANITARY PIPING 3\" AND SMALLER AT 1/4\" PER FOOT.\\P3. VALVES SHALL BE "
             "LINE SIZE UNLESS NOTED OTHERWISE.")
    layout.add_mtext(notes, dxfattribs={"layer": "A-ANNO-TEXT", "style": "ARIAL", "char_height": 4.5 / 72.0,
                                        "width": 6.0, "insert": (VP_CENTER[0] + VP_SIZE[0] / 2 + 0.3, 20.5),
                                        "attachment_point": 1})


def _add_junk(doc: Any) -> None:
    msp = doc.modelspace()
    doc.layers.add("P-SANR-PIPE-OLD", color=1, lineweight=50).off()
    doc.layers.add("P-DOMW-CPIP-DEMO", color=5, lineweight=35).freeze()
    doc.layers.add("Z-NOPLOT", color=2)
    doc.layers.get("Z-NOPLOT").dxf.plot = 0
    msp.add_line((5 * 12, 20 * 12), (25 * 12, 20 * 12), dxfattribs={"layer": "P-SANR-PIPE-OLD"})
    msp.add_line((35 * 12, 20 * 12), (55 * 12, 20 * 12), dxfattribs={"layer": "P-DOMW-CPIP-DEMO"})
    msp.add_line((35 * 12, 18 * 12), (55 * 12, 18 * 12), dxfattribs={"layer": "Z-NOPLOT"})
    # pattern hatch and solid hatch in the walls
    h = msp.add_hatch(color=8, dxfattribs={"layer": "A-WALL"})
    h.set_pattern_fill("ANSI31", scale=4.0)
    h.paths.add_polyline_path([(0, 0), (60 * 12, 0), (60 * 12, -6), (0, -6)], is_closed=True)
    s = msp.add_hatch(color=8, dxfattribs={"layer": "A-WALL"})
    s.paths.add_polyline_path([(31 * 12, 14 * 12), (31.5 * 12, 14 * 12), (31.5 * 12, 40 * 12), (31 * 12, 40 * 12)],
                              is_closed=True)
    # a dimension along the bottom wall
    dim = msp.add_linear_dim(base=(0, -30), p1=(0, -6), p2=(60 * 12, -6), dxfattribs={"layer": "A-ANNO-TEXT"})
    dim.render()
    # an image whose file is not in the drawing
    img_def = doc.add_image_def(filename="site_photo.jpg", size_in_pixel=(640, 480))
    msp.add_image(img_def, insert=(62 * 12, 0), size_in_units=(120, 90), dxfattribs={"layer": "A-ANNO-TEXT"})
    # an external reference
    doc.add_xref_def("background.dwg", "XBG")
    msp.add_blockref("XBG", (0, 0), dxfattribs={"layer": "A-WALL"})
    # points, an infinite construction line
    msp.add_point((10 * 12, 10 * 12), dxfattribs={"layer": "A-ANNO-TEXT"})
    msp.add_xline((0, 0), (1, 1), dxfattribs={"layer": "A-ANNO-TEXT"})
    # an MTEXT note in model space
    msp.add_mtext("CONNECT TO EXISTING\\PBUILDING SEWER", dxfattribs={
        "layer": "A-ANNO-TEXT", "char_height": 4.0, "insert": (29 * 12, 2 * 12), "attachment_point": 7})


# ============================================================================ truth

def _transform_layout() -> tuple[float, float, float, float]:
    """model inches -> display points: x' = a*x + b, y' = c*y + d."""
    k = 72.0
    vc = (VIEW_CENTER_FT[0] * 12, VIEW_CENTER_FT[1] * 12)
    # paper = (model - vc) * SCALE + VP_CENTER ; display = (paper.x * k, (PAPER_H - paper.y) * k)
    a = SCALE * k
    b = (VP_CENTER[0] - vc[0] * SCALE) * k
    c = -SCALE * k
    d = (PAPER_H - (VP_CENTER[1] - vc[1] * SCALE)) * k
    return a, b, c, d


def truth_for(pl: Plan, drawn: dict[str, Any], variant: str) -> dict[str, Any]:
    runs = pl.runs
    lf: dict[str, float] = defaultdict(float)
    for r in runs:
        lf[f"{r.system}|{r.size_in:g}"] += _polylen(r.pts)
    fits = fittings(runs)
    out: dict[str, Any] = {
        "name": f"cad_{variant}",
        "variant": variant,
        "lf_by_key": {k: round(v, 3) for k, v in sorted(lf.items())},
        "lf_by_system": {s: round(sum(_polylen(r.pts) for r in runs if r.system == s), 3)
                         for s in sorted({r.system for r in runs})},
        "total_lf": round(sum(_polylen(r.pts) for r in runs), 3),
        "fittings_by_type": _count(f["type"] for f in fits),
        "fixtures_by_type": _count(FIXTURE_TYPES[f.kind] for f in pl.fixtures),
        "pages": [],
    }
    if variant == "model_only":
        return out
    a, b, c, d = _transform_layout()

    def D(p: Sequence[float]) -> list[float]:
        return [round(a * p[0] + b, 3), round(c * p[1] + d, 3)]

    def Db(bb: Sequence[float]) -> list[float]:
        p, q = D((bb[0], bb[1])), D((bb[2], bb[3]))
        return [min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])]

    vb = (VP_CENTER[0] - VP_SIZE[0] / 2, VP_CENTER[1] - VP_SIZE[1] / 2,
          VP_CENTER[0] + VP_SIZE[0] / 2, VP_CENTER[1] + VP_SIZE[1] / 2)
    view_bbox = [vb[0] * 72, (PAPER_H - vb[3]) * 72, vb[2] * 72, (PAPER_H - vb[1]) * 72]
    page = {
        "index": 0, "sheet_number": SHEET_NUMBER, "title": SHEET_TITLE, "discipline": "plumbing",
        "sheet_type": "plan", "page_width": PAPER_W * 72, "page_height": PAPER_H * 72, "rotation": 0,
        "views": [{"index": 0, "title": SHEET_TITLE, "number": "1", "kind": "plan", "bbox": view_bbox,
                   "pts_per_ft": PPF, "nts": False, "scale_text": '1/4" = 1\'-0"', "counted": True}],
        "pipes": [{"id": r.name, "view_index": 0, "system": r.system, "size_in": r.size_in, "existing": False,
                   "points": [D((x * 12, y * 12)) for x, y in r.pts], "length_ft": round(_polylen(r.pts), 3),
                   "counted": True} for r in runs],
        "fittings": [{**f, "x": D((f["x"] * 12, f["y"] * 12))[0], "y": D((f["x"] * 12, f["y"] * 12))[1],
                      "existing": False, "view_index": 0, "counted": True} for f in fits],
        "fixtures": [{"bbox": Db(f["bbox_in"]), "type": f["type"], "tag": f["tag"], "tag_bbox": Db(f["tag_bbox_in"]),
                      "view_index": 0, "counted": True} for f in drawn["fixtures"]],
    }
    out["pages"].append(page)
    return out


def _count(items: Any) -> dict[str, int]:
    c: dict[str, int] = defaultdict(int)
    for x in items:
        c[x] += 1
    return dict(sorted(c.items()))


# ============================================================================ API

def build(variant: str = "layout") -> tuple[Any, dict[str, Any]]:
    """The ezdxf document of ``variant`` and its truth."""
    if variant not in VARIANTS:
        raise KeyError(variant)
    doc = ezdxf.new("R2018")
    _setup(doc, ltscale=48.0 if variant == "model_only" else 1.0)
    pl = plan()
    drawn = _draw_model(doc, pl)
    if variant != "model_only":
        _draw_layout(doc)
    if variant == "junk":
        _add_junk(doc)
    return doc, truth_for(pl, drawn, variant)


def write(variant: str, out_dir: Path | str) -> tuple[Path, dict[str, Any]]:
    """Write ``cad_<variant>.dxf`` (+ ``.truth.json``) into ``out_dir``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    doc, truth = build(variant)
    path = out / f"cad_{variant}.dxf"
    doc.saveas(path)
    (out / f"cad_{variant}.truth.json").write_text(json.dumps(truth, indent=1, sort_keys=True), encoding="utf-8")
    return path, truth


if __name__ == "__main__":  # pragma: no cover
    target = sys.argv[1] if len(sys.argv) > 1 else "cad_out"
    for v in VARIANTS:
        print(write(v, target)[0])
