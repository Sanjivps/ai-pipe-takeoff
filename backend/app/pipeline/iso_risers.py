"""Vertical pipe drawn in single-storey isometric riser diagrams (Track H of docs/realset/PLAN.md).

On a one-storey job the vertical pipe (drops from the overhead mains to the fixtures, waste and
vent stacks from below the slab to the vent header, the vent through the roof) is drawn only in
the not-to-scale isometric riser diagrams. Their drawn lengths mean nothing: drafters draw every
drop the same length (the client's set: 39.6-40.6 pt whatever the height). So the vertical pipe
is read from the *topology* of the diagram and the heights come from data, never from the
strokes (:mod:`app.takeoff.vertical_drops` turns anchors into feet with the project settings,
the AFF notes and a rough-in table).

:func:`find_iso_drops` (per sheet, pure) reads each isometric riser view (a riser view whose
horizontal pipes run at +/-30 degrees):

* vertical strokes of the traced pipe are merged into *chains* (one vertical line on paper,
  broken by floor-line ellipses and labels);
* on each chain the *events*, from top to bottom: its two ends, floor-line ellipses (a small
  flat ellipse the chain passes through: the finished floor), and junctions with the other pipes
  of the view;
* each event gets an *anchor*, the elevation it stands for:

  - ``roof``: the chain's top end under a ``VTR`` note (vent through the roof);
  - ``overhead``: a junction with a horizontal that also joins another chain (water main, vent
    header), or a chain top joining a horizontal;
  - ``floor``: a floor-line ellipse;
  - ``below_slab``: any junction or end below a floor-line ellipse of the chain (stack base,
    trap arms below the floor);
  - ``fixture:<type>:<supply|drain>[:<TAG>]``: an end or branch leading to a fixture tag
    (the fixture's rough-in height);
  - ``aff:<feet>[:<TAG>]``: the same, where an AFF note gives the height ('(4'-0" AFF)' under the
    tag, in the riser view or on a plan of the sheet);
  - ``end``: an end with nothing to read (a default height, with a warning).

  Junctions that lead nowhere readable (cleanout stubs, crossings) carry no anchor;
* every stretch between two anchored events is one vertical piece: a ``riser`` fitting (a riser
  mark) of kind ``drop`` at the stretch's middle, with the system, size and existing flag of
  the strokes along it and ``meta.riser = {kind: "drop", top, bottom, top_tag, bottom_tag, span:
  [y_top, y_bottom], em, vtr}``. The estimator can override its length like any riser.

Only views whose pipe is mostly isometric are read, so elevation riser diagrams (floor lines and
elevations, multi-storey: :mod:`app.pipeline.risers`) are left alone; the takeoff also skips these
pieces on a multi-storey project.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

import numpy as np

from app.pipeline import labels as label_parser
from app.pipeline.types import BBox, DetectedFitting, DetectedPipe, FixtureTag, PageData, View
from app.systems import SYSTEMS, TAG_TO_FIXTURE

__all__ = [
    "DRAIN_SYSTEMS",
    "DROP",
    "find_iso_drops",
    "find_note_drops",
    "leader_ends",
    "is_isometric",
    "parse_aff",
]

DROP = "drop"
RISER = "riser"
#: Systems whose fixture end is the drain (trap arm) rather than the supply.
DRAIN_SYSTEMS = frozenset({"SAN", "VENT", "STORM", "GW", "ID", "CD", "AW", "W", "SW", "OD", "RD"})
#: A stroke within this many degrees of vertical is vertical pipe.
VERTICAL_DEG = 4.0
#: Isometric horizontals run within this many degrees of +/-30.
ISO_DEG = 5.0
#: Share of a view's non-vertical pipe length at the isometric angles for it to be read.
ISO_SHARE = 0.4
#: A chain shorter than this (text heights) is a symbol stub, not a drop.
MIN_CHAIN_EM = 2.5
#: Pieces of one vertical line closer than this (text heights) are one chain (an ellipse or a
#: label breaks the stroke).
CHAIN_GAP_EM = 1.6
#: A pipe end this close to a chain (text heights) joins it.
JOIN_EM = 0.6
#: A fixture tag this close (text heights) to a chain end or branch end names the fixture there.
TAG_REACH_EM = 9.0
#: A traced "pipe" shorter than this (text heights) is a symbol stroke and joins nothing, unless it
#: carries a system (a branch cut short by its own inline label).
MIN_JOIN_EM = 2.0
#: Fixtures whose only connection is a floor outlet: their arm joins below the floor.
_FLOOR_ONLY = frozenset({"floor_drain", "floor_sink"})
#: A pipe through a chain no longer than this (text heights) joins fixtures on both sides of it.
SHORT_BRANCH_EM = 12.0
#: Network fittings where a pipe passing a chain joins it (else it only crosses).
_NODE_TYPES = frozenset({"tee", "wye", "cross"})
#: An AFF note this close (text heights) to a tag gives the tag's height.
AFF_TAG_EM = 3.5

# '(4'-0" AFF)', '4'-0" A.F.F.', '(12'-6"AFF)'; '3-0"AFF' (OCR drops the foot mark); '(36" AFF)' (inches)
_AFF = r"\s*A\.?\s*F\.?\s*F\.?(?![A-Z])"
_AFF_FT_RE = re.compile(r"(?P<ft>\d{1,2})\s*(?:'|’|FT)\s*-?\s*(?:(?P<inch>\d{1,2})\s*(?:\"|”|''|IN)?)?" + _AFF)
_AFF_DASH_RE = re.compile(r"(?P<ft>\d{1,2})\s*-\s*(?P<inch>\d{1,2})\s*(?:\"|”|'')" + _AFF)
_AFF_IN_RE = re.compile(r"(?<![\d'’-])(?P<inch>\d{1,3})\s*(?:\"|”|''|IN)" + _AFF)
_VTR_RE = re.compile(r"(?<![A-Z0-9])V\.?\s?T\.?\s?R\.?(?![A-Z0-9])")


def parse_aff(text: str) -> Optional[float]:
    """Feet above the finished floor in an AFF note ('(4'-0" AFF)' -> 4.0, '(36" AFF)' -> 3.0), or None."""
    s = " ".join(str(text or "").upper().split())
    if "AFF" not in s.replace(".", "").replace(" ", ""):
        return None
    for rx in (_AFF_FT_RE, _AFF_DASH_RE):
        m = rx.search(s)
        if m:
            ft, inch = float(m.group("ft")), float(m.group("inch") or 0.0)
            if inch >= 12.0 or ft > 60.0:
                return None
            return round(ft + inch / 12.0, 4)
    m = _AFF_IN_RE.search(s)
    if m and 0 < float(m.group("inch")) <= 240:
        return round(float(m.group("inch")) / 12.0, 4)
    return None


