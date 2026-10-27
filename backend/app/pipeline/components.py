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
#: A symbol is at most this long along the pipe, in text heights; a wider cluster is read
#: again from its pieces within ``ON_LINE_EM`` of the line (symbols chained together).
MAX_SYMBOL_EM = 4.0
ON_LINE_EM = 1.0
#: A symbol is on the pipe when its centre is this close to the line, in text heights.
ON_PIPE_EM = 0.6
#: Backflow assemblies by tag: valves drawn within this many text heights of the tag belong to
#: the assembly (a DCV's two check valves), which is counted as its fixture, not again here.
ASSEMBLY_TAGS = re.compile(r"(?:DCV|DCVA|DC|RPZ|RPBP|RPDA|DCDA|BFP|PVB)(?:-?\d{1,3})?")
ASSEMBLY_REACH_EM = 5.0
#: Untagged legend-symbol hits of devices that sit at the end of / on a pipe of a known kind
#: (fixtures.py matched only the graphic): kept only with such a pipe within this many text
#: heights of the symbol. A hose-bibb look-alike at the end of a vent or condensate line is a
#: different mark.
TERMINAL_REACH_EM = 1.0
TERMINAL_SYSTEMS: dict[str, frozenset[str]] = {
    "hose_bibb": frozenset({"CW", "HW"}),
    "backflow_preventer": frozenset({"CW"}),
    "mixing_valve": frozenset({"CW", "HW"}),
    "trap_primer": frozenset({"CW"}),
    "pump": frozenset({"CW", "HW", "HWR", "HHW", "CHW", "CNDW"}),
    "cleanout": frozenset({"SAN", "STORM"}),
}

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
        self.color = [(s.style.split("|") + ["", ""])[1] for s in segs]  # stroke colour ("" for fills)
        self.tree = shapely.STRtree(shapely.linestrings(self.xy.reshape(-1, 2, 2))) if len(self.xy) else None

    def near(self, poly: shapely.Geometry) -> np.ndarray:
        if self.tree is None:
            return np.zeros(0, dtype=int)
        return np.asarray(self.tree.query(poly, predicate="intersects"), dtype=int)


#: Shortest bar across the pipe that can belong to a valve, in text heights (reduced prints
#: draw 1/16" valve blocks at half size: bars a third of the lettering height).
MIN_BAR_EM = 0.3


def _bars(c: _Cluster, em: float) -> list[_Piece]:
    """Straight pieces across the pipe, centred on it."""
    out = []
    for p in c.pieces:
        if p.curve or p.dt < MIN_BAR_EM * em or p.ds > 0.25 * p.dt:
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


def _split_at_bowtie(c: _Cluster, em: float) -> list[_Cluster]:
    """A bow-tie valve and the symbols touching it (a check valve beside a shutoff valve):
    the bow-tie's own pieces, and the rest regrouped, so each symbol is read on its own."""
    bt = _bowtie(c, em)
    if bt is None:
        return [c]
    lo = min(p.smin for p in bt) - 0.1 * em
    hi = max(p.smax for p in bt) + 0.1 * em
    inside = [p for p in c.pieces if p.smin >= lo and p.smax <= hi]
    rest = [p for p in c.pieces if not (p.smin >= lo and p.smax <= hi)]
    if not rest:
        return [c]
    return [_Cluster(inside), *_clusters(rest, em)]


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
    endcap = _endcap_valve(c, em)
    if endcap is not None:
        return endcap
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


