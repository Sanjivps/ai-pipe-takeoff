"""Fixture schedule cross-check: scheduled connection sizes vs the branches drawn.

For every tagged fixture whose tag is in the fixture connection schedule (legend
``fixture_tags[tag].connections``: system -> branch size), the branch of each scheduled
system that dead-ends at the fixture (a free pipe end within ~3.5 ft of the tag, nearest
fixture wins) is compared with the schedule. Only sizes written on the drawing count as
"drawn" (the pipe carries a label); sizes the detector itself took from the schedule or
from a look-alike branch are not compared.

A mismatch is a **review flag, never a change**: the pipe keeps its drawn size and length;
its confidence drops below the review bar (so it shows in the needs-review queue) and its
notes say why, e.g. ``Schedule P2.0: WC CW 1"; drawn 3/4". Check the branch size.`` The
sheet gets one warning with the count. When the schedule says its sizes are minimums
(``FixtureTagInfo.sizes_minimum``: 'PIPE SIZES SHOWN ARE MINIMUM'), only a branch drawn
smaller than scheduled is a mismatch.

Fixtures and pipes in riser / detail views and in reference-only views (an area drawn
enlarged elsewhere) are not checked here - they are checked where they are counted. A pipe
end at a riser mark (the pipe turns up / down to another floor there, e.g. ``VS-1`` /
``3"V UP`` beside a lavatory) is a stack, not a fixture branch, and is not compared.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Optional

from app.pipeline.types import DetectedFitting, DetectedFixture, DetectedPipe, Legend, View
from app.systems import SYSTEMS, size_label

__all__ = ["Check", "check_connections", "flag_pipes", "FLAG_CONFIDENCE", "warning_for"]

#: Confidence a flagged pipe is capped at (the review bar is 0.6).
FLAG_CONFIDENCE = 0.55
#: Reach from the fixture tag to the branch's free end.
REACH_FT = 3.5
REACH_PT_NO_SCALE = 63.0  # 3.5 ft at 1/4" = 1'-0"
_SNAP_PT = 2.5
#: A pipe end this close to a riser mark's centre turns vertical there: the riser circle's
#: largest radius plus half a letter (as :func:`app.pipeline.risers.find_riser_marks` reads a turn).
_RISER_END_EM = 1.3 + 0.5


@dataclass
class Check:
    fixture_tag: str
    fixture_type: str
    fixture_bbox: tuple[float, float, float, float]
    view_id: Optional[int]
    system: str
    schedule_size_in: float
    drawn_size_in: Optional[float]
    pipe_index: int
    mismatch: bool
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "fixture_tag": self.fixture_tag, "fixture_type": self.fixture_type,
            "fixture_bbox": [round(v, 2) for v in self.fixture_bbox], "view_id": self.view_id,
            "system": self.system, "schedule_size_in": self.schedule_size_in, "drawn_size_in": self.drawn_size_in,
            "pipe_index": self.pipe_index, "mismatch": self.mismatch, "reason": self.reason,
        }


def _counted_view_ids(views: Sequence[View]) -> tuple[set[int], dict[int, float]]:
    ok: set[int] = set()
    scale: dict[int, float] = {}
    for v in views:
        if v.kind in ("riser", "detail") or getattr(v, "reference", None):
            continue
        ok.add(v.id)
        if v.scale and v.scale.pts_per_ft:
            scale[v.id] = float(v.scale.pts_per_ft)
    return ok, scale


def _dist_to_polyline(p: tuple[float, float], pts: Sequence[tuple[float, float]]) -> float:
    best = math.inf
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 <= 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
        best = min(best, math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy)))
    return best


def _free_ends(pipes: Sequence[DetectedPipe]) -> list[tuple[int, tuple[float, float]]]:
    """(pipe index, end point) for pipe ends that touch no other pipe."""
    out = []
    for i, p in enumerate(pipes):
        pts = [tuple(map(float, q)) for q in p.points or []]
        if len(pts) < 2:
            continue
        for end in (pts[0], pts[-1]):
            touching = any(j != i and len(o.points or []) >= 2 and _dist_to_polyline(end, o.points) <= _SNAP_PT
                           for j, o in enumerate(pipes))
            if not touching:
                out.append((i, end))
    return out


def _drawn_size(p: DetectedPipe, end: tuple[float, float], texts: Optional[dict[int, Any]]) -> Optional[float]:
    """The size written on the branch: the pipe's label must sit on the segment that ends at
    the fixture (a size carried along a main from a label far away is not 'drawn' here)."""
    if not p.label_ids or p.size_in is None:
        return None
    if texts is None:
        return float(p.size_in)
    pts = [tuple(map(float, q)) for q in p.points]
    seg = pts[:2] if math.hypot(pts[0][0] - end[0], pts[0][1] - end[1]) < 1e-6 else pts[-2:]
    for i in p.label_ids:
        t = texts.get(i)
        if t is None:
            continue
        c = ((t.bbox[0] + t.bbox[2]) / 2, (t.bbox[1] + t.bbox[3]) / 2)
        h = max(2.0, min(t.bbox[2] - t.bbox[0], t.bbox[3] - t.bbox[1]))
        if _dist_to_polyline(c, seg) <= 2.5 * h:
            return float(p.size_in)
    return None


def _text_height(page: Any) -> float:
    sizes = sorted(float(t.size) for t in (getattr(page, "texts", None) or []) if t.size and 0.5 <= t.size <= 72.0)
    return sizes[len(sizes) // 2] if sizes else 6.0


def check_connections(pipes: Sequence[DetectedPipe], fixtures: Sequence[DetectedFixture], legend: Optional[Legend],
                      views: Sequence[View], sheet: Optional[str] = None, page: Any = None,
                      risers: Sequence[DetectedFitting] = ()) -> list[Check]:
    """Every scheduled connection with a labelled branch drawn to it (matches and mismatches).
    ``page`` (optional) gives the label positions (see :func:`_drawn_size`); ``risers`` the
    riser marks of the page (pipe ends there are stacks, not fixture branches)."""
    texts = {t.id: t for t in page.texts} if page is not None and getattr(page, "texts", None) else None
    if legend is None or not legend.fixture_tags:
        return []
    sched = {k.upper(): v for k, v in legend.fixture_tags.items() if v.connections}
    if not sched:
        return []
    ok_views, scales = _counted_view_ids(views)
    tags = []
    for f in fixtures:
        info = sched.get((f.tag or "").upper())
        if info is None or (views and f.view_id not in ok_views):
            continue
        cx, cy = (f.bbox[0] + f.bbox[2]) / 2, (f.bbox[1] + f.bbox[3]) / 2
        tags.append((f, info, (cx, cy)))
    if not tags:
        return []
    ends = _free_ends(pipes)
    marks = [(float(r.x), float(r.y)) for r in risers if (r.type or "") == "riser"]
    if marks:
        near = _RISER_END_EM * _text_height(page)
        ends = [(pi, end) for pi, end in ends
                if not any(math.hypot(end[0] - mx, end[1] - my) <= near for mx, my in marks)]
    # each free end goes to its nearest scheduled fixture serving that system
    best: dict[tuple[int, str], tuple[float, int, tuple[float, float]]] = {}  # (fixture, system) -> (d, pipe, end)
    for pi, end in ends:
        p = pipes[pi]
        if views and p.view_id not in ok_views:
            continue
        sys_code = (p.system or "").upper()
        reach = REACH_FT * scales[p.view_id] if p.view_id in scales else REACH_PT_NO_SCALE
        cands = [(math.hypot(end[0] - c[0], end[1] - c[1]), k) for k, (f, info, c) in enumerate(tags)
                 if sys_code in {s.upper() for s in info.connections} and (not views or f.view_id == p.view_id)]
        cands = [c for c in cands if c[0] <= reach]
        if not cands:
            continue
        d, k = min(cands)
        key = (k, sys_code)
        if key not in best or d < best[key][0]:
            best[key] = (d, pi, end)
    out: list[Check] = []
    for (k, sys_code), (_d, pi, end) in sorted(best.items()):
        f, info, _c = tags[k]
        sched_size = {s.upper(): v for s, v in info.connections.items()}.get(sys_code)
        drawn = _drawn_size(pipes[pi], end, texts)
        if sched_size is None or drawn is None:
            continue
        minimum = bool(getattr(info, "sizes_minimum", False))
        # a schedule of minimum sizes is only contradicted by a smaller branch
        mismatch = (float(sched_size) - drawn > 1e-6) if minimum else abs(float(sched_size) - drawn) > 1e-6
        reason = ""
        if mismatch:
            where = f"Fixture schedule ({sheet})" if sheet else "Fixture schedule"
            system = SYSTEMS[sys_code].name if sys_code in SYSTEMS else sys_code
            least = " minimum" if minimum else ""
            reason = (f"{where}: {f.tag} {system} {size_label(float(sched_size))}{least}; drawn {size_label(drawn)}. "
                      "Check the branch size.")
        out.append(Check(str(f.tag), f.type, tuple(f.bbox), f.view_id, sys_code, float(sched_size), drawn, pi,
                         mismatch, reason))
    return out


def flag_pipes(pipes: Sequence[DetectedPipe], checks: Sequence[Check]) -> int:
    """Mark the pipes of mismatched connections for review (confidence, notes, meta).
    Size, system and geometry are left as drawn. Returns the number of flags."""
    n = 0
    for c in checks:
        if not c.mismatch:
            continue
        p = pipes[c.pipe_index]
        p.confidence = min(float(p.confidence or 0.0), FLAG_CONFIDENCE)
        p.notes = f"{p.notes}; {c.reason}".strip("; ") if p.notes else c.reason
        extra = getattr(p, "meta", None)
        if isinstance(extra, dict):
            extra.setdefault("schedule_checks", []).append({k: v for k, v in c.as_dict().items() if k != "pipe_index"})
        n += 1
    return n


def warning_for(n: int) -> Optional[str]:
    if n <= 0:
        return None
    what = "branch size differs" if n == 1 else "branch sizes differ"
    each = "the pipe is" if n == 1 else "each pipe is"
    return f"{n} {what} from the fixture connection schedule. The drawn size is kept and {each} marked Needs review."
