"""In-line components: valves and specialties drawn ON a pipe run.

A valve, union, strainer or P/T port sits on the pipe it serves and takes that pipe's
system and size. :func:`detect_components` finds them on one analyzed sheet, after the
pipes are traced, from three kinds of evidence:

1. **Vector geometry on the pipe** (any drawing, no legend needed). The linework around
   every traced pipe run is read in the pipe's own frame (along / across the run) and
   small symbols sitting on the line are classified:

   * bow-tie (two triangles tip to tip: two bars across the pipe joined by two crossing
     diagonals) -> ``gate_valve``; with a filled dot in the middle -> ``ball_valve``;
     with a slash through it -> ``check_valve``; with a small open circle and an arrow
     -> ``balancing_valve``;
   * two short bars across the pipe close together -> ``union``;
   * a 30-60 degree stub off the pipe with a cap bar at its end -> ``strainer`` (Y-strainer);
   * a short stem across the pipe ending in a small circle -> ``pt_port``.

2. **Legend symbols** (``fixtures.build_symbol_library``): a valve the fixture step
   matched from the legend (a ``valve`` fixture) that sits on a pipe becomes a component;
   the legend label ('BALL VALVE') names its type when the geometry could not.

3. **Tags**: a valve tag ('BV-1', 'CV', 'GV') next to the symbol gives the component its
   tag (and its type when the geometry could not tell, through the valve schedule /
   legend words); the duplicate ``valve`` fixture is removed, so each valve counts once.

In-line cleanouts stay fixtures (``cleanout``, counted with the fixtures as before); one
lying on a pipe gets the pipe's system and its size in ``meta.size_in``.

Components are :class:`~app.pipeline.types.DetectedFitting` rows of the component types
in :data:`app.systems.COMPONENT_TYPES` with ``meta = {"detector": "geometry"|"legend"|"tag",
"tag": ...}``; they are only looked for in plan views (never riser diagrams or details).
Pure functions; no I/O.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

import numpy as np
import shapely

from app.pipeline.types import (
    BBox,
    DetectedFitting,
    DetectedFixture,
    DetectedPipe,
    Legend,
    PageData,
    View,
)
from app.systems import COMPONENT_TYPES

log = logging.getLogger(__name__)

__all__ = ["ComponentResult", "detect_components", "type_from_words"]

#: Half-width of the corridor read around a pipe run, in text heights.
CORRIDOR_EM = 3.0
#: Longest piece of linework that can belong to a symbol, in text heights.
MAX_PIECE_EM = 4.5
#: Pieces closer than this along the pipe belong to the same symbol, in text heights.
CLUSTER_GAP_EM = 0.5
#: A symbol is on the pipe when its centre is this close to the line, in text heights.
ON_PIPE_EM = 0.6

_WORD_TYPES: tuple[tuple[str, str], ...] = (
    ("BALANCING", "balancing_valve"), ("CIRCUIT SETTER", "balancing_valve"), ("BALANCE", "balancing_valve"),
    ("BUTTERFLY", "butterfly_valve"), ("CHECK", "check_valve"), ("GATE", "gate_valve"), ("BALL", "ball_valve"),
    ("STRAINER", "strainer"), ("P/T", "pt_port"), ("PRESSURE/TEMP", "pt_port"), ("PETE", "pt_port"),
    ("TEST PLUG", "pt_port"), ("UNION", "union"), ("SHUT-OFF", "valve"), ("SHUTOFF", "valve"), ("VALVE", "valve"),
)
_PT_TEXT = re.compile(r"P\s*/\s*T|P\s*&\s*T|PT|P/T\s+PORT|TEST\s+PLUG")
#: Tag letters -> component type (when no schedule row says more).
_TAG_TYPES = {"BV": "balancing_valve", "CBV": "balancing_valve", "CS": "balancing_valve", "CV": "check_valve",
              "GV": "gate_valve", "BFV": "butterfly_valve", "BAV": "ball_valve", "SOV": "valve", "V": "valve",
              "STR": "strainer", "YS": "strainer", "PT": "pt_port"}


def type_from_words(words: Optional[str]) -> Optional[str]:
    """Component type named in a legend label / schedule description, or None."""
    w = " ".join(str(words or "").upper().replace("-", " - ").split()).replace(" - ", "-")
    for kw, code in _WORD_TYPES:
        if kw in w:
            return code
    return None


def _tag_type(tag: Optional[str], legend: Optional[Legend]) -> Optional[str]:
    if not tag:
        return None
    t = tag.upper().strip()
    if legend is not None:
        info = legend.fixture_tags.get(t) or legend.fixture_tags.get(re.split(r"[-\s]", t)[0])
        if info is not None:
            hit = type_from_words(info.description)
            if hit:
                return hit
        for k, v in (legend.abbreviations or {}).items():
            if k.upper() == t or k.upper() == re.split(r"[-\s]", t)[0]:
                hit = type_from_words(v)
                if hit:
                    return hit
    return _TAG_TYPES.get(re.split(r"[-\s\d]", t)[0])


# ============================================================================ geometry

@dataclass
class _Piece:
    s1: float
    t1: float
    s2: float
    t2: float
    curve: bool
    path: int
    filled: bool

    @property
    def ds(self) -> float:
        return abs(self.s2 - self.s1)

    @property
    def dt(self) -> float:
        return abs(self.t2 - self.t1)

    @property
    def length(self) -> float:
        return math.hypot(self.s2 - self.s1, self.t2 - self.t1)

    @property
    def smin(self) -> float:
        return min(self.s1, self.s2)

    @property
    def smax(self) -> float:
        return max(self.s1, self.s2)


@dataclass
class _Cluster:
    pieces: list[_Piece] = field(default_factory=list)

    @property
    def s_lo(self) -> float:
        return min(p.smin for p in self.pieces)

    @property
    def s_hi(self) -> float:
        return max(p.smax for p in self.pieces)


@dataclass
class _Found:
    type: str
    s: float
    bbox_local: tuple[float, float, float, float]  # s0, t0, s1, t1
    #: P/T port: the circle's centre (s, t) and whether a cross is drawn in it.
    mark: Optional[tuple[float, float]] = None
    crossed: bool = False


class _Geometry:
    """Page linework as arrays + a spatial index (built once per page)."""

    def __init__(self, page: PageData) -> None:
        segs = page.segments
        self.xy = np.array([(s.x1, s.y1, s.x2, s.y2) for s in segs], dtype=float).reshape(-1, 4)
        self.curve = np.array([bool(s.curve) for s in segs], dtype=bool)
        self.path = np.array([int(s.path_id) for s in segs], dtype=int)
        paths = page.paths
        self.filled = np.array([bool(paths[p].fill) if 0 <= p < len(paths) else False for p in self.path], dtype=bool)
        self.tree = shapely.STRtree(shapely.linestrings(self.xy.reshape(-1, 2, 2))) if len(self.xy) else None

    def near(self, poly: shapely.Geometry) -> np.ndarray:
        if self.tree is None:
            return np.zeros(0, dtype=int)
        return np.asarray(self.tree.query(poly, predicate="intersects"), dtype=int)


def _bars(c: _Cluster, em: float) -> list[_Piece]:
    """Straight pieces across the pipe, centred on it."""
    out = []
    for p in c.pieces:
        if p.curve or p.dt < 0.55 * em or p.ds > 0.25 * p.dt:
            continue
        if p.t1 * p.t2 >= 0 or abs(p.t1 + p.t2) > 0.4 * p.dt:
            continue
        out.append(p)
    return out


def _diagonals(c: _Cluster) -> list[_Piece]:
    """Straight pieces crossing the pipe at an angle."""
    return [p for p in c.pieces if not p.curve and p.ds > 0.3 * p.dt and p.dt > 0.3 * p.ds and p.t1 * p.t2 < 0]


def _near(a: tuple[float, float], b: tuple[float, float], tol: float) -> bool:
    return math.hypot(a[0] - b[0], a[1] - b[1]) <= tol


def _bowtie(c: _Cluster, em: float) -> Optional[tuple[_Piece, _Piece, _Piece, _Piece]]:
    """Two bars across the pipe joined corner to corner by two crossing diagonals."""
    bars = _bars(c, em)
    diags = _diagonals(c)
    for i, a in enumerate(bars):
        for b in bars[i + 1:]:
            gap = abs((a.s1 + a.s2) / 2 - (b.s1 + b.s2) / 2)
            if not (0.9 * max(a.dt, b.dt) <= gap <= 2.6 * max(a.dt, b.dt)) or abs(a.dt - b.dt) > 0.3 * a.dt:
                continue
            tol = 0.15 * max(a.dt, gap)
            ends_a = [(a.s1, a.t1), (a.s2, a.t2)]
            ends_b = [(b.s1, b.t1), (b.s2, b.t2)]
            hits = []
            for d in diags:
                de = [(d.s1, d.t1), (d.s2, d.t2)]
                ok = any(_near(de[0], ea, tol) and _near(de[1], eb, tol) or _near(de[1], ea, tol) and _near(de[0], eb, tol)
                         for ea in ends_a for eb in ends_b)
                if ok:
                    hits.append(d)
            if len(hits) >= 2:
                return a, b, hits[0], hits[1]
    return None


def _classify(c: _Cluster, em: float) -> Optional[_Found]:
    pieces = c.pieces
    bt = _bowtie(c, em)
    if bt is not None:
        a, b, d1, d2 = bt
        sc = ((a.s1 + a.s2) / 2 + (b.s1 + b.s2) / 2) / 2
        size = max(a.dt, b.dt)
        rest = [p for p in pieces if p is not a and p is not b and p is not d1 and p is not d2]
        centre = [p for p in rest if abs((p.s1 + p.s2) / 2 - sc) < 0.35 * size and abs((p.t1 + p.t2) / 2) < 0.35 * size]
        dot_filled = any(p.filled and p.curve for p in centre)
        ring = any(p.curve and not p.filled for p in centre)
        slashes = [p for p in rest if not p.curve and p.length > 1.15 * d1.length and p.t1 * p.t2 < 0]
        arrow_head = any(p.filled and not p.curve for p in rest)
        if dot_filled:
            kind = "ball_valve"
        elif ring or (arrow_head and slashes):
            kind = "balancing_valve"
        elif slashes:
            kind = "check_valve"
        else:
            kind = "gate_valve"
        return _Found(kind, sc, _local_box(pieces))
    bars = _bars(c, em)
    if len(bars) == 2 and len(pieces) == 2:
        a, b = bars
        gap = abs((a.s1 + a.s2) / 2 - (b.s1 + b.s2) / 2)
        if 0.05 * a.dt <= gap <= 0.7 * a.dt and abs(a.dt - b.dt) <= 0.3 * a.dt:
            return _Found("union", ((a.s1 + a.s2) / 2 + (b.s1 + b.s2) / 2) / 2, _local_box(pieces))
    strainer = _strainer(c, em)
    if strainer is not None:
        return strainer
    return _pt_port(c, em)


def _strainer(c: _Cluster, em: float) -> Optional[_Found]:
    """A stub leaving the pipe at 30-60 degrees with a cap bar across its far end."""
    for stub in c.pieces:
        if stub.curve or not (0.8 * em <= stub.length <= 3.0 * em):
            continue
        near_end = min((stub.s1, stub.t1), (stub.s2, stub.t2), key=lambda e: abs(e[1]))
        far_end = (stub.s2, stub.t2) if near_end == (stub.s1, stub.t1) else (stub.s1, stub.t1)
        if abs(near_end[1]) > 0.25 * em or abs(far_end[1]) < 0.5 * stub.length:
            continue
        ang = math.degrees(math.atan2(stub.dt, stub.ds))
        if not 30.0 <= ang <= 60.0:
            continue
        ux, uy = (far_end[0] - near_end[0]) / stub.length, (far_end[1] - near_end[1]) / stub.length
        caps = []
        for p in c.pieces:
            if p is stub or p.curve:
                continue
            mid = ((p.s1 + p.s2) / 2, (p.t1 + p.t2) / 2)
            if not _near(mid, far_end, 0.35 * stub.length) or p.length > stub.length:
                continue
            cos = abs(((p.s2 - p.s1) * ux + (p.t2 - p.t1) * uy) / max(p.length, 1e-9))
            if cos < 0.3:
                caps.append(p)
        others = [p for p in c.pieces if p is not stub and p not in caps]
        ticks = [p for p in others if not p.curve and p.ds <= 0.25 * p.dt and p.t1 * p.t2 < 0]
        if caps and len(others) == len(ticks) and len(ticks) <= 2:
            return _Found("strainer", near_end[0], _local_box(c.pieces))
    return None


def _pt_port(c: _Cluster, em: float) -> Optional[_Found]:
    """A short stem off the pipe ending at a small circle (often crossed)."""
    curves = [p for p in c.pieces if p.curve]
    if not curves:
        return None
    ts = [t for p in curves for t in (p.t1, p.t2)]
    ss = [s for p in curves for s in (p.s1, p.s2)]
    r = max(max(ts) - min(ts), max(ss) - min(ss)) / 2.0
    ct = (max(ts) + min(ts)) / 2.0
    cs = (max(ss) + min(ss)) / 2.0
    if not (0.15 * em <= r <= 0.9 * em) or abs(ct) < r + 0.3 * em or abs(ct) > CORRIDOR_EM * em:
        return None
    if any(p.filled for p in curves):
        return None
    side = 1.0 if ct > 0 else -1.0
    inside = [p for p in c.pieces if not p.curve and max(abs((p.s1 + p.s2) / 2 - cs), abs((p.t1 + p.t2) / 2 - ct)) < 0.6 * r
              and p.length >= 1.2 * r]
    for p in c.pieces:
        if p.curve or p.ds > 0.25 * max(p.dt, 1e-9):
            continue
        lo, hi = sorted((p.t1 * side, p.t2 * side))
        if lo <= 0.25 * em and abs(hi - (abs(ct) - r)) <= 0.35 * em + 0.3 * r \
                and abs((p.s1 + p.s2) / 2 - cs) <= 0.4 * r + 0.2 * em:
            return _Found("pt_port", cs, _local_box(c.pieces), mark=(cs, ct), crossed=len(inside) >= 2)
    return None


def _clusters(pieces: list[_Piece], em: float) -> list[_Cluster]:
    """Pieces that touch or nearly touch (in the pipe's frame) form one symbol."""
    n = len(pieces)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    boxes = [(p.smin, min(p.t1, p.t2), p.smax, max(p.t1, p.t2)) for p in pieces]
    order = sorted(range(n), key=lambda i: boxes[i][0])
    gap_s, gap_t = CLUSTER_GAP_EM * em, 0.35 * em
    for k, i in enumerate(order):
        bi = boxes[i]
        for j in order[k + 1:]:
            bj = boxes[j]
            if bj[0] > bi[2] + gap_s:
                break
            s_gap = max(bj[0] - bi[2], bi[0] - bj[2], 0.0)
            t_gap = max(bj[1] - bi[3], bi[1] - bj[3], 0.0)
            if (t_gap <= 0.0 and s_gap <= gap_s) or (s_gap <= 0.0 and t_gap <= gap_t) or math.hypot(s_gap, t_gap) <= gap_t:
                parent[find(i)] = find(j)
    groups: dict[int, list[_Piece]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(pieces[i])
    return [_Cluster(g) for g in groups.values()]


def _local_box(pieces: Sequence[_Piece]) -> tuple[float, float, float, float]:
    ss = [v for p in pieces for v in (p.s1, p.s2)]
    ts = [v for p in pieces for v in (p.t1, p.t2)]
    return min(ss), min(ts), max(ss), max(ts)


# ============================================================================ driver

@dataclass
class ComponentResult:
    components: list[DetectedFitting]
    fixtures: list[DetectedFixture]  # the fixtures, minus valves now counted as components
    warnings: list[str] = field(default_factory=list)


def _text_height(page: PageData) -> float:
    sizes = [float(t.size) for t in page.texts if t.size and 0.5 <= t.size <= 72.0]
    return float(np.median(sizes)) if sizes else 6.0


def _view_at(views: Sequence[View], x: float, y: float) -> Optional[View]:
    best = None
    for v in views or []:
        b = v.bbox
        if b[0] <= x <= b[2] and b[1] <= y <= b[3]:
            area = (b[2] - b[0]) * (b[3] - b[1])
            if best is None or area < best[0]:
                best = (area, v)
    return best[1] if best else None


def _plan_view(v: Optional[View]) -> bool:
    return v is None or (v.kind == "plan" and not getattr(v.scale, "nts", False))


def _pieces(pipe: DetectedPipe) -> list[tuple[np.ndarray, np.ndarray, float]]:
    out = []
    pts = [np.asarray(p, dtype=float) for p in pipe.points]
    for a, b in zip(pts, pts[1:]):
        L = float(np.hypot(*(b - a)))
        if L > 1e-6:
            out.append((a, (b - a) / L, L))
    return out


def _scan_pipe(pipe: DetectedPipe, geo: _Geometry, em: float, body_ids: set[int],
               pt_texts: Optional[Sequence[tuple[float, float]]] = None) -> list[tuple[_Found, np.ndarray, np.ndarray]]:
    """Symbols on one pipe run: (classification, origin, direction) per symbol."""
    found = []
    W = CORRIDOR_EM * em
    for a, u, L in _pieces(pipe):
        n = np.array([-u[1], u[0]])
        b = a + u * L
        corridor = shapely.Polygon([a - n * W, b - n * W, b + n * W, a + n * W])
        ids = geo.near(corridor)
        if len(ids) == 0:
            continue
        xy = geo.xy[ids]
        p1, p2 = xy[:, :2] - a, xy[:, 2:] - a
        s1, t1 = p1 @ u, p1 @ n
        s2, t2 = p2 @ u, p2 @ n
        keep = []
        for k in range(len(ids)):
            i = int(ids[k])
            if i in body_ids:
                continue
            lo_s, hi_s = min(s1[k], s2[k]), max(s1[k], s2[k])
            if hi_s < -0.2 * em or lo_s > L + 0.2 * em:
                continue
            if max(abs(t1[k]), abs(t2[k])) > W:
                continue
            length = math.hypot(s2[k] - s1[k], t2[k] - t1[k])
            if length > MAX_PIECE_EM * em or length < 1e-3:
                continue
            if abs(t2[k] - t1[k]) < 0.1 * abs(s2[k] - s1[k]) and max(abs(t1[k]), abs(t2[k])) < 0.25 * em:
                continue  # the pipe's own line (or a piece of it)
            keep.append(_Piece(float(s1[k]), float(t1[k]), float(s2[k]), float(t2[k]), bool(geo.curve[i]),
                               int(geo.path[i]), bool(geo.filled[i])))
        if not keep:
            continue
        clusters = _clusters(keep, em)
        for c in clusters:
            if c.s_hi - c.s_lo > 4.0 * em:
                continue
            if not any(min(abs(p.t1), abs(p.t2)) < 0.3 * em or p.t1 * p.t2 < 0 for p in c.pieces):
                continue  # does not touch the pipe
            try:
                hit = _classify(c, em)
            except Exception:  # noqa: BLE001 - one odd symbol must not stop the sheet
                log.debug("component classification failed", exc_info=True)
                hit = None
            if hit is not None and hit.type == "pt_port" and not hit.crossed and pt_texts is not None:
                mx, my = a + u * hit.mark[0] + n * hit.mark[1] if hit.mark else (a + u * hit.s)
                if not any(math.hypot(mx - tx, my - ty) <= 3.0 * em for tx, ty in pt_texts):
                    hit = None  # a lone circle by a pipe (a riser, a tag) is not a P/T port
            if hit is not None and -0.3 * em <= hit.s <= L + 0.3 * em:
                found.append((hit, a, u))
    return found


def _pipe_body_ids(pipes: Sequence[DetectedPipe], geo: _Geometry, em: float) -> set[int]:
    """Segments that are the traced pipes' own linework (never part of a symbol)."""
    out: set[int] = set()
    for pipe in pipes:
        for a, u, L in _pieces(pipe):
            n = np.array([-u[1], u[0]])
            b = a + u * L
            w = 0.25 * em
            poly = shapely.Polygon([a - n * w, b - n * w, b + n * w, a + n * w])
            for i in geo.near(poly).tolist():
                x1, y1, x2, y2 = geo.xy[i]
                d = np.array([x2 - x1, y2 - y1])
                ln = float(np.hypot(*d))
                if ln > 1e-6 and abs(float(d @ n)) < 0.1 * ln:
                    out.add(int(i))
    return out


def _nearest_pipe(pipes: Sequence[DetectedPipe], x: float, y: float, tol: float) -> Optional[tuple[DetectedPipe, float]]:
    best = None
    for p in pipes:
        for a, u, L in _pieces(p):
            v = np.array([x, y]) - a
            s = float(np.clip(v @ u, 0.0, L))
            d = float(np.hypot(*(v - u * s)))
            if d <= tol and (best is None or d < best[1]):
                best = (p, d)
    return best


def _iou_or_inside(a: BBox, b: BBox) -> bool:
    ix = min(a[2], b[2]) - max(a[0], b[0])
    iy = min(a[3], b[3]) - max(a[1], b[1])
    if ix > 0 and iy > 0:
        inter = ix * iy
        small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
        if small > 0 and inter >= 0.3 * small:
            return True
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return a[0] <= cx <= a[2] and a[1] <= cy <= a[3]


def detect_components(
    page: PageData,
    pipes: Sequence[DetectedPipe],
    fixtures: Sequence[DetectedFixture],
    views: Sequence[View],
    legend: Optional[Legend] = None,
    symbol_library: Optional[Sequence[Any]] = None,
) -> ComponentResult:
    """In-line components on the traced pipes of one sheet (see the module docstring)."""
    pipes = [p for p in pipes if p.points and len(p.points) >= 2]
    fixtures = list(fixtures or [])
    if not pipes:
        return ComponentResult([], fixtures)
    em = _text_height(page)
    geo = _Geometry(page)
    body = _pipe_body_ids(pipes, geo, em)
    pt_texts = [((t.bbox[0] + t.bbox[2]) / 2, (t.bbox[1] + t.bbox[3]) / 2) for t in page.texts
                if _PT_TEXT.fullmatch((t.text or "").strip().upper())]

    comps: list[DetectedFitting] = []
    boxes: list[BBox] = []
    for pipe in pipes:
        for hit, a, u in _scan_pipe(pipe, geo, em, body, pt_texts):
            n = np.array([-u[1], u[0]])
            c = a + u * hit.s
            x, y = float(c[0]), float(c[1])
            v = _view_at(views, x, y)
            if not _plan_view(v):
                continue
            s0, t0, s1, t1 = hit.bbox_local
            corners = [a + u * s + n * t for s in (s0, s1) for t in (t0, t1)]
            bb: BBox = (min(p[0] for p in corners), min(p[1] for p in corners),
                        max(p[0] for p in corners), max(p[1] for p in corners))
            if any(abs(x - (o[0] + o[2]) / 2) < 0.5 * em and abs(y - (o[1] + o[3]) / 2) < 0.5 * em for o in boxes):
                continue  # the same symbol seen from two touching runs
            boxes.append(bb)
            comps.append(DetectedFitting(
                x=round(x, 3), y=round(y, 3), type=hit.type, system=pipe.system, size_in=pipe.size_in,
                angle=round(math.degrees(math.atan2(-u[1], u[0])) % 180.0, 2),
                view_id=v.id if v is not None else pipe.view_id, confidence=0.8, existing=bool(pipe.existing),
                meta={"detector": "geometry", "bbox": [round(q, 2) for q in bb]},
            ))

    # Valves the fixture step found (tags, legend symbols): attach their tag to the component
    # drawn there, or turn one sitting on a pipe into a component; each valve counts once.
    lib_types = _library_types(page, symbol_library) if symbol_library else []
    kept: list[DetectedFixture] = []
    for fx in fixtures:
        if fx.type == "cleanout":
            _annotate_cleanout(fx, pipes, em)
            kept.append(fx)
            continue
        if fx.type != "valve":
            kept.append(fx)
            continue
        match = next((k for k, bb in enumerate(boxes) if _iou_or_inside(fx.bbox, bb) or _iou_or_inside(bb, fx.bbox)),
                     None)
        if match is not None:
            comp = comps[match]
            if fx.tag and not comp.meta.get("tag"):
                comp.meta["tag"] = fx.tag
            if comp.type == "valve":
                comp.type = _tag_type(fx.tag, legend) or comp.type
            continue
        cx, cy = (fx.bbox[0] + fx.bbox[2]) / 2, (fx.bbox[1] + fx.bbox[3]) / 2
        near = _nearest_pipe(pipes, cx, cy, ON_PIPE_EM * em + 0.5 * max(fx.bbox[2] - fx.bbox[0], fx.bbox[3] - fx.bbox[1]))
        v = _view_at(views, cx, cy)
        if near is None or not _plan_view(v):
            kept.append(fx)
            continue
        pipe = near[0]
        kind = (_tag_type(fx.tag, legend) or _type_at(lib_types, fx.bbox) or "valve")
        if kind not in COMPONENT_TYPES:
            kind = "valve"
        comps.append(DetectedFitting(
            x=round(cx, 3), y=round(cy, 3), type=kind, system=pipe.system, size_in=pipe.size_in,
            view_id=v.id if v is not None else pipe.view_id, confidence=min(0.8, fx.confidence),
            existing=bool(pipe.existing),
            meta={"detector": "tag" if fx.source == "tag" else "legend", "bbox": [round(q, 2) for q in fx.bbox],
                  **({"tag": fx.tag} if fx.tag else {})},
        ))
        boxes.append(tuple(fx.bbox))  # type: ignore[arg-type]
    return ComponentResult(comps, kept)


def _library_types(page: PageData, library: Sequence[Any]) -> list[tuple[BBox, str]]:
    """Where the legend's valve symbols match on the page, with the type their label names."""
    from app.pipeline import fixtures as fixture_finder

    out: list[tuple[BBox, str]] = []
    for tpl in library:
        kind = type_from_words(getattr(tpl, "label", ""))
        if kind is None or getattr(tpl, "fixture_type", None) not in ("valve", None):
            continue
        try:
            hits = fixture_finder.match_signature(tpl.signature, page, 0.8, require_text=False)
        except Exception:  # noqa: BLE001
            log.debug("legend symbol %r matching failed", getattr(tpl, "label", "?"), exc_info=True)
            continue
        out += [(tuple(bb), kind) for bb, _score in hits]  # type: ignore[misc]
    return out


def _type_at(found: Sequence[tuple[BBox, str]], bbox: BBox) -> Optional[str]:
    for bb, kind in found:
        if _iou_or_inside(bbox, bb) or _iou_or_inside(bb, bbox):
            return kind
    return None


def _annotate_cleanout(fx: DetectedFixture, pipes: Sequence[DetectedPipe], em: float) -> None:
    """An in-line cleanout on a pipe takes the pipe's system (and records its size)."""
    cx, cy = (fx.bbox[0] + fx.bbox[2]) / 2, (fx.bbox[1] + fx.bbox[3]) / 2
    r = 0.5 * max(fx.bbox[2] - fx.bbox[0], fx.bbox[3] - fx.bbox[1])
    near = _nearest_pipe(pipes, cx, cy, min(r, 1.5 * em) + 0.25 * em)
    if near is None:
        return
    pipe = near[0]
    if pipe.system and pipe.system != "UNKNOWN":
        fx.system = pipe.system
    fx.meta = {**(getattr(fx, "meta", None) or {}), "on_pipe": True, **({"size_in": pipe.size_in} if pipe.size_in else {})}