def _endcap_valve(c: _Cluster, em: float) -> Optional[_Found]:
    """A CAD valve block between two end bars across the pipe: a filled ball between them
    -> ``ball_valve`` (a lever beside it is allowed); a diagonal with a filled arrowhead ->
    ``check_valve``. An empty gap, or anything else, is not classified."""
    bars = _bars(c, em)
    for i, a in enumerate(bars):
        for b in bars[i + 1:]:
            sa, sb = sorted(((a.s1 + a.s2) / 2, (b.s1 + b.s2) / 2))
            L = max(a.dt, b.dt)
            gap = sb - sa
            if not (1.2 * L <= gap <= 4.5 * L) or abs(a.dt - b.dt) > 0.35 * L:
                continue
            between = [p for p in c.pieces if p is not a and p is not b
                       and sa + 0.05 * gap < (p.s1 + p.s2) / 2 < sb - 0.05 * gap and abs((p.t1 + p.t2) / 2) <= 0.8 * L]
            if not between:
                continue
            sc = (sa + sb) / 2
            filled = [p for p in between if p.filled]
            near_c = [p for p in between if abs((p.s1 + p.s2) / 2 - sc) <= 0.3 * gap and abs((p.t1 + p.t2) / 2) <= 0.5 * L]
            centred = [p for p in near_c if p.filled]
            small = [p for p in near_c if p.length <= 0.6 * L]
            if (not centred or not _ball_like(centred, sc, gap, L)) and len(small) >= 4 \
                    and len({p.path for p in small}) >= 3:
                # a ball drawn as tiny stroked triangles (a CAD solid hatch, exploded), of which
                # only a few may carry a fill
                centred = near_c
            # a check valve's flap: a diagonal across the pipe spanning much of the gap
            flaps = [p for p in between if not p.curve and not p.filled and p.t1 * p.t2 < 0
                     and p.ds >= 0.45 * gap and p.dt >= 0.5 * L
                     and min(abs(min(p.s1, p.s2) - sa), abs(max(p.s1, p.s2) - sb)) <= 0.35 * gap]
            if flaps and filled:
                return _Found("check_valve", sc, _local_box([a, b, *between]))
            if centred and not flaps and _ball_like(centred, sc, gap, L):
                return _Found("ball_valve", sc, _local_box([a, b, *between]))
    return None


def _ball_like(pieces: Sequence[_Piece], sc: float, gap: float, L: float) -> bool:
    """A solid ball in the middle of the block: about half to one bar length across in both
    directions and centred on the pipe (not an arrowhead, a tick or a cap off to one side)."""
    ss = [v for p in pieces for v in (p.s1, p.s2)]
    ts = [v for p in pieces for v in (p.t1, p.t2)]
    w, h = max(ss) - min(ss), max(ts) - min(ts)
    cs, ct = (max(ss) + min(ss)) / 2, (max(ts) + min(ts)) / 2
    return (0.4 * L <= w <= 1.2 * L and 0.4 * L <= h <= 1.2 * L and abs(ct) <= 0.4 * L
            and abs(cs - sc) <= 0.2 * gap)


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
    #: boxes of valve symbols counted as part of a fixture (a backflow assembly's check valves)
    assembly_boxes: list[BBox] = field(default_factory=list)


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
        clusters: list[_Cluster] = []
        for c in _clusters(keep, em):
            if c.s_hi - c.s_lo <= MAX_SYMBOL_EM * em:
                clusters.append(c)
                continue
            # several symbols chained together (valves in a row, a leader or a neighbour pipe's
            # symbols bridging them): the symbols drawn on this pipe, each on its own
            near = [p for p in c.pieces if max(abs(p.t1), abs(p.t2)) <= ON_LINE_EM * em]
            if 0 < len(near) < len(c.pieces):
                for s in _clusters(near, em):
                    if s.s_hi - s.s_lo <= MAX_SYMBOL_EM * em:
                        clusters.extend(_split_at_bowtie(s, em))
        for c in clusters:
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


