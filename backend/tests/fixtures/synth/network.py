"""Pipe networks: topology -> fittings, crossings, label layout and rendering.

A :class:`Network` holds the :class:`~.model.Run` objects of one view. The same
objects are (1) rendered and (2) turned into ground truth, so the drawing and the
truth can never disagree. Fitting rules are documented in the package docstring
(``synth/__init__.py``) and implemented in :meth:`Network.fittings`.
"""
from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

from shapely.geometry import LineString

from .canvas import Canvas, text_geometry, text_width
from .geom import (Pt, Vec, add, angle_between, bbox_of, cumulative, dist, mul, polyline_length, project_on_segment,
                   readable_angle, rotated_rect, segment_intersection, sub_polyline, text_axes)
from .layout import HARD, Obstacles, rect_polygon
from .model import DEFAULT_TOKENS, SYSTEM_RANK, Label, Run, View
from .styles import EXISTING_PENS

LABEL_SIZE = 7.0  # pt Helvetica (~5 pt cap height): the client's label height at full sheet size
GAP_PAD = 2.5  # pt of clear space between a label and the broken pipe ends
RISER_R = 3.4  # pt, radius of the riser circle
ANGLE_TOL = 12.0  # deg, tolerance for 90/45 classification
C_SYMBOL_R = 1.7  # pt, radius of an elbow-down "C" (RenderOptions.elbow_down_style="c_center")
TICK_OFFSET = 2.9  # pt from a fitting to the tick across its leg (RenderOptions.fitting_end_ticks)
TICK_HALF = 1.4  # pt, half length of that tick
#: trap-primer tubing linetype (RenderOptions.curved_tubing): dash, gap in pt (the client's
#: print: dashes about 1.05 text heights, gaps about half a text height)
TUBING_DASH = (7.0, 3.2)
_KEY_DIGITS = 6


def _key(p: Sequence[float]) -> tuple[float, ...]:
    return tuple(round(float(c), _KEY_DIGITS) for c in p)


@dataclass
class FittingRec:
    pos: Vec  # model space
    type: str
    system: str
    size_in: float
    size2_in: Optional[float]
    existing: bool
    runs: tuple[str, ...] = ()


@dataclass
class Crossing:
    pos: Pt  # sheet space
    over: int  # run index drawn on top
    under: int  # run index drawn broken (if ``broken``)
    broken: bool


@dataclass
class _Arm:
    run: int
    direction: tuple[float, ...]


class _SegGrid:
    """Uniform grid over the first two coordinates of segment bounding boxes."""

    def __init__(self, cell: float) -> None:
        self.cell = cell
        self.cells: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)

    def _range(self, lo: float, hi: float) -> range:
        return range(int(math.floor(lo / self.cell)), int(math.floor(hi / self.cell)) + 1)

    def insert(self, item: tuple[int, int], a: Sequence[float], b: Sequence[float]) -> None:
        for i in self._range(min(a[0], b[0]), max(a[0], b[0])):
            for j in self._range(min(a[1], b[1]), max(a[1], b[1])):
                self.cells[(i, j)].append(item)

    def query(self, lo: Sequence[float], hi: Sequence[float]) -> set[tuple[int, int]]:
        out: set[tuple[int, int]] = set()
        for i in self._range(lo[0], hi[0]):
            for j in self._range(lo[1], hi[1]):
                out.update(self.cells.get((i, j), ()))
        return out


