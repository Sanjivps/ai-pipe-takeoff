"""Collision-aware placement of annotation (pipe labels, fixture tags).

Everything already on a view (walls, fixtures, pipes, text) is registered as an
*obstacle*; candidate positions for a new annotation are scored by their clearance
and the best one wins. Uses a shapely STRtree, so placement stays fast on busy views.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

from shapely import STRtree
from shapely.geometry import LineString, Polygon, box
from shapely.geometry.base import BaseGeometry

from .geom import BBox, Pt

HARD = 1.0
SOFT = 0.25
CLEAR_CAP = 8.0  # clearance (pt) beyond which a candidate is considered perfect


@dataclass
class _Obs:
    geom: BaseGeometry
    weight: float
    owner: Optional[str]


class Obstacles:
    """Static obstacles (indexed) plus dynamically added ones (placed annotation)."""

    def __init__(self) -> None:
        self._static: list[_Obs] = []
        self._dynamic: list[_Obs] = []
        self._tree: Optional[STRtree] = None

    # ---------------------------------------------------------------- registration
    def add_polyline(self, pts: Sequence[Pt], weight: float = HARD, owner: Optional[str] = None) -> None:
        if len(pts) >= 2:
            self._add(LineString(pts), weight, owner)

    def add_box(self, b: BBox, weight: float = HARD, owner: Optional[str] = None) -> None:
        self._add(box(*b), weight, owner)

    def add_polygon(self, pts: Sequence[Pt], weight: float = HARD, owner: Optional[str] = None) -> None:
        self._add(Polygon(pts), weight, owner)

    def _add(self, g: BaseGeometry, weight: float, owner: Optional[str]) -> None:
        if self._tree is None:
            self._static.append(_Obs(g, weight, owner))
        else:
            self._dynamic.append(_Obs(g, weight, owner))

    def freeze(self) -> None:
        """Index the static obstacles; later additions are kept in a small dynamic list."""
        if self._tree is None:
            self._tree = STRtree([o.geom for o in self._static])

    # ---------------------------------------------------------------- scoring
    def score(self, shape: BaseGeometry, ignore: Iterable[str] = ()) -> float:
        """Clearance score of a candidate: < 0 means it collides with a hard obstacle.

        Positive values grow with the distance to the nearest obstacle (capped)."""
        self.freeze()
        ign = set(ignore)
        assert self._tree is not None
        probe = shape.buffer(CLEAR_CAP)
        cands = [self._static[i] for i in self._tree.query(probe)] + [
            o for o in self._dynamic if o.geom.intersects(probe)]
        best = CLEAR_CAP
        penalty = 0.0
        overlap = 0.0
        for o in cands:
            if o.owner is not None and o.owner in ign:
                continue
            if o.weight >= HARD and o.geom.intersects(shape):
                inter = shape.intersection(o.geom)
                overlap += 1.0 + inter.length + inter.area
                continue
            d = o.geom.distance(shape)
            if o.weight >= HARD:
                best = min(best, d)
            else:
                penalty += o.weight * (max(0.0, CLEAR_CAP - d) / CLEAR_CAP + (1.0 if d == 0 else 0.0))
        if overlap:
            return -overlap  # collides: the least total overlap is the least bad
        return best - penalty * 3.0

    def hits(self, shape: BaseGeometry) -> tuple[int, int]:
        """Number of (hard, soft) obstacles a shape (e.g. a leader line) crosses."""
        self.freeze()
        assert self._tree is not None
        cands = [self._static[i] for i in self._tree.query(shape)] + [
            o for o in self._dynamic if o.geom.intersects(shape)]
        hard = soft = 0
        for o in cands:
            if o.geom.intersects(shape):
                if o.weight >= HARD:
                    hard += 1
                else:
                    soft += 1
        return hard, soft


def rect_polygon(corners: Sequence[Pt]) -> Polygon:
    return Polygon(corners)
