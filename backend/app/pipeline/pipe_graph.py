"""Geometry core of pipe detection: raw CAD segments -> clean planar pipe graph.

This module knows nothing about systems, sizes or labels semantics; it turns the
stroked segments of the pipe styles into a graph whose nodes are pipe joints and whose
edges are straight pipe pieces. ``pipe_network`` builds runs and fittings on top of it.

Pipeline (all steps vectorized or spatially indexed; nothing is quadratic):

1. **Line clustering** (:func:`cluster_lines`). Segments are grouped by style, then by
   direction (chain clustering of the angle, tolerance ~0.15 deg) and finally by their
   offset from a common reference line (chain clustering, ~0.3 pt). Each cluster is one
   infinite *line*; every segment becomes an interval ``[t0, t1]`` on it.
2. **Collinear merge** (:func:`merge_collinear`). Overlapping / touching intervals of a
   line are united into *pieces*. Where two drawn segments meet end-to-start the
   position is remembered as a *soft joint*: on clean CAD exports that is where one run
   ends and the next begins (reducers, new-to-existing transitions).
3. **Gap bridging** (:func:`bridge_gaps`). Remaining collinear gaps (exploded dashes,
   sloppy joints, inline label breaks, crossing breaks) are offered to a caller-supplied
   judge which decides from the context (text in the gap, a pipe crossing it ...).
4. **Graph** (:func:`build_graph`). Endpoints lying on another piece's interior split
   it (T-junctions); endpoints within the snap tolerance are clustered into one node
   placed at the least-squares intersection of the incident lines (so sloppy elbows
   become exact corners). Pieces crossing without an endpoint stay crossings. Overshoot
   stubs and tiny fragments are pruned.

Risers (small empty circles at a pipe end) are found by :func:`find_risers`; filleted
bends (arc chords between two straight pipes) by :func:`bend_chains`.

Coordinates are display-space PDF points (see ``types.py``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .types import PageData

__all__ = [
    "Tolerances",
    "Lines",
    "Pieces",
    "Gap",
    "PipeGraph",
    "cluster_lines",
    "merge_collinear",
    "bridge_gaps",
    "bridge_dash_runs",
    "build_graph",
    "find_risers",
    "subgraph",
    "bend_chains",
    "angle_deg",
    "unit",
]

REFERENCE_TEXT_PT = 7.0  # label font size the default tolerances are tuned for (3/32" CAD text)


# --------------------------------------------------------------------------- tolerances

@dataclass(frozen=True)
class Tolerances:
    """All distances used by the geometry, scaled by the drawing's text size.

    ``scale`` is ``label font size / 7 pt``: a half-size print (11x17 of a 22x34 sheet)
    has half-size text *and* half-size gaps, so every tolerance shrinks with it.
    """

    scale: float  # drawing scale factor relative to a full-size sheet
    text: float  # typical pipe-label font size, pt
    snap: float  # endpoint snapping / T-junction tolerance
    join: float  # collinear end-to-start contact merged unconditionally
    dash_gap: float  # empty collinear gap bridged without further evidence
    bridge: float  # collinear gap bridged when something (text, symbol) sits in it
    cross_gap: float  # longest crossing break (gap with a pipe passing through it)
    min_len: float  # isolated fragments shorter than this are dropped
    ang: float = math.radians(0.15)  # direction tolerance for collinear clustering (rad)
    rho: float = 0.3  # offset tolerance for collinear clustering (pt)

    @classmethod
    def build(cls, text_size: float, snap_pt: float, gap_bridge_pt: float, min_len_pt: float) -> "Tolerances":
        s = float(np.clip(text_size / REFERENCE_TEXT_PT, 0.3, 2.5)) if text_size > 0 else 1.0
        snap = snap_pt * s
        return cls(
            scale=s,
            text=REFERENCE_TEXT_PT * s,
            snap=snap,
            join=0.6 * snap,
            dash_gap=1.8 * snap,
            bridge=gap_bridge_pt * s,
            cross_gap=6.0 * snap,
            min_len=min_len_pt * s,
            rho=max(0.12, 0.12 * snap),
        )


# --------------------------------------------------------------------------- helpers

def unit(v: np.ndarray) -> np.ndarray:
    """Row-wise unit vectors (zero rows stay zero)."""
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return np.divide(v, n, out=np.zeros_like(v, dtype=float), where=n > 0)


def angle_deg(u: Sequence[float], v: Sequence[float]) -> float:
    """Unsigned angle between two direction vectors, degrees in [0, 180]."""
    nu = math.hypot(u[0], u[1])
    nv = math.hypot(v[0], v[1])
    if nu == 0 or nv == 0:
        return 0.0
    c = (u[0] * v[0] + u[1] * v[1]) / (nu * nv)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def _chain_groups(values: np.ndarray, tol: float, breaks: Optional[np.ndarray] = None) -> np.ndarray:
    """Group ids for already-sorted ``values``: a new group starts where the step exceeds
    ``tol`` or where ``breaks`` is True."""
    if len(values) == 0:
        return np.zeros(0, dtype=np.int64)
    new = np.empty(len(values), dtype=bool)
    new[0] = True
    new[1:] = np.diff(values) > tol
    if breaks is not None:
        new |= breaks
    return np.cumsum(new) - 1


# --------------------------------------------------------------------------- lines

@dataclass
class Lines:
    """Infinite lines (collinear clusters) and the interval of every segment on them."""

    seg_line: np.ndarray  # (n,) line id per input segment
    seg_t0: np.ndarray  # (n,) interval start along the line (t0 <= t1)
    seg_t1: np.ndarray
    origin: np.ndarray  # (k, 2) reference point of each line
    u: np.ndarray  # (k, 2) unit direction
    rho: np.ndarray  # (k,) offset of the line from ``origin`` along the normal
    group: np.ndarray  # (k,) style group of the line

    @property
    def normal(self) -> np.ndarray:
        return np.stack([-self.u[:, 1], self.u[:, 0]], axis=1)

    def points(self, line: np.ndarray, t: np.ndarray) -> np.ndarray:
        """Points at parameter ``t`` on lines ``line`` -> (n, 2)."""
        n = self.normal[line]
        return self.origin[line] + self.u[line] * t[:, None] + n * self.rho[line][:, None]

    def __len__(self) -> int:
        return len(self.u)


def cluster_lines(xy: np.ndarray, group: np.ndarray, tol: Tolerances) -> Lines:
    """Cluster segments ``xy`` (n, 4) of style groups ``group`` (n,) into lines."""
    n = len(xy)
    if n == 0:
        z = np.zeros(0)
        return Lines(np.zeros(0, np.int64), z, z, np.zeros((0, 2)), np.zeros((0, 2)), z, np.zeros(0, np.int64))
    d = xy[:, 2:] - xy[:, :2]
    length = np.hypot(d[:, 0], d[:, 1])
    theta = np.arctan2(d[:, 1], d[:, 0]) % np.pi
    theta[theta >= np.pi - tol.ang] -= np.pi  # keep near-horizontal lines in one cluster
    order = np.lexsort((theta, group))
    g_sorted = group[order]
    brk = np.r_[True, g_sorted[1:] != g_sorted[:-1]]
    dir_id_sorted = _chain_groups(theta[order], tol.ang, brk)
    dir_id = np.empty(n, dtype=np.int64)
    dir_id[order] = dir_id_sorted
    n_dir = int(dir_id.max()) + 1

    # representative direction + centroid per direction cluster (length weighted)
    w = np.maximum(length, 1e-6)
    sw = np.bincount(dir_id, w, n_dir)
    th_rep = np.bincount(dir_id, theta * w, n_dir) / sw
    mid = (xy[:, :2] + xy[:, 2:]) / 2.0
    cx = np.bincount(dir_id, mid[:, 0] * w, n_dir) / sw
    cy = np.bincount(dir_id, mid[:, 1] * w, n_dir) / sw
    ux, uy = np.cos(th_rep), np.sin(th_rep)
    # offset of every segment midpoint from its cluster's reference line
    rho = ux[dir_id] * (mid[:, 1] - cy[dir_id]) - uy[dir_id] * (mid[:, 0] - cx[dir_id])
    order2 = np.lexsort((rho, dir_id))
    d_sorted = dir_id[order2]
    brk2 = np.r_[True, d_sorted[1:] != d_sorted[:-1]]
    line_sorted = _chain_groups(rho[order2], tol.rho, brk2)
    line = np.empty(n, dtype=np.int64)
    line[order2] = line_sorted
    k = int(line.max()) + 1

    line_dir = np.zeros(k, dtype=np.int64)
    line_dir[line] = dir_id
    sw_l = np.bincount(line, w, k)
    rho_l = np.bincount(line, rho * w, k) / sw_l
    origin = np.stack([cx[line_dir], cy[line_dir]], axis=1)
    u = np.stack([ux[line_dir], uy[line_dir]], axis=1)
    rel1 = xy[:, :2] - origin[line]
    rel2 = xy[:, 2:] - origin[line]
    ta = rel1[:, 0] * u[line, 0] + rel1[:, 1] * u[line, 1]
    tb = rel2[:, 0] * u[line, 0] + rel2[:, 1] * u[line, 1]
    line_group = np.zeros(k, dtype=np.int64)
    line_group[line] = group
    return Lines(line, np.minimum(ta, tb), np.maximum(ta, tb), origin, u, rho_l, line_group)


# --------------------------------------------------------------------------- pieces

@dataclass
class Pieces:
    """Maximal collinear stretches of linework on each line."""

    line: np.ndarray  # (m,) line id
    t0: np.ndarray  # (m,)
    t1: np.ndarray  # (m,)
    joints: list[list[float]]  # per piece: soft-joint parameters (t) strictly inside
    seg_piece: np.ndarray  # (n,) piece of every input segment
    bridged: list[list[tuple[float, float, str]]] = field(default_factory=list)  # per piece: (t0, t1, reason)
    #: per piece: parameters of drawn joint marks (ticks across the pipe at a fitting's end):
    #: nodes like ``joints``, but known joints of a fitting rather than polyline ends
    marks: list[list[float]] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.line)

    def xy(self, lines: Lines) -> np.ndarray:
        """(m, 4) endpoint coordinates."""
        a = lines.points(self.line, self.t0)
        b = lines.points(self.line, self.t1)
        return np.hstack([a, b])


def merge_collinear(lines: Lines, tol: Tolerances, seg_path: Optional[np.ndarray] = None,
                    seg_id: Optional[np.ndarray] = None) -> Pieces:
    """Unite overlapping / touching intervals per line.

    Where one drawn segment ends and the next one starts (touching or overlapping by up
    to two snap tolerances) a *joint* is recorded: it is where a drafter ended a
    polyline, i.e. a run boundary candidate, and - when another pipe passes through it -
    a junction (two branches meeting a main from opposite sides).

    With ``seg_path`` / ``seg_id`` (PDF path and segment id of every input segment), a
    collinear vertex *inside* one continuous path (consecutive segments of the same
    path, e.g. a many-vertex LWPOLYLINE) is not a joint: the drafter did not end the
    polyline there, and a pipe crossing near such a vertex must stay a plain crossing."""
    n = len(lines.seg_line)
    if n == 0:
        z = np.zeros(0)
        return Pieces(np.zeros(0, np.int64), z, z, [], np.zeros(0, np.int64), [])
    order = np.lexsort((lines.seg_t0, lines.seg_line))
    ln = lines.seg_line[order]
    a = lines.seg_t0[order]
    b = lines.seg_t1[order]
    span = float(max(np.abs(a).max(), np.abs(b).max())) * 2.0 + 10.0 * tol.join + 1.0
    off = ln.astype(float) * span
    runmax = np.maximum.accumulate(b + off) - off
    prev = np.empty(n)
    prev[0] = -np.inf
    prev[1:] = runmax[:-1]
    new_line = np.r_[True, ln[1:] != ln[:-1]]
    prev[new_line] = -np.inf
    start = new_line | (a > prev + tol.join)
    pid_sorted = np.cumsum(start) - 1
    m = int(pid_sorted[-1]) + 1
    first = np.nonzero(start)[0]
    last = np.r_[first[1:] - 1, n - 1]
    p_line = ln[first]
    p_t0 = a[first]
    p_t1 = runmax[last]
    # end-to-start contacts (touching, or overlapping by a sloppy couple of points)
    joint_mask = (~start) & (a - prev <= tol.join) & (a - prev >= -2.0 * tol.snap)
    if seg_path is not None and seg_id is not None and n > 1:
        sp, si = seg_path[order], seg_id[order]
        same_path = np.r_[False, (sp[1:] == sp[:-1]) & (sp[1:] >= 0) & (np.abs(si[1:] - si[:-1]) == 1)]
        joint_mask &= ~same_path
    joints: list[list[float]] = [[] for _ in range(m)]
    for i in np.nonzero(joint_mask)[0]:
        t = 0.5 * (a[i] + prev[i])
        p = pid_sorted[i]
        if p_t0[p] + tol.join < t < p_t1[p] - tol.join:
            joints[p].append(float(t))
    seg_piece = np.empty(n, dtype=np.int64)
    seg_piece[order] = pid_sorted
    return Pieces(p_line, p_t0, p_t1, joints, seg_piece, [[] for _ in range(m)])


@dataclass(frozen=True)
class Gap:
    """A collinear gap between two consecutive pieces of one line."""

    line: int
    before: int  # piece index (in the input Pieces) ending at ``a``
    after: int  # piece index starting at ``b``
    a: tuple[float, float]  # end of the piece before
    b: tuple[float, float]  # start of the piece after
    u: tuple[float, float]  # line direction
    length: float


GapJudge = Callable[[Gap], Optional[str]]


def bridge_gaps(lines: Lines, pieces: Pieces, tol: Tolerances, judge: GapJudge, max_gap: float) -> Pieces:
    """Merge consecutive pieces of a line whose gap the ``judge`` accepts.

    ``judge`` returns a short reason ("dash", "label", "crossing", ...) to bridge or
    ``None`` to keep the gap. Only gaps up to ``max_gap`` are offered.
    """
    m = len(pieces)
    if m == 0:
        return pieces
    order = np.lexsort((pieces.t0, pieces.line))
    xy = pieces.xy(lines)
    root_of = np.arange(m)  # piece -> first piece of its bridged chain
    bridged_at: dict[int, list[tuple[float, float, str]]] = {}
    for k in range(1, m):
        i, j = int(order[k - 1]), int(order[k])
        if pieces.line[i] != pieces.line[j]:
            continue
        g = float(pieces.t0[j] - pieces.t1[i])
        if g > max_gap:
            continue
        ln = int(pieces.line[i])
        gap = Gap(ln, i, j, (float(xy[i, 2]), float(xy[i, 3])), (float(xy[j, 0]), float(xy[j, 1])),
                  (float(lines.u[ln, 0]), float(lines.u[ln, 1])), max(g, 0.0))
        reason = judge(gap) if g > 0 else "touch"
        if reason:
            root_of[j] = root_of[i]
            bridged_at.setdefault(int(root_of[i]), []).append((float(pieces.t1[i]), float(pieces.t0[j]), reason))
    uniq, new_id = np.unique(root_of, return_inverse=True)
    k = len(uniq)
    t0 = np.full(k, np.inf)
    t1 = np.full(k, -np.inf)
    np.minimum.at(t0, new_id, pieces.t0)
    np.maximum.at(t1, new_id, pieces.t1)
    line = np.zeros(k, dtype=np.int64)
    line[new_id] = pieces.line
    joints: list[list[float]] = [[] for _ in range(k)]
    bridged: list[list[tuple[float, float, str]]] = [[] for _ in range(k)]
    for old in range(m):
        joints[new_id[old]].extend(pieces.joints[old])
        bridged[new_id[old]].extend(pieces.bridged[old] if pieces.bridged else [])
    for root, items in bridged_at.items():
        bridged[new_id[root]].extend(items)
    return Pieces(line, t0, t1, joints, new_id[pieces.seg_piece], bridged)


def bridge_dash_runs(lines: Lines, pieces: Pieces, tol: Tolerances) -> Pieces:
    """Join the dashes of exploded dashed lines (loose dash segments with a regular gap).

    A gap is a dash-pattern gap when both neighbours are short (dash-like) and an adjacent
    gap on the same line has about the same length. Such gaps are bridged whatever passes
    through them: a dashed vent crossing a water line must stay one line, even where the
    water line happens to run through one of its dash gaps.
    """
    m = len(pieces)
    if m < 3:
        return pieces
    order = np.lexsort((pieces.t0, pieces.line))
    ln = pieces.line[order]
    t0, t1 = pieces.t0[order], pieces.t1[order]
    plen = t1 - t0
    same = ln[1:] == ln[:-1]
    gap = t0[1:] - t1[:-1]
    short = plen <= 4.0 * tol.text
    cand = same & (gap > 0) & (gap <= max(tol.dash_gap, 1.6 * tol.text)) & short[:-1] & short[1:]
    ok = np.zeros(len(gap), dtype=bool)
    for k in np.nonzero(cand)[0]:
        for n in (k - 1, k + 1):
            if 0 <= n < len(gap) and cand[n]:
                g1, g2 = gap[k], gap[n]
                if abs(g1 - g2) <= 0.35 * max(g1, g2) + 0.2:
                    ok[k] = True
                    break
    pairs = {(int(order[k]), int(order[k + 1])) for k in np.nonzero(ok)[0]}
    if not pairs:
        return pieces
    return bridge_gaps(lines, pieces, tol, lambda g: "dash" if (g.before, g.after) in pairs else None,
                       max_gap=max(tol.dash_gap, 1.6 * tol.text))


# --------------------------------------------------------------------------- graph

@dataclass
class PipeGraph:
    """Undirected planar pipe graph. Edge ``e`` joins ``edges[e, 0]`` and ``edges[e, 1]``."""

    nodes: np.ndarray  # (k, 2)
    edges: np.ndarray  # (E, 2) node ids
    edge_line: np.ndarray  # (E,) line (collinear cluster) id the edge lies on
    edge_group: np.ndarray  # (E,) style group
    node_soft: np.ndarray  # (k,) True where the node came from a soft joint only
    _adj: Optional[list[list[int]]] = None

    @property
    def n_nodes(self) -> int:
        return len(self.nodes)

    @property
    def n_edges(self) -> int:
        return len(self.edges)

    def adjacency(self) -> list[list[int]]:
        if self._adj is None:
            adj: list[list[int]] = [[] for _ in range(self.n_nodes)]
            for e, (a, b) in enumerate(self.edges.tolist()):
                adj[a].append(e)
                adj[b].append(e)
            self._adj = adj
        return self._adj

    def degree(self) -> np.ndarray:
        if self.n_edges == 0:
            return np.zeros(self.n_nodes, dtype=np.int64)
        return np.bincount(self.edges.ravel(), minlength=self.n_nodes)

    def other(self, e: int, node: int) -> int:
        a, b = self.edges[e]
        return int(b if a == node else a)

    def edge_length(self) -> np.ndarray:
        if self.n_edges == 0:
            return np.zeros(0)
        d = self.nodes[self.edges[:, 1]] - self.nodes[self.edges[:, 0]]
        return np.hypot(d[:, 0], d[:, 1])

    def direction(self, e: int, node: int) -> tuple[float, float]:
        """Unit direction of edge ``e`` leaving ``node``."""
        o = self.other(e, node)
        d = self.nodes[o] - self.nodes[node]
        n = math.hypot(d[0], d[1])
        return (float(d[0] / n), float(d[1] / n)) if n > 0 else (0.0, 0.0)


def build_graph(lines: Lines, pieces: Pieces, tol: Tolerances, group_rank: Optional[np.ndarray] = None,
                compatible: Optional[np.ndarray] = None) -> PipeGraph:
    """Planar graph from bridged pieces: T-splits, endpoint snapping, soft-joint nodes.

    ``group_rank`` (per style group, lower = preferred) decides which style survives when
    two styles draw the same edge. ``compatible`` (groups x groups, bool) says which pens
    may connect at all (a gas line never tees into a waste line): incompatible pens only
    cross.
    """
    m = len(pieces)
    empty = PipeGraph(np.zeros((0, 2)), np.zeros((0, 2), np.int64), np.zeros(0, np.int64), np.zeros(0, np.int64),
                      np.zeros(0, bool))
    if m == 0:
        return empty
    xy = pieces.xy(lines)
    A, B = xy[:, :2], xy[:, 2:]
    D = B - A
    L = np.hypot(D[:, 0], D[:, 1])
    keep = L > 1e-6
    U = np.zeros_like(D)
    U[keep] = D[keep] / L[keep, None]
    Nrm = np.stack([-U[:, 1], U[:, 0]], axis=1)

    # --- probe points: piece endpoints and joints. A probe lying on the interior of a
    # non-parallel piece is a junction: that piece is split there (T-junction / cross).
    ends = np.vstack([A, B])  # (2m, 2)
    end_piece = np.r_[np.arange(m), np.arange(m)]
    j_piece: list[int] = []
    j_t: list[float] = []
    j_mark: list[bool] = []
    for p, ts in enumerate(pieces.joints):
        if ts and keep[p]:
            j_piece.extend([p] * len(ts))
            j_t.extend(ts)
            j_mark.extend([False] * len(ts))
    for p, ts in enumerate(pieces.marks or []):
        if ts and keep[p]:
            j_piece.extend([p] * len(ts))
            j_t.extend(ts)
            j_mark.extend([True] * len(ts))
    n_end = len(ends)
    if j_piece:
        jp = np.asarray(j_piece, dtype=np.int64)
        jpts = lines.points(pieces.line[jp], np.asarray(j_t, dtype=float))
        probes = np.vstack([ends, jpts])
        probe_piece = np.r_[end_piece, jp]
    else:
        probes, probe_piece = ends, end_piece
    is_joint = np.r_[np.zeros(n_end, bool), np.ones(len(probes) - n_end, bool)]
    moved = probes.copy()

    split_piece: list[int] = []
    split_pt: list[np.ndarray] = []
    split_src: list[int] = []  # probe index that caused the split
    geoms = shapely.linestrings(np.stack([A, B], axis=1))
    tree = shapely.STRtree(geoms)
    qi, qj = tree.query(shapely.points(probes), predicate="dwithin", distance=tol.snap)
    sel = (qj != probe_piece[qi]) & keep[qj] & keep[probe_piece[qi]]
    if compatible is not None:
        pg = lines.group[pieces.line]
        sel &= compatible[pg[probe_piece[qi]], pg[qj]]
    qi, qj = qi[sel], qj[sel]
    if len(qi):
        own = probe_piece[qi]
        rel = probes[qi] - A[qj]
        t = rel[:, 0] * U[qj, 0] + rel[:, 1] * U[qj, 1]
        perp = np.abs(rel[:, 0] * Nrm[qj, 0] + rel[:, 1] * Nrm[qj, 1])
        sin_ang = np.abs(U[own, 0] * U[qj, 1] - U[own, 1] * U[qj, 0])
        ok = (t > tol.snap) & (t < L[qj] - tol.snap) & (perp <= tol.snap) & (sin_ang >= math.sin(math.radians(15)))
        qi, qj, t, perp = qi[ok], qj[ok], t[ok], perp[ok]
        best: dict[int, tuple[float, int, float]] = {}
        allc: dict[int, list[tuple[int, float]]] = {}
        for i, j, tt, pp in zip(qi.tolist(), qj.tolist(), t.tolist(), perp.tolist()):
            allc.setdefault(i, []).append((j, tt))
            if i not in best or pp < best[i][0]:
                best[i] = (pp, j, tt)
        # a probe at the crossing point of two pipes (a branch starting where a stack crosses
        # a main) joins both: the second pipe is split at the same point
        second: list[tuple[int, int, np.ndarray]] = []
        for i, (_pp, j, _tt) in best.items():
            for j2, _t2 in allc[i]:
                if j2 == j:
                    continue
                den = U[j, 0] * U[j2, 1] - U[j, 1] * U[j2, 0]
                if abs(den) < math.sin(math.radians(30)):
                    continue
                w = A[j2] - A[j]
                q = A[j] + U[j] * ((w[0] * U[j2, 1] - w[1] * U[j2, 0]) / den)
                if np.hypot(*(q - probes[i])) <= tol.snap:
                    second.append((i, j2, q))
                    break
        for i, (_pp, j, tt) in sorted(best.items()):
            k = probe_piece[i]
            # exact intersection of the probe's line with the other piece's line
            denom = U[k, 0] * U[j, 1] - U[k, 1] * U[j, 0]
            pnt = A[j] + U[j] * tt
            if abs(denom) > 1e-9:
                w = A[j] - A[k]
                s = (w[0] * U[j, 1] - w[1] * U[j, 0]) / denom
                q = A[k] + U[k] * s
                if np.hypot(*(q - probes[i])) <= 2.0 * tol.snap:
                    pnt = q
            moved[i] = pnt
            split_piece.append(j)
            split_pt.append(pnt)
            split_src.append(i)
        for i, j2, q in second:
            split_piece.append(j2)
            split_pt.append(moved[i].copy())
            split_src.append(i)
    junction_joint = np.zeros(len(probes), dtype=bool)
    junction_joint[np.asarray(split_src, dtype=np.int64)] = True

    _close_elbow_gaps(moved, n_end, end_piece, junction_joint, U, keep, tol,
                      None if compatible is None else (compatible, lines.group[pieces.line]), L)

    n_split = len(split_pt)
    pts_all = np.vstack([moved] + ([np.asarray(split_pt)] if n_split else []))
    owner = np.r_[probe_piece, np.asarray(split_piece, dtype=np.int64)].astype(np.int64)
    is_mark = np.r_[np.zeros(n_end, bool), np.asarray(j_mark, dtype=bool)]
    is_soft_pt = np.r_[is_joint & ~junction_joint & ~is_mark, np.zeros(n_split, bool)]
    n_probe = len(probes)

    # --- cluster all node candidates
    kd = cKDTree(pts_all)
    pairs = kd.query_pairs(r=tol.snap, output_type="ndarray")
    npts = len(pts_all)
    if len(pairs) and compatible is not None:
        pg = lines.group[pieces.line]
        pairs = pairs[compatible[pg[owner[pairs[:, 0]]], pg[owner[pairs[:, 1]]]]]
    if len(pairs):
        mat = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(npts, npts))
        n_cl, cl = connected_components(mat, directed=False)
    else:
        n_cl, cl = npts, np.arange(npts)
    # the branch piece of a T split belongs to the split cluster as well (it is the same
    # point as the moved endpoint, so the KD clustering already joined them)

    # --- node positions: least-squares intersection of incident lines
    inc = np.unique(np.stack([cl, owner], axis=1), axis=0)  # (cluster, piece) incidences
    for i in range(n_split):  # the probe that caused a split also touches the main piece
        inc = np.vstack([inc, [cl[split_src[i]], split_piece[i]]])
    inc = np.unique(inc, axis=0)
    c_id, p_id = inc[:, 0], inc[:, 1]
    nx, ny = Nrm[p_id, 0], Nrm[p_id, 1]
    m00 = np.bincount(c_id, nx * nx, n_cl)
    m01 = np.bincount(c_id, nx * ny, n_cl)
    m11 = np.bincount(c_id, ny * ny, n_cl)
    proj = nx * A[p_id, 0] + ny * A[p_id, 1]
    v0 = np.bincount(c_id, nx * proj, n_cl)
    v1 = np.bincount(c_id, ny * proj, n_cl)
    det = m00 * m11 - m01 * m01
    cnt = np.bincount(cl, minlength=n_cl).astype(float)
    cen = np.stack([np.bincount(cl, pts_all[:, 0], n_cl) / cnt, np.bincount(cl, pts_all[:, 1], n_cl) / cnt], axis=1)
    node = cen.copy()
    good = det > 0.03  # at least two incident lines meeting at >= ~10 degrees
    with np.errstate(divide="ignore", invalid="ignore"):
        lx = (m11 * v0 - m01 * v1) / det
        ly = (m00 * v1 - m01 * v0) / det
    lsq = np.stack([lx, ly], axis=1)
    close = good & np.isfinite(lsq).all(axis=1) & (np.hypot(*(lsq - cen).T) <= 2.0 * tol.snap)
    node[close] = lsq[close]
    soft_only = np.bincount(cl, (~is_soft_pt).astype(float), n_cl) == 0

    # --- split pieces into edges between consecutive nodes along them
    e_a: list[int] = []
    e_b: list[int] = []
    e_piece: list[int] = []
    order = np.lexsort((owner,))
    owner_sorted = owner[order]
    bounds = np.searchsorted(owner_sorted, np.arange(m + 1))
    extra_for_piece: dict[int, list[int]] = {}
    for i in range(n_split):
        extra_for_piece.setdefault(split_piece[i], []).append(cl[n_probe + i])
    for p in range(m):
        if not keep[p]:
            continue
        idx = order[bounds[p]:bounds[p + 1]]
        cls = set(cl[idx].tolist())
        cls.update(extra_for_piece.get(p, []))
        if len(cls) < 2:
            continue
        cl_list = np.fromiter(cls, dtype=np.int64)
        rel = node[cl_list] - A[p]
        tt = rel[:, 0] * U[p, 0] + rel[:, 1] * U[p, 1]
        srt = cl_list[np.argsort(tt, kind="stable")]
        for c0, c1 in zip(srt[:-1], srt[1:]):
            if c0 != c1:
                e_a.append(int(c0))
                e_b.append(int(c1))
                e_piece.append(p)
    if not e_a:
        return empty
    edges = np.stack([np.asarray(e_a), np.asarray(e_b)], axis=1)
    e_piece_arr = np.asarray(e_piece, dtype=np.int64)
    e_line = pieces.line[e_piece_arr]
    e_group = lines.group[e_line]

    # --- duplicate edges (same node pair, overdrawn linework): keep the preferred style
    key = np.sort(edges, axis=1)
    rank = group_rank[e_group] if group_rank is not None else np.zeros(len(edges))
    seg_len = np.hypot(*(node[key[:, 1]] - node[key[:, 0]]).T)
    order_e = np.lexsort((-seg_len, rank, key[:, 1], key[:, 0]))
    ks = key[order_e]
    first = np.r_[True, (ks[1:] != ks[:-1]).any(axis=1)]
    sel_e = order_e[first]
    edges, e_line, e_group = key[sel_e], e_line[sel_e], e_group[sel_e]

    graph = PipeGraph(node, edges, e_line, e_group, soft_only.copy())
    graph = _prune(graph, tol)
    return graph


def _close_elbow_gaps(pts: np.ndarray, n_end: int, end_piece: np.ndarray, moved_mask: np.ndarray,
                      U: np.ndarray, keep: np.ndarray, tol: Tolerances,
                      compat: Optional[tuple[np.ndarray, np.ndarray]] = None,
                      length: Optional[np.ndarray] = None) -> None:
    """Sloppy corners: two non-parallel piece ends a little too far apart to snap, whose
    lines meet just beyond (or slightly before) both ends, are moved onto that corner.

    Where one end could close more than one corner, the tightest corner wins (the pair
    whose ends move least), ties broken by position: the result depends only on the
    geometry, never on the order the pieces happen to be listed in (which shifts whenever
    any other linework on the sheet changes). An end may move back into its own piece only
    a little (a sloppy overshoot), never across most of it: a short piece is not shrunk to
    nothing to close a corner at its other end."""
    if n_end < 2:
        return
    kd = cKDTree(pts[:n_end])
    pairs = kd.query_pairs(r=2.4 * tol.snap, output_type="ndarray")
    if len(pairs) == 0:
        return
    d = np.hypot(*(pts[pairs[:, 0]] - pts[pairs[:, 1]]).T)
    pairs = pairs[d > tol.snap]  # closer pairs simply cluster
    cands: list[tuple[float, float, float, int, int, np.ndarray]] = []
    for i, j in pairs.tolist():
        if moved_mask[i] or moved_mask[j]:
            continue
        pi, pj = end_piece[i], end_piece[j]
        if pi == pj or not (keep[pi] and keep[pj]):
            continue
        if compat is not None and not compat[0][compat[1][pi], compat[1][pj]]:
            continue
        denom = U[pi, 0] * U[pj, 1] - U[pi, 1] * U[pj, 0]
        if abs(denom) < math.sin(math.radians(20)):
            continue
        w = pts[j] - pts[i]
        s = (w[0] * U[pj, 1] - w[1] * U[pj, 0]) / denom
        x = pts[i] + U[pi] * s
        cost = max(float(np.hypot(*(x - pts[i]))), float(np.hypot(*(x - pts[j]))))
        if cost > 1.6 * tol.snap:
            continue
        if length is not None and not all(
                _outward(x - pts[k], U[end_piece[k]], k < n_end // 2) >= -min(0.5 * tol.snap, 0.25 * length[end_piece[k]])
                for k in (i, j)):
            continue
        cands.append((round(cost, 6), round(float(x[0]), 4), round(float(x[1]), 4), i, j, x))
    cands.sort(key=lambda c: c[:3])
    used = moved_mask[:n_end].copy()
    for _c, _x0, _x1, i, j, x in cands:
        if used[i] or used[j]:
            continue
        pts[i] = x
        pts[j] = x
        used[i] = used[j] = True


def _outward(d: np.ndarray, u: np.ndarray, is_start: bool) -> float:
    """How far displacement ``d`` moves a piece end outward (away from its own piece)."""
    s = float(d[0] * u[0] + d[1] * u[1])
    return -s if is_start else s


def subgraph(g: PipeGraph, keep: np.ndarray) -> PipeGraph:
    """The graph restricted to edges ``keep`` (bool per edge), node ids compacted."""
    edges = g.edges[keep]
    if len(edges) == 0:
        return PipeGraph(np.zeros((0, 2)), np.zeros((0, 2), np.int64), np.zeros(0, np.int64), np.zeros(0, np.int64),
                         np.zeros(0, bool))
    used = np.unique(edges.ravel())
    remap = -np.ones(g.n_nodes, dtype=np.int64)
    remap[used] = np.arange(len(used))
    return PipeGraph(g.nodes[used], remap[edges], g.edge_line[keep], g.edge_group[keep], g.node_soft[used])


def bend_chains(g: PipeGraph, edge_curve: np.ndarray) -> tuple[np.ndarray, list[list[int]]]:
    """Arcs (flattened curve edges) that are pipe bends: straight - arc - straight.

    Returns (edges to keep, bends as node paths). A chain of curve edges is a bend only
    when it is a simple path whose inner nodes join two curve edges and whose two end
    nodes each join exactly one straight pipe edge; any other curve linework (door
    swings, symbol arcs touching a pipe) is dropped.
    """
    keep = np.ones(g.n_edges, dtype=bool)
    if not edge_curve.any():
        return keep, []
    deg = g.degree()
    adj = g.adjacency()
    ce = np.nonzero(edge_curve)[0]
    k = g.n_nodes
    mat = coo_matrix((np.ones(len(ce)), (g.edges[ce, 0], g.edges[ce, 1])), shape=(k, k))
    _n, comp = connected_components(mat, directed=False)
    by_comp: dict[int, list[int]] = {}
    for e in ce.tolist():
        by_comp.setdefault(int(comp[g.edges[e, 0]]), []).append(e)
    bends: list[list[int]] = []
    for edges in by_comp.values():
        nodes = np.unique(g.edges[edges].ravel())
        ends = []
        ok = len(nodes) == len(edges) + 1
        for nd in nodes.tolist():
            n_curve = sum(1 for e in adj[nd] if edge_curve[e])
            if deg[nd] != 2:
                ok = False
                break
            if n_curve == 1:
                ends.append(nd)
            elif n_curve != 2:
                ok = False
                break
        if not ok or len(ends) != 2:
            keep[edges] = False
            continue
        # order the chain from one end to the other
        path, prev, cur = [ends[0]], -1, ends[0]
        while cur != ends[1]:
            nxt = next(e for e in adj[cur] if edge_curve[e] and g.other(e, cur) != prev)
            prev, cur = cur, g.other(nxt, cur)
            path.append(cur)
        bends.append(path)
    return keep, bends


def _prune(g: PipeGraph, tol: Tolerances) -> PipeGraph:
    """Drop overshoot stubs at junctions and tiny isolated fragments; compact node ids."""
    if g.n_edges == 0:
        return g
    alive = np.ones(g.n_edges, dtype=bool)
    length = g.edge_length()
    alive &= length > 1e-6
    for _ in range(3):
        deg = np.bincount(g.edges[alive].ravel(), minlength=g.n_nodes)
        a, b = g.edges[:, 0], g.edges[:, 1]
        stub = alive & (length < 1.5 * tol.snap) & (
            ((deg[a] == 1) & (deg[b] >= 3)) | ((deg[b] == 1) & (deg[a] >= 3)))
        if not stub.any():
            break
        alive &= ~stub
    edges = g.edges[alive]
    if len(edges) == 0:
        return PipeGraph(np.zeros((0, 2)), np.zeros((0, 2), np.int64), np.zeros(0, np.int64), np.zeros(0, np.int64),
                         np.zeros(0, bool))
    # tiny connected components
    k = g.n_nodes
    mat = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(k, k))
    _, comp = connected_components(mat, directed=False)
    elen = length[alive]
    comp_len = np.bincount(comp[edges[:, 0]], elen, minlength=k)
    keep_e = comp_len[comp[edges[:, 0]]] >= tol.min_len
    edges = edges[keep_e]
    e_line = g.edge_line[alive][keep_e]
    e_group = g.edge_group[alive][keep_e]
    used = np.unique(edges.ravel())
    remap = -np.ones(k, dtype=np.int64)
    remap[used] = np.arange(len(used))
    return PipeGraph(g.nodes[used], remap[edges], e_line, e_group, g.node_soft[used])


# --------------------------------------------------------------------------- risers

@dataclass(frozen=True)
class Circle:
    cx: float
    cy: float
    r: float
    path_id: int


def find_circles(page: PageData, r_min: float, r_max: float) -> list[Circle]:
    """Small, roughly round closed curve paths (riser / fixture circles)."""
    out: list[Circle] = []
    segs = page.segments
    for p in page.paths:
        if p.n_curves < 2 or not p.seg_ids or not p.style:
            continue
        x0, y0, x1, y1 = p.bbox
        w, h = x1 - x0, y1 - y0
        if w <= 0 or h <= 0 or not (0.8 <= w / h <= 1.25):
            continue
        r = (w + h) / 4.0
        if not (r_min <= r <= r_max):
            continue
        n_curve = sum(1 for i in p.seg_ids if 0 <= i < len(segs) and segs[i].curve)
        if n_curve < 0.8 * len(p.seg_ids):
            continue
        out.append(Circle((x0 + x1) / 2.0, (y0 + y1) / 2.0, r, p.id))
    return out


def find_risers(graph: PipeGraph, page: PageData, tol: Tolerances,
                seg_xy: np.ndarray, seg_path: np.ndarray) -> dict[int, tuple[float, float]]:
    """Dead-end nodes that stop at the edge of a small *empty* circle -> riser.

    Convention (client set and generator): a riser is drawn as a small circle at the pipe
    end; the pipe stops at the circle's edge, pointing at its centre. Fixture circles
    (floor drains, cleanouts, tanks) either contain linework, are much larger, or have
    the pipe running to their centre, so they are rejected.

    ``seg_xy``/``seg_path`` are the stroked segments of the page (any style, curves
    included), used for the emptiness test. Returns {node id: circle centre}.
    """
    if graph.n_edges == 0:
        return {}
    circles = find_circles(page, 0.22 * tol.text, 0.95 * tol.text)
    if not circles:
        return {}
    deg = graph.degree()
    dead = np.nonzero(deg == 1)[0]
    if len(dead) == 0:
        return {}
    centers = np.array([(c.cx, c.cy) for c in circles])
    radii = np.array([c.r for c in circles])
    kd = cKDTree(centers)
    seg_tree = shapely.STRtree(shapely.linestrings(seg_xy.reshape(-1, 2, 2))) if len(seg_xy) else None
    adj = graph.adjacency()
    out: dict[int, tuple[float, float]] = {}
    empty_cache: dict[int, bool] = {}
    for nd in dead.tolist():
        p = graph.nodes[nd]
        e = adj[nd][0]
        dx, dy = graph.direction(e, nd)  # direction into the pipe
        best = None
        for ci in kd.query_ball_point(p, float(radii.max()) + tol.snap):
            c = centers[ci]
            r = radii[ci]
            dist = math.hypot(c[0] - p[0], c[1] - p[1])
            if abs(dist - r) > max(0.6 * tol.scale, 0.45 * r):
                continue
            # the pipe must point at the centre: centre lies opposite to the pipe direction
            if dist > 1e-6 and angle_deg((c[0] - p[0], c[1] - p[1]), (-dx, -dy)) > 25.0:
                continue
            if ci not in empty_cache:
                empty_cache[ci] = _circle_empty(circles[ci], seg_tree, seg_xy, seg_path)
            if not empty_cache[ci]:
                continue
            if best is None or abs(dist - r) < best[0]:
                best = (abs(dist - r), (float(c[0]), float(c[1])))
        if best is not None:
            out[nd] = best[1]
    return out


def _circle_empty(c: Circle, tree: Optional[shapely.STRtree], seg_xy: np.ndarray, seg_path: np.ndarray) -> bool:
    """No foreign linework lies entirely inside the circle (a floor drain grid, a cleanout
    bar, a tank's inner line). Leaders or pipes merely poking into it do not count."""
    if tree is None:
        return True
    r = 1.02 * c.r
    for h in tree.query(shapely.Point(c.cx, c.cy), predicate="dwithin", distance=0.9 * c.r):
        if int(seg_path[h]) == c.path_id:
            continue
        x1, y1, x2, y2 = seg_xy[h]
        if math.hypot(x1 - c.cx, y1 - c.cy) <= r and math.hypot(x2 - c.cx, y2 - c.cy) <= r:
            return False
    return True
