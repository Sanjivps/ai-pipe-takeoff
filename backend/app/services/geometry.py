"""Small geometry helpers over display-space points (see app/pipeline/types.py)."""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any, Optional

Point = tuple[float, float]
BBox = tuple[float, float, float, float]


def polyline_length(points: Sequence[Sequence[float]]) -> float:
    """Length of a polyline in points."""
    total = 0.0
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        total += math.hypot(x2 - x1, y2 - y1)
    return total


def normalize_bbox(b: Sequence[float]) -> BBox:
    x0, y0, x1, y1 = (float(v) for v in b)
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def bbox_area(b: Sequence[float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def bbox_iou(a: Sequence[float], b: Sequence[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    if inter <= 0:
        return 0.0
    union = bbox_area(a) + bbox_area(b) - inter
    return inter / union if union > 0 else 0.0


def bbox_center(b: Sequence[float]) -> Point:
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def bbox_contains(b: Sequence[float], p: Sequence[float]) -> bool:
    return b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3]


def all_finite(values: Iterable[float]) -> bool:
    return all(isinstance(v, (int, float)) and math.isfinite(v) for v in values)


def view_for_points(points: Sequence[Sequence[float]], views: Sequence[dict[str, Any]]) -> Optional[int]:
    """Id of the view that best contains the given points (most points inside; smallest view
    wins ties so an enlarged plan nested in a plan region is preferred). None if none."""
    if not points or not views:
        return None
    best: tuple[int, float] | None = None
    best_id: Optional[int] = None
    for v in views:
        bb = v.get("bbox")
        if not bb or len(bb) != 4:
            continue
        inside = sum(1 for p in points if bbox_contains(bb, p))
        if inside == 0:
            continue
        key = (inside, -bbox_area(bb))
        if best is None or key > best:
            best, best_id = key, v.get("id")
    return best_id


def view_for_bbox(bbox: Sequence[float], views: Sequence[dict[str, Any]]) -> Optional[int]:
    return view_for_points([bbox_center(bbox)], views)