def _scan_bar_pairs(geo: _Geometry, em: float, pipes: Sequence[DetectedPipe] = ()
                    ) -> list[tuple[_Found, np.ndarray, np.ndarray, BBox]]:
    """Valve blocks found from their two end bars: short parallel bars of the same length on
    one axis, a line continuing outward from at least one of them, and a valve body between
    (bow-tie, ball, check flap). Returns (classification, centre, axis direction, bbox)."""
    if len(geo.xy) == 0:
        return []
    d = geo.xy[:, 2:] - geo.xy[:, :2]
    length = np.hypot(d[:, 0], d[:, 1])
    cand = np.nonzero((~geo.curve) & (length >= MIN_BAR_EM * em) & (length <= 2.5 * em))[0]
    if len(cand) < 2:
        return []
    mids = (geo.xy[cand, :2] + geo.xy[cand, 2:]) / 2
    # only bars by a traced pipe (the valve takes that pipe's system and size)
    runs: list[tuple[np.ndarray, np.ndarray, float, str]] = []  # (start, direction, length, colour)
    for p in pipes:
        colour = ((p.style or "").split("|") + ["", ""])[1]
        runs += [(a0, u0, L0, colour) for a0, u0, L0 in _pieces(p)]
    if not runs:
        return []
    run_tree = shapely.STRtree([shapely.LineString([r[0], r[0] + r[1] * r[2]]) for r in runs])
    hit = run_tree.query(shapely.points(mids), predicate="dwithin", distance=2.5 * em)
    keep = np.unique(hit[0])
    cand, mids = cand[keep], mids[keep]
    if len(cand) < 2:
        return []
    from scipy.spatial import cKDTree

    tree = cKDTree(mids)
    out: list[tuple[_Found, np.ndarray, np.ndarray, BBox]] = []
    seen: set[tuple[int, int]] = set()
    lens = length[cand]
    dirs = d[cand] / lens[:, None]
    neighbours = tree.query_ball_point(mids, r=4.6 * lens)
    pairs: list[tuple[int, int]] = []
    for i, near in enumerate(neighbours):
        if len(near) < 2:
            continue
        js = np.asarray([j for j in near if j > i], dtype=int)
        if len(js) == 0:
            continue
        L = np.maximum(lens[i], lens[js])
        ok = np.abs(lens[i] - lens[js]) <= 0.35 * L
        ok &= np.abs(dirs[js] @ dirs[i]) >= 0.985
        axis = mids[js] - mids[i]
        gap = np.hypot(axis[:, 0], axis[:, 1])
        ok &= (gap >= 1.2 * L) & (gap <= 4.5 * L)
        with np.errstate(invalid="ignore", divide="ignore"):
            ok &= np.abs((axis / np.maximum(gap, 1e-9)[:, None]) @ dirs[i]) <= 0.2
        pairs += [(i, int(j)) for j in js[ok]]
    for i, j in pairs:
        a, b = int(cand[i]), int(cand[j])
        La, Lb = float(length[a]), float(length[b])
        L = max(La, Lb)
        axis = mids[j] - mids[i]
        gap = float(np.hypot(*axis))
        u = axis / gap
        if (a, b) in seen:
            continue
        seen.add((a, b))
        n = np.array([-u[1], u[0]])
        o = mids[i]
        box = shapely.Polygon([o - n * L - u * 0.6 * L, o + u * (gap + 0.6 * L) - n * L,
                               o + u * (gap + 0.6 * L) + n * L, o + n * L - u * 0.6 * L])
        ids = geo.near(box)
        pieces = []
        outward = False
        for k in ids.tolist():
            p1, p2 = geo.xy[k, :2] - o, geo.xy[k, 2:] - o
            s1, t1, s2, t2 = float(p1 @ u), float(p1 @ n), float(p2 @ u), float(p2 @ n)
            seg_len = math.hypot(s2 - s1, t2 - t1)
            if abs(t1) < 0.2 * L and abs(t2) < 0.2 * L and abs(t2 - t1) < 0.15 * max(abs(s2 - s1), 1e-9):
                if min(s1, s2) < -0.3 * L or max(s1, s2) > gap + 0.3 * L:
                    outward = True  # the pipe runs on beyond a bar
                continue  # the pipe line itself (inside or outside the block)
            if max(abs(t1), abs(t2)) > 1.2 * L or seg_len > 3.0 * L:
                continue
            pieces.append(_Piece(s1, t1, s2, t2, bool(geo.curve[k]), int(geo.path[k]), bool(geo.filled[k])))
        if not outward:
            continue
        # the block sits ON a traced pipe: centre near the run, axis along it, bars in its colour
        centre = o + u * (gap / 2)
        run_ids = run_tree.query(shapely.Point(*centre), predicate="dwithin", distance=0.6 * em)
        if not any(abs(float(runs[r][1] @ u)) >= 0.97 and (not runs[r][3] or runs[r][3] == geo.color[a])
                   for r in np.asarray(run_ids).tolist()):
            continue
        if any(not pc.curve and pc.length > 1.6 * L and abs(pc.t1 - pc.t2) > 0.5 * pc.length for pc in pieces):
            continue  # long cross lines between the bars: a hatch or an outline, not a valve body
        inner = [pc for pc in pieces if -0.1 * gap < (pc.s1 + pc.s2) / 2 < 1.1 * gap]
        if any(max(pc.t1, pc.t2) > 0.9 * L for pc in inner) and any(min(pc.t1, pc.t2) < -0.9 * L for pc in inner):
            continue  # linework beyond both bar ends: a pump or a fixture, not a valve block
        hit = _endcap_valve(_Cluster(pieces), em)
        if hit is None:
            continue
        s0, t0, s1_, t1_ = hit.bbox_local
        corners = [o + u * s + n * t for s in (s0, s1_) for t in (t0, t1_)]
        bb: BBox = (min(p[0] for p in corners), min(p[1] for p in corners),
                    max(p[0] for p in corners), max(p[1] for p in corners))
        if any(np.hypot(*(centre - c)) < 0.5 * em for _h, c, _u, _b in out):
            continue
        out.append((hit, centre, u, bb))
    return out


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