def _text_height(page: PageData) -> float:
    sizes = [float(t.size) for t in page.texts if t.size and 0.5 <= t.size <= 72.0]
    return float(np.median(sizes)) if sizes else 6.0


def _seg_angle(a: Sequence[float], b: Sequence[float]) -> float:
    """Undirected angle of a segment in degrees, 0..180 (display space, y down)."""
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0


def _is_vertical(a: Sequence[float], b: Sequence[float]) -> bool:
    return abs(_seg_angle(a, b) - 90.0) <= VERTICAL_DEG


def is_isometric(pipes: Sequence[DetectedPipe], em: float) -> bool:
    """Most of the pipe that is not vertical runs at +/-30 degrees, and some pipe is vertical."""
    iso = other = vert = 0.0
    for p in pipes:
        for a, b in zip(p.points, p.points[1:]):
            L = math.dist(a, b)
            if L < 0.3 * em:
                continue
            ang = _seg_angle(a, b)
            if abs(ang - 90.0) <= VERTICAL_DEG:
                vert += L
            elif abs(ang - 30.0) <= ISO_DEG or abs(ang - 150.0) <= ISO_DEG:
                iso += L
            else:
                other += L
    return vert >= MIN_CHAIN_EM * em and iso >= ISO_SHARE * (iso + other) and iso > 0


# ============================================================================ chains

@dataclass
class _Piece:
    y0: float
    y1: float
    x: float
    pipe: int  # index into the view's pipes


@dataclass
class _Chain:
    x: float
    y0: float
    y1: float
    pieces: list[_Piece] = field(default_factory=list)

    def covers(self, y: float, tol: float) -> bool:
        return self.y0 - tol <= y <= self.y1 + tol


@dataclass
class _Event:
    y: float
    kind: str  # top | bottom | floor | join
    anchor: Optional[str] = None
    tag: Optional[str] = None
    pipes: list[int] = field(default_factory=list)  # joining pipes (indexes)


def _chains(pipes: Sequence[DetectedPipe], em: float) -> list[_Chain]:
    pieces: list[_Piece] = []
    for i, p in enumerate(pipes):
        for a, b in zip(p.points, p.points[1:]):
            if math.dist(a, b) < 0.2 * em or not _is_vertical(a, b):
                continue
            pieces.append(_Piece(min(a[1], b[1]), max(a[1], b[1]), (a[0] + b[0]) / 2.0, i))
    pieces.sort(key=lambda q: q.x)
    columns: list[list[_Piece]] = []
    for q in pieces:
        if columns and abs(q.x - np.mean([c.x for c in columns[-1]])) <= 0.35 * em:
            columns[-1].append(q)
        else:
            columns.append([q])
    out: list[_Chain] = []
    for col in columns:
        col.sort(key=lambda q: q.y0)
        cur: Optional[_Chain] = None
        for q in col:
            if cur is not None and q.y0 - cur.y1 <= CHAIN_GAP_EM * em:
                cur.pieces.append(q)
                cur.y1 = max(cur.y1, q.y1)
                continue
            cur = _Chain(q.x, q.y0, q.y1, [q])
            out.append(cur)
    for c in out:
        w = [q.y1 - q.y0 for q in c.pieces]
        c.x = float(np.average([q.x for q in c.pieces], weights=[max(v, 1e-6) for v in w]))
    return [c for c in out if c.y1 - c.y0 >= MIN_CHAIN_EM * em]


