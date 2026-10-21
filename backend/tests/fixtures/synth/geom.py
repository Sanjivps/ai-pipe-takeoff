"""Small, dependency-free 2-D/3-D vector helpers used by the generator.

Sheet coordinates are PDF points with y pointing DOWN (display convention).
Angles handed to text rendering are degrees counter-clockwise *as seen on screen*,
so a direction vector ``(dx, dy)`` has screen angle ``atan2(-dy, dx)``.
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

Pt = tuple[float, float]
Vec = tuple[float, ...]
BBox = tuple[float, float, float, float]


def add(a: Pt, b: Pt) -> Pt:
    return (a[0] + b[0], a[1] + b[1])


def sub(a: Pt, b: Pt) -> Pt:
    return (a[0] - b[0], a[1] - b[1])


def mul(a: Pt, k: float) -> Pt:
    return (a[0] * k, a[1] * k)


def dist(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def norm(v: Sequence[float]) -> float:
    return math.sqrt(sum(x * x for x in v))


def unit(v: Sequence[float]) -> tuple[float, ...]:
    n = norm(v)
    if n == 0:
        raise ValueError("zero-length direction")
    return tuple(x / n for x in v)


def direction(a: Sequence[float], b: Sequence[float]) -> tuple[float, ...]:
    return unit([y - x for x, y in zip(a, b)])


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def angle_between(u: Sequence[float], v: Sequence[float]) -> float:
    """Unsigned angle between two direction vectors, degrees in [0, 180]."""
    c = max(-1.0, min(1.0, dot(u, v) / (norm(u) * norm(v))))
    return math.degrees(math.acos(c))


def perp(u: Pt) -> Pt:
    """Left-hand normal *on screen* (rotate +90 deg counter-clockwise visually)."""
    return (u[1], -u[0])


def screen_angle(u: Pt) -> float:
    """Screen angle (deg, ccw) of a direction vector in y-down coordinates."""
    return math.degrees(math.atan2(-u[1], u[0]))


def readable_angle(u: Pt) -> float:
    """Text angle for running text along direction ``u`` so it never reads upside down.

    Horizontal -> 0, vertical -> 90 (reads bottom-to-top, the drafting convention).
    """
    a = screen_angle(u)
    while a <= -90.0 + 1e-6:
        a += 180.0
    while a > 90.0 + 1e-6:
        a -= 180.0
    if abs(a + 90.0) < 1e-6:
        a = 90.0
    return a


def text_axes(angle_deg: float) -> tuple[Pt, Pt]:
    """(reading direction, glyph-up direction) on screen for text at ``angle_deg``."""
    r = math.radians(angle_deg)
    u = (math.cos(r), -math.sin(r))
    v = (-math.sin(r), -math.cos(r))
    return u, v


def polyline_length(pts: Sequence[Sequence[float]]) -> float:
    return sum(dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def point_at(pts: Sequence[Pt], s: float) -> tuple[Pt, int]:
    """Point at arc length ``s`` along a polyline and the index of its segment."""
    acc = 0.0
    for i in range(len(pts) - 1):
        L = dist(pts[i], pts[i + 1])
        if acc + L >= s or i == len(pts) - 2:
            t = 0.0 if L == 0 else max(0.0, min(1.0, (s - acc) / L))
            a, b = pts[i], pts[i + 1]
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), i
        acc += L
    return pts[-1], len(pts) - 2


def cumulative(pts: Sequence[Sequence[float]]) -> list[float]:
    out = [0.0]
    for i in range(len(pts) - 1):
        out.append(out[-1] + dist(pts[i], pts[i + 1]))
    return out


def sub_polyline(pts: Sequence[Pt], s0: float, s1: float) -> list[Pt]:
    """The piece of a polyline between arc lengths ``s0 < s1`` (vertices kept)."""
    cum = cumulative(pts)
    out: list[Pt] = [point_at(pts, s0)[0]]
    for i in range(1, len(pts) - 1):
        if s0 < cum[i] < s1:
            out.append(tuple(pts[i]))  # type: ignore[arg-type]
    out.append(point_at(pts, s1)[0])
    return out


def bbox_of(points: Iterable[Sequence[float]]) -> BBox:
    xs: list[float] = []
    ys: list[float] = []
    for p in points:
        xs.append(p[0])
        ys.append(p[1])
    return (min(xs), min(ys), max(xs), max(ys))


def bbox_union(boxes: Iterable[BBox]) -> BBox:
    bs = list(boxes)
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def inflate(b: BBox, d: float) -> BBox:
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def project_on_segment(p: Sequence[float], a: Sequence[float], b: Sequence[float]) -> tuple[float, float]:
    """(t, distance) of the orthogonal projection of ``p`` on segment ``ab``; t in [0, 1]."""
    ab = [y - x for x, y in zip(a, b)]
    L2 = dot(ab, ab)
    if L2 == 0:
        return 0.0, dist(p, a)
    t = max(0.0, min(1.0, dot([y - x for x, y in zip(a, p)], ab) / L2))
    q = [x + t * d for x, d in zip(a, ab)]
    return t, dist(p, q)


def segment_intersection(a: Pt, b: Pt, c: Pt, d: Pt) -> tuple[float, float] | None:
    """Parameters (t, u) where segments ab and cd properly intersect, else None."""
    r = sub(b, a)
    s = sub(d, c)
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-12:
        return None
    qp = sub(c, a)
    t = (qp[0] * s[1] - qp[1] * s[0]) / den
    u = (qp[0] * r[1] - qp[1] * r[0]) / den
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return t, u
    return None


def rotated_rect(center: Pt, length: float, height: float, angle_deg: float) -> list[Pt]:
    """Corners of a rectangle of size length x height centred on ``center`` at a screen angle."""
    u, v = text_axes(angle_deg)
    hl, hh = length / 2.0, height / 2.0
    return [
        (center[0] - u[0] * hl - v[0] * hh, center[1] - u[1] * hl - v[1] * hh),
        (center[0] + u[0] * hl - v[0] * hh, center[1] + u[1] * hl - v[1] * hh),
        (center[0] + u[0] * hl + v[0] * hh, center[1] + u[1] * hl + v[1] * hh),
        (center[0] - u[0] * hl + v[0] * hh, center[1] - u[1] * hl + v[1] * hh),
    ]


def arc_points(center: Pt, r: float, a0: float, a1: float, step_deg: float = 10.0) -> list[Pt]:
    """Polyline approximation of a circular arc; angles are screen degrees (ccw)."""
    n = max(2, int(math.ceil(abs(a1 - a0) / step_deg)) + 1)
    out = []
    for i in range(n):
        a = math.radians(a0 + (a1 - a0) * i / (n - 1))
        out.append((center[0] + r * math.cos(a), center[1] - r * math.sin(a)))
    return out


def r3(x: float) -> float:
    """Round for JSON output (stable, avoids -0.0)."""
    v = round(float(x), 3)
    return 0.0 if v == 0 else v