class Network:
    """All pipe runs of one view."""

    def __init__(self, view: View, rng: random.Random, label_size: float = LABEL_SIZE) -> None:
        self.view = view
        self.runs: list[Run] = []
        self.rng = rng
        self.label_size = label_size
        self._crossings: Optional[list[Crossing]] = None
        self._junction_ends: dict[tuple[int, str], bool] = {}
        #: pen for this view's NEW runs instead of the system pens (a view drafted with other
        #: pens, e.g. an enlarged plan in the existing-work weight); None: the system pens
        self.new_pen = None

    # ---------------------------------------------------------------- definition
    def add(self, system: str, size_in: float, pts: Sequence[Sequence[float]], *, existing: bool = False,
            token: Optional[str] = None, labels: Optional[Iterable[Label] | Label | bool] = True,
            riser_start: bool = False, riser_end: bool = False, name: str = "", tubing: bool = False) -> Run:
        """Add a run. ``labels=True`` -> one auto-placed inline label; ``False`` -> unlabeled."""
        if len(pts) < 2:
            raise ValueError("a run needs at least two points")
        if labels is True:
            lab = [Label()]
        elif labels is False or labels is None:
            lab = []
        elif isinstance(labels, Label):
            lab = [labels]
        else:
            lab = list(labels)
        run = Run(system=system, size_in=size_in, pts=[tuple(float(c) for c in p) for p in pts], existing=existing,
                  token=token or DEFAULT_TOKENS.get(system, system), labels=lab, riser_start=riser_start,
                  riser_end=riser_end, name=name or f"{system.lower()}{len(self.runs)}",
                  rank=SYSTEM_RANK.get(system, 2), tubing=tubing)
        self.runs.append(run)
        self._crossings = None
        return run

    def sheet_pts(self, run: Run) -> list[Pt]:
        return self.view.Ppts(run.pts)

    # ---------------------------------------------------------------- topology
    def fittings(self) -> list[FittingRec]:
        """Derive fittings from the run topology (model space). Raises on ambiguous topology
        so a badly designed sheet fails loudly instead of producing a wrong oracle."""
        runs = self.runs
        if not runs:
            self._junction_ends = {}
            return []
        ends: dict[tuple[float, ...], list[tuple[int, str]]] = defaultdict(list)
        interior_vertices: dict[tuple[float, ...], tuple[int, int]] = {}
        for ri, r in enumerate(runs):
            ends[_key(r.pts[0])].append((ri, "start"))
            ends[_key(r.pts[-1])].append((ri, "end"))
            for vi in range(1, len(r.pts) - 1):
                interior_vertices[_key(r.pts[vi])] = (ri, vi)
        seglen = [dist(r.pts[i], r.pts[i + 1]) for r in runs for i in range(len(r.pts) - 1)]
        grid = _SegGrid(max(1e-3, sorted(seglen)[len(seglen) // 2]))
        for ri, r in enumerate(runs):
            for si in range(len(r.pts) - 1):
                grid.insert((ri, si), r.pts[si], r.pts[si + 1])

        out: list[FittingRec] = []
        self._junction_ends = {}
        tol = 1e-6
        for key, members in sorted(ends.items()):
            node = key
            arms: list[_Arm] = []
            for ri, which in members:
                p = runs[ri].pts
                nxt = p[1] if which == "start" else p[-2]
                arms.append(_Arm(ri, _unit_dir(node, nxt)))
            member_runs = {ri for ri, _ in members}
            for ri, si in sorted(grid.query((node[0] - tol, node[1] - tol), (node[0] + tol, node[1] + tol))):
                a, b = runs[ri].pts[si], runs[ri].pts[si + 1]
                t, d = project_on_segment(node, a, b)
                if d > 1e-5:
                    continue
                at_a, at_b = dist(node, a) < 1e-5, dist(node, b) < 1e-5
                if (at_a and si == 0) or (at_b and si == len(runs[ri].pts) - 2):
                    continue  # that is this run's own endpoint (already in ``members``)
                if at_a or at_b:
                    raise ValueError(f"run endpoint meets an elbow vertex of run {runs[ri].name} at {node}")
                if ri in member_runs:
                    raise ValueError(f"run {runs[ri].name} touches itself at {node}")
                arms.append(_Arm(ri, _unit_dir(node, b)))
                arms.append(_Arm(ri, _unit_dir(node, a)))
            if node in interior_vertices:
                ri, _ = interior_vertices[node]
                raise ValueError(f"run endpoint meets an elbow vertex of run {runs[ri].name} at {node}")
            for ri, which in members:
                self._junction_ends[(ri, which)] = len(arms) > 1
            fit = self._classify(node, arms, members)
            if fit is not None:
                out.append(fit)

        for ri, r in enumerate(runs):
            if r.tubing:
                continue  # curved tubing: its vertices sample a curve, no fittings
            for vi in range(1, len(r.pts) - 1):
                u = _unit_dir(r.pts[vi], r.pts[vi - 1])
                v = _unit_dir(r.pts[vi], r.pts[vi + 1])
                deflection = 180.0 - angle_between(u, v)
                if deflection < 2.0:
                    raise ValueError(f"run {r.name} has a collinear interior vertex at {r.pts[vi]}")
                out.append(FittingRec(r.pts[vi], _elbow_type(deflection), r.system, r.size_in, None, r.existing,
                                      (r.name,)))
        out.sort(key=lambda f: (f.pos, f.type))
        return out

    def _classify(self, node: tuple[float, ...], arms: list[_Arm],
                  members: list[tuple[int, str]]) -> Optional[FittingRec]:
        runs = self.runs
        systems = {runs[a.run].system for a in arms}
        names = tuple(sorted({runs[a.run].name for a in arms}))
        existing = all(runs[a.run].existing for a in arms)
        sizes = [runs[a.run].size_in for a in arms]
        n = len(arms)
        if len(systems) > 1 and n != 3:
            raise ValueError(f"runs of different systems {sorted(systems)} meet at {node}")
        risers = [(ri, w) for ri, w in members if (runs[ri].riser_start if w == "start" else runs[ri].riser_end)]
        if risers and n != 1:
            raise ValueError(f"riser at a junction is not supported ({node})")
        system = runs[arms[0].run].system
        if n == 1:
            if risers:
                return FittingRec(node, "elbow_90", system, sizes[0], None, existing, names)
            return None  # dead end: fixture connection, cleanout, open end -> no fitting
        if n == 2:
            ang = angle_between(arms[0].direction, arms[1].direction)
            deflection = 180.0 - ang
            if deflection < 3.0:
                if sizes[0] != sizes[1]:
                    return FittingRec(node, "reducer", system, max(sizes), min(sizes), existing, names)
                return None  # plain joint (e.g. new pipe continuing existing pipe)
            return FittingRec(node, _elbow_type(deflection), system, max(sizes),
                              min(sizes) if sizes[0] != sizes[1] else None, existing, names)
        if n == 3:
            pair = None
            for i in range(3):
                for j in range(i + 1, 3):
                    if angle_between(arms[i].direction, arms[j].direction) > 180.0 - ANGLE_TOL:
                        pair = (i, j)
            if pair is None:
                raise ValueError(f"three-way junction without a straight-through main at {node}")
            k = ({0, 1, 2} - set(pair)).pop()
            main_sys = {runs[arms[pair[0]].run].system, runs[arms[pair[1]].run].system}
            if len(main_sys) > 1:
                raise ValueError(f"straight-through main changes system at {node}")
            system = main_sys.pop()  # a branch of another system (HWR off HW) is the main's fitting
            branch = arms[k]
            b_ang = min(angle_between(branch.direction, arms[pair[0]].direction),
                        angle_between(branch.direction, arms[pair[1]].direction))
            ftype = "wye" if abs(b_ang - 45.0) <= ANGLE_TOL else "tee"
            main_size = max(sizes[pair[0]], sizes[pair[1]])
            return FittingRec(node, ftype, system, main_size, sizes[k], existing, names)
        if n == 4:
            return FittingRec(node, "cross", system, max(sizes), min(sizes), existing, names)
        raise ValueError(f"{n}-way junction at {node} is not supported")

    def is_junction_end(self, ri: int, which: str) -> bool:
        if not self._junction_ends:
            self.fittings()
        return self._junction_ends.get((ri, which), False)

    # ---------------------------------------------------------------- crossings
    def crossings(self) -> list[Crossing]:
        """Pipes that cross on the sheet without a junction (interior of both segments)."""
        if self._crossings is not None:
            return self._crossings
        sheet = [self.sheet_pts(r) for r in self.runs]
        grid = _SegGrid(60.0)
        for ri, pts in enumerate(sheet):
            for si in range(len(pts) - 1):
                grid.insert((ri, si), pts[si], pts[si + 1])
        found: dict[tuple[float, float], Crossing] = {}
        for ri, pts in enumerate(sheet):
            for si in range(len(pts) - 1):
                a, b = pts[si], pts[si + 1]
                lo = (min(a[0], b[0]), min(a[1], b[1]))
                hi = (max(a[0], b[0]), max(a[1], b[1]))
                for rj, sj in sorted(grid.query(lo, hi)):
                    if rj <= ri:
                        continue
                    c, d = sheet[rj][sj], sheet[rj][sj + 1]
                    hit = segment_intersection(a, b, c, d)
                    if hit is None:
                        continue
                    t, u = hit
                    la, lc = dist(a, b), dist(c, d)
                    # touching at an end = junction (or a design error), not a crossing
                    if min(t, 1 - t) * la < 0.5 or min(u, 1 - u) * lc < 0.5:
                        continue
                    pos = (round(a[0] + (b[0] - a[0]) * t, 4), round(a[1] + (b[1] - a[1]) * t, 4))
                    over, under = (ri, rj) if self.runs[ri].rank >= self.runs[rj].rank else (rj, ri)
                    found[pos] = Crossing(pos, over, under, broken=False)
        out = sorted(found.values(), key=lambda c: c.pos)
        for c in out:  # decided once, from the sheet-level RNG -> identical in every variant
            c.broken = self.rng.random() < 0.65
        self._crossings = out
        return out

    # ---------------------------------------------------------------- annotation
    def register_obstacles(self, obs: Obstacles) -> None:
        for r in self.runs:
            pts = self.sheet_pts(r)
            for si in range(len(pts) - 1):
                obs.add_polyline([pts[si], pts[si + 1]], HARD, owner=f"{r.name}#{si}")
            for flag, p in ((r.riser_start, pts[0]), (r.riser_end, pts[-1])):
                if flag:
                    obs.add_box((p[0] - RISER_R, p[1] - RISER_R, p[0] + RISER_R, p[1] + RISER_R), HARD,
                                owner=f"{r.name}#riser")

    def place_labels(self, obs: Obstacles) -> list[str]:
        """Choose positions for every label; returns warnings for labels that collide."""
        warnings: list[str] = []
        order = sorted(range(len(self.runs)), key=lambda i: -polyline_length(self.sheet_pts(self.runs[i])))
        for ri in order:
            run = self.runs[ri]
            for lab in run.labels:
                if not self._place(run, lab, obs):
                    warnings.append(f"label {lab.text or run.label_text()} on {run.name} overlaps something")
        return warnings

    def _place(self, run: Run, lab: Label, obs: Obstacles) -> bool:
        pts = self.sheet_pts(run)
        cum = cumulative(pts)
        total = cum[-1]
        txt = lab.text or run.label_text()
        size = self.label_size
        w = text_width(txt, size)
        h = 0.80 * size
        segs = [lab.seg] if lab.seg is not None else range(len(pts) - 1)
        best: tuple[float, dict] | None = None
        own_owner = {f"{run.name}#{k}" for k in range(len(pts) - 1)} | {f"{run.name}#riser"}
        for k in segs:
            a, b = pts[k], pts[k + 1]
            L = dist(a, b)
            if L <= 0:
                continue
            u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
            ang = readable_angle(u)
            _, tv = text_axes(ang)
            if lab.mode == "leader":
                margin = 3.0
            else:
                margin = w / 2.0 + GAP_PAD + 4.0
            if L < 2 * margin:
                continue
            n = max(1, int((L - 2 * margin) // 3.0) + 1)
            for i in range(n):
                s_loc = L / 2.0 if n == 1 else margin + i * 3.0
                p = (a[0] + u[0] * s_loc, a[1] + u[1] * s_loc)
                s_glob = cum[k] + s_loc
                pref_pen = abs(s_glob - lab.pref * total) / max(total, 1.0) * 4.0
                for cand in self._candidates(lab, p, ang, tv, w, h, size):
                    shapes = [rect_polygon(c) for c in cand["rects"]]
                    if cand.get("leader"):
                        shapes.append(LineString(cand["leader"]).buffer(0.01))
                    score = min(obs.score(sh, own_owner if lab.mode != "leader" else {f"{run.name}#{k}"})
                                for sh in shapes)
                    score -= pref_pen + cand.get("cost", 0.0)
                    if best is None or score > best[0] + 1e-9:
                        best = (score, dict(cand, s=s_glob, seg=k, p=p, ang=ang if lab.mode != "leader" else 0.0))
        if best is None:
            raise ValueError(f"no room at all for label {txt!r} on run {run.name}")
        score, c = best
        lab.text = txt
        lab.center = c["center"]
        lab.angle = c["ang"]
        _, corners, _ = text_geometry(c["center"], txt, size, angle=lab.angle, anchor="c", valign="mid")
        lab.bbox = bbox_of(corners)
        if lab.mode == "break":
            lab.gap = (c["s"] - w / 2.0 - GAP_PAD, c["s"] + w / 2.0 + GAP_PAD)
        if lab.extra:
            lab.extra_center = c["extra_center"]
            _, ecorners, _ = text_geometry(c["extra_center"], lab.extra, size, angle=lab.angle, anchor="c",
                                           valign="mid")
            lab.extra_bbox = bbox_of(ecorners)
        if c.get("leader"):
            lab.leader = c["leader"]
        for poly in c["rects"]:
            obs.add_polygon(poly, HARD, owner=None)
        if c.get("leader"):
            obs.add_polyline(c["leader"], HARD, owner=None)
        return score >= 0

    def _candidates(self, lab: Label, p: Pt, ang: float, tv: Pt, w: float, h: float, size: float) -> list[dict]:
        pen_half = 1.0
        out: list[dict] = []
        ew = text_width(lab.extra, size) if lab.extra else 0.0
        if lab.mode == "break":
            c = p
            rects = [rotated_rect(c, w + 2.0, h, ang)]
            cand = {"center": c, "rects": rects}
            if lab.extra:
                ec = add(p, mul(tv, -(h / 2 + pen_half + 1.8 + h / 2)))
                cand["extra_center"] = ec
                rects.append(rotated_rect(ec, ew + 2.0, h, ang))
            out.append(cand)
        elif lab.mode in ("above", "below"):
            sgn = 1.0 if lab.mode == "above" else -1.0
            off = h / 2 + pen_half + 1.8
            c = add(p, mul(tv, sgn * off))
            rects = [rotated_rect(c, w + 2.0, h, ang)]
            cand = {"center": c, "rects": rects}
            if lab.extra:
                ec = add(p, mul(tv, -sgn * off))
                cand["extra_center"] = ec
                rects.append(rotated_rect(ec, ew + 2.0, h, ang))
            out.append(cand)
        else:  # leader: horizontal text placed diagonally off the pipe, short leader line
            for dx, dy in ((1, -1), (-1, -1), (1, 1), (-1, 1), (0, -1), (0, 1), (1, 0), (-1, 0)):
                for d in (14.0, 20.0, 28.0):
                    nrm = math.hypot(dx, dy)
                    q = (p[0] + dx / nrm * d, p[1] + dy / nrm * d)
                    # text anchored so that the leader meets its near end / middle
                    cx = q[0] + (w / 2 + 2.0) * dx if dx else q[0]
                    cy = q[1] + (h / 2 + 1.5) * dy if dy and not dx else q[1]
                    c = (cx, cy)
                    rects = [rotated_rect(c, w + 2.0, h, 0.0)]
                    cand = {"center": c, "rects": rects, "leader": [p, q], "cost": d * 0.02}
                    if lab.extra:
                        ec = (c[0], c[1] + h + 1.5)
                        cand["extra_center"] = ec
                        rects.append(rotated_rect(ec, ew + 2.0, h, 0.0))
                    out.append(cand)
        return out

    # ---------------------------------------------------------------- rendering
    def draw(self, cv: Canvas) -> None:
        crossings = self.crossings()
        breaks: dict[int, list[Pt]] = defaultdict(list)
        for c in crossings:
            if c.broken:
                breaks[c.under].append(c.pos)
        drawn: dict[str, tuple] = {}
        for ri, run in enumerate(self.runs):
            pen = cv.opts.pen(f"pipe:{run.system}")
            if run.existing and cv.opts.existing_pen in EXISTING_PENS:
                ex = EXISTING_PENS[cv.opts.existing_pen]
                pen = type(pen)(ex.width, ex.color, pen.dashes, pen.layer)
            elif not run.existing and self.new_pen is not None:
                pen = type(pen)(self.new_pen.width, self.new_pen.color, pen.dashes, pen.layer)
            pts = self.sheet_pts(run)
            cum = cumulative(pts)
            total = cum[-1]
            gaps: list[tuple[float, float]] = []
            for lab in run.labels:
                if lab.gap:
                    gap = lab.gap
                    if cv.opts.label_gap_pt is not None:  # tighter / looser clear space at the label
                        d = GAP_PAD - float(cv.opts.label_gap_pt)
                        gap = (gap[0] + d, gap[1] - d)
                    gaps.append(gap)
            for pos in breaks.get(ri, ()):
                s = _arc_param(pts, cum, pos)
                over_w = cv.opts.pen(f"pipe:{self.runs[_over_of(crossings, ri, pos)].system}").width
                half = over_w / 2.0 + (3.2 if cv.opts.crossing_gap_pt is None else cv.opts.crossing_gap_pt)
                gaps.append((s - half, s + half))
            c_style = cv.opts.elbow_down_style == "c_center" and self.view.kind == "plan"
            start = RISER_R if run.riser_start and not c_style else 0.0
            end = total - (RISER_R if run.riser_end and not c_style else 0.0)
            pieces = _subtract(start, end, gaps)
            # slivers left between a label gap and a crossing break are not drawn
            pieces = [(a, b) for a, b in pieces if b - a >= 4.0 or a == start or b == end]
            drawn[run.name] = (pts, cum, pieces)
            if run.tubing:
                self._draw_tubing(cv, pts, pieces, pen)
                continue
            for i, (s0, s1) in enumerate(pieces):
                js = i == 0 and s0 == start and not run.riser_start and self.is_junction_end(ri, "start")
                je = i == len(pieces) - 1 and s1 == end and not run.riser_end and self.is_junction_end(ri, "end")
                cv.pipe(sub_polyline(pts, s0, s1), pen, jitter_start=js, jitter_end=je)
            riser_pen = cv.opts.pen(f"pipe:{run.system}")
            riser_pen = type(riser_pen)(riser_pen.width * 0.7 if riser_pen.width > 1 else riser_pen.width,
                                        riser_pen.color, (), riser_pen.layer)
            if c_style:
                for flag, p, q in ((run.riser_start, pts[0], pts[1]), (run.riser_end, pts[-1], pts[-2])):
                    if flag:
                        self._c_symbol(cv, p, q, pen, stub=(ri % 2 == 0))
            else:
                if run.riser_start:
                    cv.circle(pts[0], RISER_R, riser_pen)
                if run.riser_end:
                    cv.circle(pts[-1], RISER_R, riser_pen)
        if cv.opts.fitting_end_ticks and self.view.kind == "plan":
            self._draw_end_ticks(cv, drawn)
        leader_pen = cv.opts.pen("leader")
        for run in self.runs:
            for lab in run.labels:
                assert lab.center is not None and lab.text is not None, "place_labels() must run before draw()"
                cv.text(lab.center, lab.text, self.label_size, angle=lab.angle, anchor="c", valign="mid",
                        role="label", real=True)
                if lab.extra and lab.extra_center:
                    cv.text(lab.extra_center, lab.extra, self.label_size, angle=lab.angle, anchor="c", valign="mid",
                            role="label", real=True)
                if lab.leader:
                    p, q = lab.leader[0], lab.leader[-1]
                    cv.line(q, p, leader_pen)
                    _arrowhead(cv, q, p, leader_pen)


    # ---------------------------------------------------------------- Track D conventions
    def _draw_tubing(self, cv: Canvas, pts: list[Pt], pieces: list[tuple[float, float]], pen) -> None:
        """Curved tubing in the trap-primer linetype (``TUBING_DASH``). ``curved_tubing``
        'dashes': every dash its own little polyline following the curve (the client's
        print); 'path': one polyline stroked with the dash pattern (or, exploded, loose
        straight dash pieces)."""
        dashed = type(pen)(pen.width, pen.color, TUBING_DASH, pen.layer)
        solid = type(pen)(pen.width, pen.color, (), pen.layer)
        for s0, s1 in pieces:
            sub = sub_polyline(pts, s0, s1)
            if cv.opts.curved_tubing == "dashes":
                for dash in _dash_polylines(sub, TUBING_DASH):
                    cv.polyline(dash, solid)
            else:
                cv.pipe(sub, dashed)

    def _c_symbol(self, cv: Canvas, p: Pt, toward: Pt, pen, stub: bool) -> None:
        """Elbow down drawn as an open C round the pipe's end, the pipe running into its
        centre through the opening; with ``stub`` a water hammer arrester's short stub and
        box beyond it (fixture trim: neither pipe nor a fitting in the truth)."""
        r = C_SYMBOL_R
        ux, uy = toward[0] - p[0], toward[1] - p[1]
        L = math.hypot(ux, uy)
        ux, uy = ux / L, uy / L
        ang = math.degrees(math.atan2(-uy, ux))  # screen angle of the opening (toward the pipe)
        solid = type(pen)(pen.width, pen.color, (), pen.layer)
        cv.arc(p, r, ang + 45.0, ang + 315.0, pen)  # in the pipe's own pen
        if stub:
            a = (p[0] - ux * (r + 0.3), p[1] - uy * (r + 0.3))
            b = (p[0] - ux * (r + 2.6), p[1] - uy * (r + 2.6))
            cv.line(a, b, solid)
            nx, ny = -uy, ux
            box = [(b[0] + nx * 1.6, b[1] + ny * 1.6), (b[0] - nx * 1.6, b[1] - ny * 1.6),
                   (b[0] - nx * 1.6 - ux * 3.0, b[1] - ny * 1.6 - uy * 3.0),
                   (b[0] + nx * 1.6 - ux * 3.0, b[1] + ny * 1.6 - uy * 3.0)]
            cv.polyline(box, solid, closed=True, fill=solid.color)

    def _draw_end_ticks(self, cv: Canvas, drawn: dict[str, tuple]) -> None:
        """A short tick across each leg of every fitting, ``TICK_OFFSET`` from it (the
        fitting's joints; not pipe, not fittings)."""
        by_name = {r.name: r for r in self.runs}
        for f in self.fittings():
            c = self.view.P(f.pos)
            seen: set[tuple[float, float]] = set()
            for name in f.runs:
                run = by_name[name]
                pts = self.sheet_pts(run)
                for i in range(len(pts) - 1):
                    a, b = pts[i], pts[i + 1]
                    t, d = project_on_segment(c, a, b)
                    if d > 1e-3:
                        continue
                    for q in (a, b):
                        L = dist(c, q)
                        if L < TICK_OFFSET + RISER_R + 1.0:
                            continue
                        u = ((q[0] - c[0]) / L, (q[1] - c[1]) / L)
                        key = (round(u[0], 3), round(u[1], 3))
                        if key in seen:
                            continue
                        seen.add(key)
                        off = TICK_OFFSET + (RISER_R if f.type == "elbow_90" and len(f.runs) == 1 and (
                            run.riser_start or run.riser_end) and dist(c, pts[0]) * dist(c, pts[-1]) < 1e-6 else 0.0)
                        m = (c[0] + u[0] * off, c[1] + u[1] * off)
                        rp, rc, rpieces = drawn[name]
                        sm = _arc_param(rp, rc, m)
                        if not any(a0 + 1.0 <= sm <= b0 - 1.0 for a0, b0 in rpieces):
                            continue  # never in a label gap or a crossing break
                        pen = cv.opts.pen(f"pipe:{run.system}")
                        pen = type(pen)(pen.width, pen.color, (), pen.layer)
                        cv.line((m[0] - u[1] * TICK_HALF, m[1] + u[0] * TICK_HALF),
                                (m[0] + u[1] * TICK_HALF, m[1] - u[0] * TICK_HALF), pen)


def _dash_polylines(pts: Sequence[Pt], pattern: Sequence[float]) -> list[list[Pt]]:
    """The visible dashes of a dashed polyline, each as one polyline (a dash that runs
    past a vertex keeps it)."""
    out: list[list[Pt]] = []
    pat = list(pattern)
    idx, remaining, on = 0, pat[0], True
    cur: list[Pt] = []
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        L = dist(a, b)
        if L == 0:
            continue
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        pos = 0.0
        while pos < L - 1e-9:
            step = min(remaining, L - pos)
            p0 = (a[0] + ux * pos, a[1] + uy * pos)
            p1 = (a[0] + ux * (pos + step), a[1] + uy * (pos + step))
            if on:
                if not cur:
                    cur = [p0]
                cur.append(p1)
            pos += step
            remaining -= step
            if remaining <= 1e-9:
                if on and cur:
                    out.append(cur)
                    cur = []
                idx = (idx + 1) % len(pat)
                remaining = pat[idx]
                on = not on
    if cur and polyline_length(cur) > 0.05:
        out.append(cur)
    return [d for d in out if polyline_length(d) > 0.05]


def _arrowhead(cv: Canvas, tail: Pt, tip: Pt, pen) -> None:
    L = dist(tail, tip)
    if L < 1e-6:
        return
    ux, uy = (tip[0] - tail[0]) / L, (tip[1] - tail[1]) / L
    size, half = 4.0, 1.4
    base = (tip[0] - ux * size, tip[1] - uy * size)
    pts = [tip, (base[0] - uy * half, base[1] + ux * half), (base[0] + uy * half, base[1] - ux * half)]
    cv.polyline(pts, pen, closed=True, fill=pen.color)


def _unit_dir(a: Sequence[float], b: Sequence[float]) -> tuple[float, ...]:
    d = [y - x for x, y in zip(a, b)]
    n = math.sqrt(sum(x * x for x in d))
    if n == 0:
        raise ValueError(f"degenerate segment at {a}")
    return tuple(x / n for x in d)


def _elbow_type(deflection: float) -> str:
    if abs(deflection - 90.0) <= ANGLE_TOL:
        return "elbow_90"
    if abs(deflection - 45.0) <= ANGLE_TOL:
        return "elbow_45"
    return "elbow_other"


def _arc_param(pts: Sequence[Pt], cum: Sequence[float], p: Pt) -> float:
    best = (float("inf"), 0.0)
    for i in range(len(pts) - 1):
        t, d = project_on_segment(p, pts[i], pts[i + 1])
        if d < best[0]:
            best = (d, cum[i] + t * (cum[i + 1] - cum[i]))
    return best[1]


def _over_of(crossings: Sequence[Crossing], under: int, pos: Pt) -> int:
    for c in crossings:
        if c.under == under and c.pos == pos:
            return c.over
    raise KeyError(pos)


def _subtract(s0: float, s1: float, gaps: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    """[s0, s1] minus the union of gap intervals."""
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
    return pieces