def _floor_ellipses(page: PageData, view: View, em: float) -> list[tuple[float, float]]:
    """Centres of small flat ellipses (a horizontal circle seen in isometric) in the view."""
    out = []
    x0, y0, x1, y1 = view.bbox
    for p in page.paths:
        if p.fill is not None or not p.seg_ids:
            continue
        bx0, by0, bx1, by1 = p.bbox
        w, h = bx1 - bx0, by1 - by0
        if not (x0 <= bx0 and bx1 <= x1 and y0 <= by0 and by1 <= y1):
            continue
        if not (0.8 * em <= w <= 2.6 * em and 0.25 * em <= h <= 1.3 * em and 1.4 <= w / max(h, 1e-6) <= 3.4):
            continue
        if p.n_curves < 2 and len(p.seg_ids) < 8:  # an ellipse: curves, or a fine polyline
            continue
        out.append(((bx0 + bx1) / 2.0, (by0 + by1) / 2.0))
    return out


def _dist_bbox(b: Sequence[float], p: Sequence[float]) -> float:
    dx = max(b[0] - p[0], 0.0, p[0] - b[2])
    dy = max(b[1] - p[1], 0.0, p[1] - b[3])
    return math.hypot(dx, dy)


def _tag_box(t: FixtureTag) -> BBox:
    return t.enclosure_bbox or t.bbox


def _nearest_tag(tags: Sequence[FixtureTag], pts: Sequence[Sequence[float]], reach: float
                 ) -> Optional[tuple[float, FixtureTag]]:
    """The tag nearest any of ``pts`` within ``reach``; a tag that names no plumbing item (a
    time switch, a note bubble) counts as twice as far."""
    best = None
    for t in tags:
        weak = _fixture_type(t) == "other"
        for p in pts:
            d = min(_dist_bbox(_tag_box(t), p), _dist_bbox(t.bbox, p)) * (2.0 if weak else 1.0)
            if d <= reach and (best is None or d < best[0]):
                best = (d, t)
    return best


def _fixture_type(t: FixtureTag) -> str:
    if t.fixture_type and t.fixture_type != "other":
        return t.fixture_type
    base = re.sub(r"[-\s]?\d+[A-Z]?$", "", t.tag.upper())
    if base in ("WHA", "SA", "SHA"):  # water hammer / shock arrestor: on the main
        return "arrester"
    return TAG_TO_FIXTURE.get(base, t.fixture_type or "other")


def _aff_notes(page: PageData, em: float) -> list[tuple[BBox, float]]:
    out = []
    for t in page.texts:
        if not t.text or len(t.text) > 30 or abs(float(t.angle or 0.0)) > 3.0:
            continue
        v = parse_aff(t.text)
        if v is not None:
            out.append((tuple(t.bbox), v))  # type: ignore[arg-type]
    return out


def _tag_heights(tags: Sequence[FixtureTag], affs: Sequence[tuple[BBox, float]], em: float) -> dict[str, float]:
    """Tag text -> the AFF height written next to it anywhere on the sheet (the closest note
    within reach; a tag given two different heights on the sheet gets none)."""
    found: dict[str, set[float]] = {}
    for box, v in affs:
        c = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
        best = _nearest_tag(tags, [c, (box[0], c[1]), (box[2], c[1])], AFF_TAG_EM * em)
        if best is not None:
            found.setdefault(best[1].tag, set()).add(v)
    return {tag: next(iter(vs)) for tag, vs in found.items() if len(vs) == 1}


def _vtr_notes(page: PageData, view: View) -> list[tuple[BBox, Optional[float]]]:
    out = []
    x0, y0, x1, y1 = view.bbox
    for t in page.texts:
        s = (t.text or "").upper()
        if not s or len(s) > 40 or not _VTR_RE.search(s):
            continue
        b = t.bbox
        if not (x0 <= (b[0] + b[2]) / 2 <= x1 and y0 <= (b[1] + b[3]) / 2 <= y1):
            continue
        size = None
        lab = label_parser.parse_pipe_label(re.sub(r"\([^)]*\)", " ", s).strip())
        if lab is not None and lab.size_in:
            size = lab.size_in
        out.append((tuple(b), size))  # type: ignore[arg-type]
    return out


