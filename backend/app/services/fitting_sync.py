"""Keep auto-detected fittings consistent with the pipes they sit on.

A detected fitting carries its own copy of the system, sizes and existing flag of the
pipes it joins (see ``app.pipeline.pipe_network``). When the estimator corrects a pipe
(size, system, existing, geometry), creates or deletes one, the untouched auto fittings
on it are re-derived from the pipes that now meet there, with the detector's rules:

* elbows / reducers / couplings: ``size_in`` = the largest size, ``size2_in`` = the
  smallest when the sizes differ;
* tees / wyes: the two most opposite arms are the run (``size_in`` = its size), the third
  is the branch (``size2_in``);
* crosses: largest and smallest size;
* ``system``: the largest arm with a known system; ``existing``: every arm is existing.

The type and review status are never changed, and fittings the estimator placed, edited
or verified are left alone. Riser marks (type ``riser``) keep the size and system read from
their note (``2"V UP TO ROOF``): they set the vertical pipe line, so edit them in the
inspector rather than through the pipe that turns there. Re-derivation is a pure function of the current pipes, so an
undo (the inverse pipe PATCH) restores the fittings as well.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Optional

import numpy as np
from shapely import STRtree, points as shapely_points
from shapely.geometry import LineString
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Fitting, Pipe, Sheet
from app.systems import RISER_TYPE

#: A pipe passing this close to a fitting joins it (points; nodes are shared exactly).
JOIN_TOL_PT = 1.5
_TEE_TYPES = frozenset({"tee", "wye", "cross"})


@dataclass(frozen=True)
class _Arm:
    size: Optional[float]
    system: str
    existing: bool
    direction: tuple[float, float]


def _unit(dx: float, dy: float) -> Optional[tuple[float, float]]:
    n = math.hypot(dx, dy)
    return None if n < 1e-9 else (dx / n, dy / n)


def _arms_of(pipe: Pipe, x: float, y: float, tol: float = JOIN_TOL_PT) -> list[_Arm]:
    """The arms ``pipe`` contributes to a joint at (x, y): one at an end, two passing through."""
    pts = [(float(p[0]), float(p[1])) for p in (pipe.points or []) if len(p) == 2]
    if len(pts) < 2:
        return []
    dirs: list[tuple[float, float]] = []
    near_vertex = min(range(len(pts)), key=lambda k: math.dist(pts[k], (x, y)))
    if math.dist(pts[near_vertex], (x, y)) <= tol:
        k = near_vertex
        for j in (k - 1, k + 1):
            if 0 <= j < len(pts):
                u = _unit(pts[j][0] - x, pts[j][1] - y)
                if u is not None:
                    dirs.append(u)
    else:
        for a, b in zip(pts[:-1], pts[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            L2 = dx * dx + dy * dy
            if L2 <= 0:
                continue
            t = ((x - a[0]) * dx + (y - a[1]) * dy) / L2
            if 0.0 < t < 1.0 and math.dist((a[0] + t * dx, a[1] + t * dy), (x, y)) <= tol:
                for q in (a, b):
                    u = _unit(q[0] - x, q[1] - y)
                    if u is not None:
                        dirs.append(u)
                break
    system = (pipe.system or "UNKNOWN").upper()
    return [_Arm(pipe.size_in, system, bool(pipe.existing), d) for d in dirs]


def _best_system(arms: Sequence[_Arm], current: str) -> str:
    known = [a for a in arms if a.system and a.system != "UNKNOWN"]
    if not known:
        return arms[0].system if arms else current
    return max(known, key=lambda a: a.size or 0.0).system


def _angle(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1]))))


def derive(fitting_type: str, arms: Sequence[_Arm], current: dict[str, Any]) -> dict[str, Any]:
    """New ``system`` / ``size_in`` / ``size2_in`` / ``existing`` for a fitting with ``arms``."""
    known = [a.size for a in arms if a.size is not None]
    out: dict[str, Any] = {"existing": all(a.existing for a in arms)}
    if fitting_type in ("tee", "wye") and len(arms) == 3:
        pairs = [(i, j) for i in range(3) for j in range(i + 1, 3)]
        i, j = max(pairs, key=lambda p: _angle(arms[p[0]].direction, arms[p[1]].direction))
        k = ({0, 1, 2} - {i, j}).pop()
        main = [arms[i], arms[j]]
        msizes = [a.size for a in main if a.size is not None]
        out.update(system=_best_system(main, current["system"]), size_in=max(msizes) if msizes else None,
                   size2_in=arms[k].size)
    elif fitting_type in _TEE_TYPES:
        # A cross, or a tee whose arms no longer add up (e.g. the branch was deleted).
        out.update(system=_best_system(arms, current["system"]), size_in=max(known) if known else None)
        if fitting_type == "cross" or len(arms) > 3:
            out["size2_in"] = min(known) if known else None
    else:
        distinct = len(set(known)) > 1
        out.update(system=_best_system(arms, current["system"]), size_in=max(known) if known else None,
                   size2_in=min(known) if distinct else None)
    return out


def resync_fittings(
    session: Session,
    sheet: Sheet,
    geoms: Iterable[Sequence[Sequence[float]]],
    *,
    skip_ids: Iterable[str] = (),
) -> int:
    """Re-derive the untouched auto fittings lying on any polyline in ``geoms``.

    ``geoms`` are the old and new polylines of the pipes that changed (a deleted pipe's
    old polyline finds the fittings it used to join). Returns the number of fittings changed.
    """
    lines = [LineString(g) for g in geoms if g is not None and len(g) >= 2]
    if not lines:
        return 0
    session.flush()  # sessions run with autoflush=False: the queries below must see the edit
    skip = set(skip_ids)
    fittings = [
        f for f in session.scalars(
            select(Fitting).where(Fitting.sheet_id == sheet.id, Fitting.source == "auto", Fitting.status == "auto",
                                  Fitting.type != RISER_TYPE)
        )
        if f.id not in skip
    ]
    if not fittings:
        return 0
    where = shapely_points(np.array([(f.x, f.y) for f in fittings], dtype=float))
    hit = STRtree(lines).query(where, predicate="dwithin", distance=JOIN_TOL_PT)
    candidates = [fittings[int(i)] for i in sorted(set(hit[0].tolist()))]
    if not candidates:
        return 0

    pipes = [p for p in session.scalars(select(Pipe).where(Pipe.sheet_id == sheet.id)) if p.points and len(p.points) >= 2]
    if not pipes:
        return 0
    tree = STRtree([LineString(p.points) for p in pipes])
    pairs = tree.query(shapely_points(np.array([(f.x, f.y) for f in candidates], dtype=float)),
                       predicate="dwithin", distance=JOIN_TOL_PT)
    near: dict[int, list[int]] = {}
    for fi, pi in zip(pairs[0].tolist(), pairs[1].tolist()):
        near.setdefault(fi, []).append(pi)

    changed = 0
    for fi, f in enumerate(candidates):
        arms = [arm for pi in sorted(near.get(fi, [])) for arm in _arms_of(pipes[pi], f.x, f.y)]
        if not arms:
            continue  # nothing joins it any more: left as is (flagged by the takeoff check)
        current = {"system": f.system, "size_in": f.size_in, "size2_in": f.size2_in, "existing": bool(f.existing)}
        new = derive(f.type, arms, current)
        if any(current[k] != v for k, v in new.items()):
            for k, v in new.items():
                setattr(f, k, v)
            changed += 1
    return changed