def _same_box(a: BBox, b: BBox, share: float = 0.8) -> bool:
    """Two symbol boxes that are one symbol: they overlap by ``share`` of the smaller one."""
    ix = min(a[2], b[2]) - max(a[0], b[0])
    iy = min(a[3], b[3]) - max(a[1], b[1])
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return ix > 0 and iy > 0 and small > 0 and ix * iy >= share * small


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
            if any((abs(x - (o[0] + o[2]) / 2) < 0.5 * em and abs(y - (o[1] + o[3]) / 2) < 0.5 * em)
                   or _same_box(bb, o) for o in boxes):
                continue  # the same symbol seen from two touching runs
            boxes.append(bb)
            comps.append(DetectedFitting(
                x=round(x, 3), y=round(y, 3), type=hit.type, system=pipe.system, size_in=pipe.size_in,
                angle=round(math.degrees(math.atan2(-u[1], u[0])) % 180.0, 2),
                view_id=v.id if v is not None else pipe.view_id, confidence=0.8, existing=bool(pipe.existing),
                meta={"detector": "geometry", "bbox": [round(q, 2) for q in bb]},
            ))

    # Valve blocks between two end bars whose pipe the tracer drew off-centre (tiny symbols on
    # reduced prints): found from the bars themselves, then given the nearest pipe.
    for hit, centre, u, bb in _scan_bar_pairs(geo, em, pipes):
        x, y = float(centre[0]), float(centre[1])
        if any((abs(x - (o[0] + o[2]) / 2) < 0.6 * em and abs(y - (o[1] + o[3]) / 2) < 0.6 * em)
               or _same_box(bb, o) for o in boxes):
            continue
        v = _view_at(views, x, y)
        near = _nearest_pipe(pipes, x, y, 1.5 * em)
        if near is None or not _plan_view(v):
            continue
        pipe = near[0]
        boxes.append(bb)
        comps.append(DetectedFitting(
            x=round(x, 3), y=round(y, 3), type=hit.type, system=pipe.system, size_in=pipe.size_in,
            angle=round(math.degrees(math.atan2(-u[1], u[0])) % 180.0, 2),
            view_id=v.id if v is not None else pipe.view_id, confidence=0.7, existing=bool(pipe.existing),
            meta={"detector": "geometry", "bbox": [round(q, 2) for q in bb]},
        ))

    # The check valves of a backflow preventer assembly (DCV / RPZ tag next to them) are that
    # fixture, not loose valves.
    assemblies = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for f in fixtures
                  if ASSEMBLY_TAGS.fullmatch((f.tag or "").strip().upper())
                  for b in (f.bbox, *([f.meta["tag_bbox"]] if isinstance((f.meta or {}).get("tag_bbox"), list)
                                      and len(f.meta["tag_bbox"]) == 4 else []))]
    assembly_boxes: list[BBox] = []
    if assemblies:
        keep_idx = [k for k, c in enumerate(comps)
                    if not (c.meta.get("detector") == "geometry"
                            and any(math.hypot(c.x - ax, c.y - ay) <= ASSEMBLY_REACH_EM * em for ax, ay in assemblies))]
        assembly_boxes = [boxes[k] for k in range(len(comps)) if k not in set(keep_idx)]
        comps = [comps[k] for k in keep_idx]
        boxes = [boxes[k] for k in keep_idx]

    # Valves the fixture step found (tags, legend symbols): attach their tag to the component
    # drawn there, or turn one sitting on a pipe into a component; each valve counts once.
    lib_types = _library_types(page, symbol_library) if symbol_library else []
    kept: list[DetectedFixture] = []
    for fx in fixtures:
        if fx.source == "symbol" and fx.type in TERMINAL_SYSTEMS and not _on_allowed_pipe(fx, pipes, em):
            continue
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
    return ComponentResult(comps, kept, assembly_boxes=assembly_boxes)