def leader_ends(page: PageData, box: BBox, em: float, region: Optional[BBox] = None) -> list[tuple[float, float]]:
    """Far ends of leader polylines (up to 3 segments) leaving a note's box (within ``region``)."""
    reach = 1.2 * em
    rg = region or (box[0] - 30 * em, box[1] - 30 * em, box[2] + 30 * em, box[3] + 30 * em)
    segs = [s for s in page.segments if not s.curve
            and rg[0] - em <= min(s.x1, s.x2) and max(s.x1, s.x2) <= rg[2] + em
            and rg[1] - em <= min(s.y1, s.y2) and max(s.y1, s.y2) <= rg[3] + em
            and math.hypot(s.x2 - s.x1, s.y2 - s.y1) <= 25 * em]
    ends: list[tuple[float, float]] = []
    frontier: list[tuple[float, float]] = []
    for s in segs:
        for (ax, ay), (bx, by) in (((s.x1, s.y1), (s.x2, s.y2)), ((s.x2, s.y2), (s.x1, s.y1))):
            if _dist_bbox(box, (ax, ay)) <= reach and _dist_bbox(box, (bx, by)) > reach:
                frontier.append((bx, by))
    ends += frontier
    for _ in range(2):
        nxt = []
        for p in frontier:
            for s in segs:
                for (ax, ay), (bx, by) in (((s.x1, s.y1), (s.x2, s.y2)), ((s.x2, s.y2), (s.x1, s.y1))):
                    if math.hypot(ax - p[0], ay - p[1]) <= 0.15 * em and math.hypot(bx - p[0], by - p[1]) > 0.3 * em:
                        nxt.append((bx, by))
        ends += nxt
        frontier = nxt[:50]
    return ends


# ============================================================================ the reader

def _role(system: str) -> str:
    return "drain" if system in DRAIN_SYSTEMS else "supply"


def _fixture_anchor(tag: FixtureTag, system: str, heights: dict[str, float]) -> str:
    if tag.tag in heights:
        return f"aff:{heights[tag.tag]:g}:{tag.tag}"
    ftype = _fixture_type(tag)
    if ftype == "arrester":
        return "overhead"
    return f"fixture:{ftype}:{_role(system)}:{tag.tag}"


def _majority(values: Sequence[tuple[Any, float]]) -> Any:
    acc: dict[Any, float] = {}
    for v, w in values:
        acc[v] = acc.get(v, 0.0) + w
    return max(acc.items(), key=lambda kv: kv[1])[0] if acc else None


def find_iso_drops(
    page: PageData,
    views: Sequence[View],
    pipes: Sequence[DetectedPipe],
    tags: Sequence[FixtureTag] = (),
    fittings: Sequence[DetectedFitting] = (),
) -> list[DetectedFitting]:
    """Vertical pieces of the isometric riser views of ``page`` (see the module docstring)."""
    em = _text_height(page)
    risers = [v for v in views or [] if v.kind == "riser"]
    if not risers:
        return []
    affs = _aff_notes(page, em)
    heights = _tag_heights(tags, affs, em)  # AFF notes anywhere on the sheet, by tag
    out: list[DetectedFitting] = []
    for view in risers:
        vp = [p for p in pipes if p.view_id == view.id and len(p.points) >= 2]
        if not vp or not is_isometric(vp, em):
            continue
        nodes = [(f.x, f.y) for f in fittings or () if f.view_id == view.id and f.type in _NODE_TYPES]
        out += _read_view(page, view, vp, [t for t in tags if _in(view.bbox, _tag_box(t))], heights, affs, em, nodes)
    return out


def _in(box: Sequence[float], b: Sequence[float]) -> bool:
    cx, cy = (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0
    return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]


def _length(pts: Sequence[Sequence[float]]) -> float:
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def _seg_dist(p: Sequence[float], a: Sequence[float], b: Sequence[float]) -> float:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def _along(pts: Sequence[Sequence[float]], p: Sequence[float]) -> float:
    """Position of the point of ``pts`` nearest ``p``: segment index + fraction."""
    best = (math.inf, 0.0)
    for k, (a, b) in enumerate(zip(pts, pts[1:])):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
        d = math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))
        if d < best[0]:
            best = (d, k + t)
    return best[1]


@dataclass
class _Contact:
    chain: int
    pipe: int
    y: float
    where: str  # top | bottom | inside
    far: tuple[float, float]  # the pipe's end farthest from the contact
    own: bool = False  # the chain's own pipe turning away from it
    at: float = 0.0  # position along the pipe's polyline (segment index + fraction)
    branch: bool = True  # the pipe starts here (a branch), rather than passing through