#: Pipe fittings and pipe scraps within this many text heights of a valve symbol's box are
#: the symbol's own strokes (end bars, handle, body) traced as pipe.
VALVE_BOX_MARGIN_EM = 0.1


#: Drain bodies and cleanouts drawn on the pipe whose strokes, traced as pipe, made fittings,
#: and how far (text heights) beyond the symbol's box their strokes reach.
SYMBOL_MASK_TYPES = frozenset({"cleanout", "floor_drain"})
SYMBOL_BOX_MARGIN_EM = 0.3


def reconcile_with_symbols(fittings: Sequence[DetectedFitting], fixtures: Sequence[DetectedFixture],
                           page: PageData) -> list[DetectedFitting]:
    """Pipe fittings inside the symbol of a floor drain found on the sheet (its grate and
    body traced as pipe) are the symbol, not fittings (the fixture is counted once, as a
    fixture). A cleanout sits on a real junction (the cleanout tee of a stack): inside its
    symbol only the fitting with the most outlets is kept, the rest are its bars. Only
    symbols located on the drawing count (a fixture whose box is its tag says nothing about
    the linework)."""
    em = _text_height(page)
    m = SYMBOL_BOX_MARGIN_EM * em
    boxes: list[tuple[tuple[float, float, float, float], str]] = []
    for fx in fixtures:
        if fx.type not in SYMBOL_MASK_TYPES or not fx.bbox:
            continue
        meta = fx.meta or {}
        if fx.source == "tag" and not isinstance(meta.get("tag_bbox"), (list, tuple)):
            continue  # the box is the tag itself
        b = fx.bbox
        boxes.append(((b[0] - m, b[1] - m, b[2] + m, b[3] + m), fx.type))
    if not boxes:
        return list(fittings)
    drop: set[int] = set()
    for b, kind in boxes:
        inside = [k for k, f in enumerate(fittings) if f.type not in COMPONENT_TYPES
                  and b[0] <= f.x <= b[2] and b[1] <= f.y <= b[3]]
        if kind == "cleanout" and inside:
            keep = max(inside, key=lambda k: (_OUTLETS.get(fittings[k].type, 2), -k))
            inside = [k for k in inside if k != keep]
        drop.update(inside)
    return [f for k, f in enumerate(fittings) if k not in drop]


#: Outlets per fitting type (a cleanout tee on a stack is drawn square: a tee before a wye).
_OUTLETS = {"cross": 4, "tee": 3.5, "wye": 3}


def reconcile_with_valves(fittings: Sequence[DetectedFitting], pipes: Sequence[DetectedPipe],
                          result: ComponentResult, page: PageData
                          ) -> tuple[list[DetectedFitting], list[DetectedPipe]]:
    """Pipe fittings and stubs inside a valve's box are the valve's strokes, not fittings
    or pipe: drop them (the valve itself is counted once, as its component or the fixture
    whose assembly it belongs to). Returns (fittings, pipes)."""
    em = _text_height(page)
    m = VALVE_BOX_MARGIN_EM * em
    boxes = [tuple(c.meta["bbox"]) for c in result.components
             if isinstance(c.meta, dict) and isinstance(c.meta.get("bbox"), (list, tuple)) and len(c.meta["bbox"]) == 4]
    boxes += [tuple(b) for b in result.assembly_boxes]
    if not boxes:
        return list(fittings), list(pipes)
    grown = [(b[0] - m, b[1] - m, b[2] + m, b[3] + m) for b in boxes]

    def inside(x: float, y: float) -> bool:
        return any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in grown)

    # a junction (three or more outlets) next to a valve is often real: a tick between the
    # tee and the valve can join the valve's cluster, so only the valve's core counts there
    cores = [(b[0] + 0.25 * (b[2] - b[0]), b[1] + 0.25 * (b[3] - b[1]), b[2] - 0.25 * (b[2] - b[0]),
              b[3] - 0.25 * (b[3] - b[1])) for b in boxes]

    def in_core(x: float, y: float) -> bool:
        return any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in cores)

    kept_f = [f for f in fittings if f.type in COMPONENT_TYPES
              or not (in_core(f.x, f.y) if f.type in ("tee", "wye", "cross") else inside(f.x, f.y))]
    def within_one(pts) -> bool:
        return any(all(b[0] <= x <= b[2] and b[1] <= y <= b[3] for x, y in pts) for b in grown)

    kept_p = [p for p in pipes if not (p.points and within_one(p.points))]
    return kept_f, kept_p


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


def _polyline_len(p: DetectedPipe) -> float:
    return float(sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(p.points, p.points[1:])))


def _on_allowed_pipe(fx: DetectedFixture, pipes: Sequence[DetectedPipe], em: float) -> bool:
    """A traced pipe of a system the device serves (or of no known system) within
    :data:`TERMINAL_REACH_EM` text heights of the symbol."""
    cx, cy = (fx.bbox[0] + fx.bbox[2]) / 2, (fx.bbox[1] + fx.bbox[3]) / 2
    r = 0.5 * max(fx.bbox[2] - fx.bbox[0], fx.bbox[3] - fx.bbox[1])
    allowed = TERMINAL_SYSTEMS[fx.type]
    reach = r + TERMINAL_REACH_EM * em
    for p in pipes:
        if p.system and p.system != "UNKNOWN" and p.system not in allowed:
            continue
        if _nearest_pipe([p], cx, cy, reach) is not None:
            return True
    return False


def _annotate_cleanout(fx: DetectedFixture, pipes: Sequence[DetectedPipe], em: float) -> None:
    """An in-line cleanout on a pipe takes the pipe's system (and records its size)."""
    cx, cy = (fx.bbox[0] + fx.bbox[2]) / 2, (fx.bbox[1] + fx.bbox[3]) / 2
    r = 0.5 * max(fx.bbox[2] - fx.bbox[0], fx.bbox[3] - fx.bbox[1])
    reach = min(r, 1.5 * em) + 0.25 * em
    # A cleanout serves a drainage line: a vent or water pipe passing the symbol, or the
    # symbol's own short strokes traced as pipe, is not the pipe it sits on.
    drains = [p for p in pipes if p.system in TERMINAL_SYSTEMS["cleanout"] and _polyline_len(p) >= 1.5 * em]
    near = _nearest_pipe(drains, cx, cy, reach + 0.5 * em) or _nearest_pipe(pipes, cx, cy, reach)
    if near is None:
        return
    pipe = near[0]
    if pipe.system and pipe.system != "UNKNOWN":
        fx.system = pipe.system
    fx.meta = {**(getattr(fx, "meta", None) or {}), "on_pipe": True, **({"size_in": pipe.size_in} if pipe.size_in else {})}