def _split_floors(chain: _Chain, floors: Sequence[float], em: float) -> list[tuple[_Chain, list[float]]]:
    """A vertical line through two floor-line ellipses is two stacks drawn one in front of the
    other: split it at the last change of pipe between each pair of floors."""
    if len(floors) < 2:
        return [(chain, list(floors))]
    cuts = []
    for f0, f1 in zip(floors, floors[1:]):
        bounds = sorted({q.y0 for q in chain.pieces if f0 + 0.5 * em < q.y0 < f1 - 0.5 * em}
                        | {q.y1 for q in chain.pieces if f0 + 0.5 * em < q.y1 < f1 - 0.5 * em})
        cuts.append(bounds[-1] if bounds else (f0 + f1) / 2.0)
    out = []
    lo = chain.y0
    edges = [*cuts, chain.y1]
    for k, hi in enumerate(edges):
        part = _Chain(chain.x, lo, hi, [q for q in chain.pieces if q.y1 > lo + 1e-6 and q.y0 < hi - 1e-6])
        out.append((part, [f for f in floors if lo < f < hi]))
        lo = hi
    return out


def _read_view(page: PageData, view: View, pipes: Sequence[DetectedPipe], tags: Sequence[FixtureTag],
               heights: dict[str, float], affs: Sequence[tuple[BBox, float]], em: float,
               nodes: Sequence[tuple[float, float]] = ()) -> list[DetectedFitting]:
    ellipses = _floor_ellipses(page, view, em)
    chains: list[_Chain] = []
    chain_floors: list[list[float]] = []
    for c in _chains(pipes, em):
        floors = sorted(cy for cx, cy in ellipses if abs(cx - c.x) <= 0.4 * em
                        and c.y0 + 1.5 * em <= cy <= c.y1 - 1.5 * em)
        for part, fl in _split_floors(c, floors, em):
            if part.y1 - part.y0 >= 0.5 * em and part.pieces:
                chains.append(part)
                chain_floors.append(fl)
    if not chains:
        return []
    join = JOIN_EM * em
    contacts: list[_Contact] = []
    for i, p in enumerate(pipes):
        pts = p.points
        short = _length(pts) < MIN_JOIN_EM * em
        if (short and (p.system not in SYSTEMS or p.system == "UNKNOWN" or _length(pts) < 0.8 * em)) or any(
                all(math.hypot(q[0] - ex, q[1] - ey) <= 1.6 * em for q in pts) for ex, ey in ellipses):
            continue  # a symbol stroke (floor-ellipse half, VTR tick, valve), not a pipe joining
        segs = [(a, b) for a, b in zip(pts, pts[1:]) if not (_is_vertical(a, b) and math.dist(a, b) >= 0.2 * em)]
        for ci, c in enumerate(chains):
            own = any(q.pipe == i for q in c.pieces)
            hits: list[tuple[float, Any, bool]] = []  # (y, point, the pipe ends / turns there)
            for nx, ny in nodes:  # a pipe through the chain at a tee / cross the network found
                if abs(nx - c.x) <= join and c.covers(ny, join) and not own \
                        and any(_seg_dist((nx, ny), a, b) <= join for a, b in segs):
                    hits.append((ny, (nx, ny), False))
            for e in (pts[0], pts[-1]):  # a pipe end on the chain
                if abs(e[0] - c.x) <= join and c.covers(e[1], join):
                    if own and _is_vertical(*(pts[:2] if e is pts[0] else pts[-2:])):
                        continue  # the chain's own vertical end
                    hits.append((e[1], e, True))
            for end_y in (c.y0, c.y1):  # a chain end on the pipe (a tee on a main, an elbow)
                if any(_seg_dist((c.x, end_y), a, b) <= join for a, b in segs):
                    hits.append((end_y, (c.x, end_y), False))
            for k in range(1, len(pts) - 1):  # the pipe turns from vertical to horizontal on the chain
                a, v, b = pts[k - 1], pts[k], pts[k + 1]
                if _is_vertical(a, v) != _is_vertical(v, b) and abs(v[0] - c.x) <= join and c.covers(v[1], join):
                    hits.append((v[1], v, True))
            seen: list[float] = []
            for y, at, ends in sorted(hits, key=lambda h: (not h[2], h[0])):  # branch ends first
                if any(abs(y - s) <= join for s in seen):
                    continue
                seen.append(y)
                where = "top" if abs(y - c.y0) <= join else "bottom" if abs(y - c.y1) <= join else "inside"
                if own and where == "inside":
                    continue  # the chain's own pipe bending inside the chain
                far = max((pts[0], pts[-1]), key=lambda q: math.dist(q, at))
                contacts.append(_Contact(ci, i, y, where, (float(far[0]), float(far[1])), own, _along(pts, at), ends))
    tops: dict[int, list[_Contact]] = {}  # pipe -> its contacts at chain tops
    for ct in contacts:
        if ct.where == "top":
            tops.setdefault(ct.pipe, []).append(ct)

    def main_to_other_top(ct: _Contact) -> bool:
        """The pipe runs level from this contact to another chain's top (a main / header): no
        vertical stretch of it in between."""
        pts = pipes[ct.pipe].points
        for o in tops.get(ct.pipe, []):
            if o.chain == ct.chain:
                continue
            lo, hi = sorted((ct.at, o.at))
            if not any(_is_vertical(pts[k], pts[k + 1]) and math.dist(pts[k], pts[k + 1]) >= 0.5 * em
                       for k in range(int(lo), min(int(math.ceil(hi)), len(pts) - 1))
                       if k + 1 > lo + 1e-6 and k < hi - 1e-6):
                return True
        return False
    by_chain: dict[int, list[_Contact]] = {}
    for ct in contacts:
        by_chain.setdefault(ct.chain, []).append(ct)

    vtr_tops: dict[int, Optional[float]] = {}
    for box, size in _vtr_notes(page, view):
        targets = leader_ends(page, box, em, view.bbox) + [((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)]
        best = None
        for ci, c in enumerate(chains):
            top = (c.x, c.y0)
            d = min(min(math.dist(top, t) for t in targets), _dist_bbox(box, top))
            if d <= 6.0 * em and (best is None or d < best[0]):
                best = (d, ci)
        if best is not None:
            vtr_tops[best[1]] = size
    view_affs = [(b, v) for b, v in affs if _in(view.bbox, b)]

    out: list[DetectedFitting] = []
    chain_events: list[list[_Event]] = []
    for ci, c in enumerate(chains):
        floors = chain_floors[ci]
        sys_major = _majority([(pipes[q.pipe].system, q.y1 - q.y0) for q in c.pieces]) or "UNKNOWN"
        events: list[_Event] = [_Event(c.y0, "top"), _Event(c.y1, "bottom")]
        events += [_Event(y, "floor", "floor") for y in floors]
        far: dict[int, list[tuple[float, float]]] = {}  # far ends of the branches leaving each event
        evc: dict[int, list[_Contact]] = {}
        for ct in by_chain.get(ci, []):
            ev = events[0] if ct.where == "top" else events[1] if ct.where == "bottom" else next(
                (e for e in events if e.kind == "join" and abs(e.y - ct.y) <= join), None)
            if ev is None:
                ev = _Event(ct.y, "join")
                events.append(ev)
            ev.pipes.append(ct.pipe)
            if ct.branch or ev.kind != "join":
                far.setdefault(id(ev), []).append(ct.far)
            elif _length(pipes[ct.pipe].points) <= SHORT_BRANCH_EM * em:
                # a short pipe through the stack: fixtures back to back on one cross
                far.setdefault(id(ev), []).extend((tuple(pipes[ct.pipe].points[0]), tuple(pipes[ct.pipe].points[-1])))
            evc.setdefault(id(ev), []).append(ct)
        events.sort(key=lambda e: e.y)

        for ev in events:
            if ev.anchor:
                continue
            here = (c.x, ev.y)
            sysname = _majority([(pipes[q.pipe].system, q.y1 - q.y0) for q in c.pieces
                                 if q.y0 - join <= ev.y <= q.y1 + join]) or sys_major
            if any(f < ev.y - 0.2 * em for f in floors):
                ev.anchor = "below_slab"
                continue
            if ev.kind == "top" and ci in vtr_tops:
                ev.anchor = "roof"
                continue
            if ev.kind in ("top", "bottom"):
                aff = next((v for b, v in view_affs if _dist_bbox(b, here) <= 2.0 * em), None)
                if aff is not None:
                    ev.anchor = f"aff:{aff:g}"
                    continue
            cts = evc.get(id(ev), [])
            if any(main_to_other_top(ct) for ct in cts) or (ev.kind == "top" and cts):
                ev.anchor = "overhead"  # a main / header joining other chains at their tops
                continue
            reach = [here, *far.get(id(ev), [])] if ev.kind != "top" else [here]
            cands = tags
            if sysname in DRAIN_SYSTEMS:  # a floor drain / floor sink joins below the floor, never up here
                cands = [t for t in tags if _fixture_type(t) not in _FLOOR_ONLY]
            hit = _nearest_tag(cands, reach if ev.kind != "join" else far.get(id(ev), []),
                               (TAG_REACH_EM if ev.kind != "top" else 3.0) * em)
            if hit is not None and _fixture_type(hit[1]) == "cleanout":
                if ev.kind == "join":
                    continue  # a cleanout tee: no height there
                hit = None
            if hit is not None:
                ev.anchor, ev.tag = _fixture_anchor(hit[1], sysname, heights), hit[1].tag
            elif ev.kind == "top":
                ev.anchor = "overhead"
            elif ev.kind == "bottom":
                # a stack ending on the drainage with no fixture there: the building drain under the slab
                ev.anchor = "below_slab" if ev.pipes and sysname in DRAIN_SYSTEMS else "end"
        chain_events.append(events)

    # two drops ending side by side at one height serve the same equipment (a water heater's
    # cold and hot connections): an end with nothing readable takes its neighbour's height
    for ci, events in enumerate(chain_events):
        ev = events[-1]
        if ev.anchor != "end":
            continue
        for cj, other in enumerate(chain_events):
            o = other[-1]
            if cj != ci and abs(o.y - ev.y) <= 0.5 * em and abs(chains[cj].x - chains[ci].x) <= 8.0 * em \
                    and (o.anchor or "").startswith(("fixture:", "aff:")):
                ev.anchor, ev.tag = o.anchor, o.tag
                break

    for ci, c in enumerate(chains):
        events = chain_events[ci]
        anchored = [e for e in events if e.anchor]
        # a vent carries no water: below a stack's highest fixture drain (or the floor) a stretch
        # drawn in the vent's pen is the drain, sized like the drain pipe it runs down to
        wet_from = next((e.y for e in anchored if e.anchor == "floor" or (e.anchor or "").endswith(":drain")
                         or ":drain:" in (e.anchor or "")), None)
        # the drain it carries: the trap arm at the highest fixture drain, else the drain the
        # stack runs down to (its lowest drainage contact)
        drains = sorted((ct for ct in by_chain.get(ci, []) if ct.y >= (wet_from or math.inf) - join
                         and pipes[ct.pipe].system in DRAIN_SYSTEMS and pipes[ct.pipe].system != "VENT"),
                        key=lambda ct: ct.y)
        at_arm = [ct for ct in drains if wet_from is not None and abs(ct.y - wet_from) <= join and ct.branch]
        pick = at_arm[0] if at_arm else (drains[-1] if drains else None)
        drain = pipes[pick.pipe] if pick is not None else None
        for order, (a, b) in enumerate(zip(anchored, anchored[1:])):
            if b.y - a.y < 0.05 * em:
                continue
            span = [(q, min(q.y1, b.y) - max(q.y0, a.y)) for q in c.pieces]
            span = [(q, w) for q, w in span if w > 0]
            if not span:
                continue
            system = _majority([(pipes[q.pipe].system or "UNKNOWN", w) for q, w in span]) or "UNKNOWN"
            if system not in SYSTEMS:  # an unread label: the system of the pipe it hangs from
                above = [pipes[ct.pipe].system for ct in by_chain.get(ci, []) if ct.where == "top" and not ct.own
                         and pipes[ct.pipe].system in SYSTEMS]
                system = above[0] if above else system
            sized = [(pipes[q.pipe].size_in, w) for q, w in span if pipes[q.pipe].size_in]
            size = _majority(sized) if sized else None
            existing = all(pipes[q.pipe].existing for q, _w in span)
            if system == "VENT" and wet_from is not None and a.y >= wet_from - join:
                system, size = ("SAN", size) if drain is None else (drain.system, drain.size_in or size)
            riser: dict[str, Any] = {"kind": DROP, "top": a.anchor, "bottom": b.anchor, "chain": ci, "order": order,
                                     "span": [round(a.y, 2), round(b.y, 2)], "em": round(em, 3),
                                     "roof": a.anchor == "roof"}
            if a.tag:
                riser["top_tag"] = a.tag
            if b.tag:
                riser["bottom_tag"] = b.tag
            if a.anchor == "roof" and a.kind == "top" and ci in vtr_tops:
                riser["vtr"] = vtr_tops[ci] or size
            out.append(DetectedFitting(
                x=round(c.x, 3), y=round((a.y + b.y) / 2.0, 3), type=RISER,
                system=system if system in SYSTEMS else "UNKNOWN", size_in=size, view_id=view.id,
                confidence=0.6, existing=existing, meta={"detector": "iso_riser", "riser": riser},
            ))
    return out


# ============================================================================ 'DOWN WALL' notes

#: A keyed note that sends a pipe down a wall (or a chase) to a receptor.
_DOWN_RE = re.compile(r"\bDOWN\s+(?:THE\s+|IN\s+)?(?:WALL|CHASE|COLUMN)S?\b")
_SIZE_RE = re.compile(r"(?<![\d/])(\d{1,2}\s+\d/\d{1,2}|\d/\d{1,2}|\d{1,2})\s*(?:\"|”|''|IN\b)")
_NOTE_SYSTEMS = (("CONDENSATE", "CD"), ("INDIRECT", "ID"), ("RELIEF", "ID"), ("DRAIN PAN", "ID"),
                 ("PAN DRAIN", "ID"), ("WASTE", "SAN"), ("VENT", "VENT"))
#: Where the pipe starts: equipment named in the note (fixture type), else the overhead piping.
_SOURCES = (("WATER HEATER", "water_heater"), ("HUMIDIFIER", "humidifier"), ("ICE MACHINE", "other"),
            ("WATER COOLER", "drinking_fountain"), ("EXPANSION TANK", "expansion_tank"))
#: Where it ends: the receptor named in the note.
_RECEPTORS = (("JANITOR", "mop_sink"), ("MOP SINK", "mop_sink"), ("MOP BASIN", "mop_sink"),
              ("SERVICE SINK", "mop_sink"), ("FLOOR SINK", "floor_sink"), ("FLOOR DRAIN", "floor_drain"),
              ("HUB DRAIN", "floor_drain"), ("SINK", "sink"))


def _note_size(text: str) -> Optional[float]:
    m = _SIZE_RE.search(text)
    if not m:
        return None
    lab = label_parser.parse_pipe_label(f'{m.group(1)}"V')
    return lab.size_in if lab is not None else None


def find_note_drops(page: PageData, views: Sequence[View], tags: Sequence[FixtureTag] = ()) -> list[DetectedFitting]:
    """Vertical drops a keyed note describes ('ROUTE ... PIPE DOWN WALL AND TERMINATE INTO
    JANITOR'S SINK'): one per note, or one per marker in the view that shows it most often, at
    the marker (or the note when no marker was found). Pieces of kind ``drop`` from the equipment
    the note names (its AFF note, else its rough-in height, else the overhead piping) to the
    receptor it names (``fixture:<type>:receptor``)."""
    try:
        from app.pipeline import notes as note_reader
        found = note_reader.extract_notes(page)
    except Exception:  # noqa: BLE001 - optional facts
        return []
    em = _text_height(page)
    heights = _tag_heights(tags, _aff_notes(page, em), em)
    markers = found.get("markers") or []
    out: list[DetectedFitting] = []
    for bi, block in enumerate(found.get("blocks") or []):
        if block.get("kind") != "keyed":
            continue
        for item in block.get("items") or []:
            text = " ".join(str(item.get("text") or "").upper().split())
            if not _DOWN_RE.search(text):
                continue
            system = next((code for word, code in _NOTE_SYSTEMS if word in text), "UNKNOWN")
            source = next((ftype for word, ftype in _SOURCES if word in text), None)
            receptor = next((ftype for word, ftype in _RECEPTORS if word in text), None)
            if source is None:
                top = "overhead"
            else:
                tag = next((t for t in tags if _fixture_type(t) == source and t.tag in heights), None)
                top = f"aff:{heights[tag.tag]:g}:{tag.tag}" if tag is not None else f"fixture:{source}:supply"
            bottom = f"fixture:{receptor}:receptor" if receptor else "end"
            # 'RELIEF AND DRAIN PAN PIPES': two pipes go down
            pipes_n = 2 if re.search(r"\bAND\b[^.]*\bPIPES\b", text.split("DOWN")[0]) else 1
            spots = [markers[i] for i in item.get("markers") or [] if 0 <= i < len(markers)]
            per_view: dict[Any, list[dict]] = {}
            for mk in spots:
                b = mk.get("bbox") or [0, 0, 0, 0]
                c = ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)
                v = next((v for v in views if _in(v.bbox, (c[0], c[1], c[0], c[1]))), None)
                per_view.setdefault(v.id if v is not None else None, []).append({"c": c})
            best = max(per_view.values(), key=len) if per_view else []
            where = [p["c"] for p in best] or [((item["bbox"][0] + item["bbox"][2]) / 2.0,
                                                 (item["bbox"][1] + item["bbox"][3]) / 2.0)]
            for k, (x, y) in enumerate(where):
                vw = next((v for v in views if _in(v.bbox, (x, y, x, y))), None)
                for j in range(pipes_n):
                    out.append(DetectedFitting(
                        x=round(x, 3), y=round(y + j * 0.5 * em, 3), type=RISER, system=system,
                        size_in=_note_size(text), view_id=vw.id if vw is not None else None, confidence=0.5,
                        meta={"detector": "note_drop", "riser": {
                            "kind": DROP, "top": top, "bottom": bottom, "note": text[:120],
                            "chain": 100000 + bi * 1000 + int(re.sub(r"\D", "", str(item.get("number") or "0"))[:3] or 0) * 10 + k * 2 + j,
                            "order": 0, "em": round(em, 3)}},
                    ))
    return out
