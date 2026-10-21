/**
 * Geometry helpers for the sheet overlay. Everything is in display-space PDF points
 * (origin top-left, y down) — the same space as the API and the SVG `viewBox`.
 * BBoxes are `[x0, y0, x1, y1]` with x0 <= x1 and y0 <= y1.
 */
import type { BBox, Point } from '@/api/types';

export type { BBox, Point };

export const clamp = (value: number, min: number, max: number): number =>
  Math.min(max, Math.max(min, value));

export function distance(a: Point, b: Point): number {
  return Math.hypot(b[0] - a[0], b[1] - a[1]);
}

/** Total length of a polyline in points (0 for fewer than two points). */
export function polylineLength(points: readonly Point[]): number {
  let total = 0;
  for (let i = 1; i < points.length; i += 1) {
    total += distance(points[i - 1]!, points[i]!);
  }
  return total;
}

/** Polyline length in feet, or `null` when there is no usable scale. */
export function polylineLengthFt(
  points: readonly Point[],
  ptsPerFt: number | null | undefined,
): number | null {
  if (!ptsPerFt || !Number.isFinite(ptsPerFt) || ptsPerFt <= 0) return null;
  return polylineLength(points) / ptsPerFt;
}

/** Points per foot for an architectural scale `inches` = 1 ft, e.g. 0.25 (1/4") -> 18. */
export function ptsPerFtFromScale(paperInchesPerFoot: number): number {
  return paperInchesPerFoot * 72;
}

// ------------------------------------------------------------------ bboxes

/** Normalized bbox spanning two corner points (in any order). */
export function bboxFromCorners(a: Point, b: Point): BBox {
  return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];
}

/** Bounding box of a set of points, or `null` when empty. */
export function bboxOfPoints(points: readonly Point[]): BBox | null {
  if (points.length === 0) return null;
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const [x, y] of points) {
    if (x < x0) x0 = x;
    if (y < y0) y0 = y;
    if (x > x1) x1 = x;
    if (y > y1) y1 = y;
  }
  return [x0, y0, x1, y1];
}

export const bboxWidth = (b: BBox): number => b[2] - b[0];
export const bboxHeight = (b: BBox): number => b[3] - b[1];
export const bboxArea = (b: BBox): number => Math.max(0, bboxWidth(b)) * Math.max(0, bboxHeight(b));
export const bboxCenter = (b: BBox): Point => [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];

export function bboxUnion(a: BBox, b: BBox): BBox {
  return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])];
}

/** Union of many bboxes, or `null` when empty. */
export function bboxesUnion(boxes: readonly BBox[]): BBox | null {
  if (boxes.length === 0) return null;
  return boxes.reduce((acc, box) => bboxUnion(acc, box));
}

/** Grow (or shrink, with a negative pad) a bbox on all sides. */
export function expandBBox(b: BBox, pad: number): BBox {
  return [b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad];
}

export function bboxContainsPoint(b: BBox, p: Point, pad = 0): boolean {
  return p[0] >= b[0] - pad && p[0] <= b[2] + pad && p[1] >= b[1] - pad && p[1] <= b[3] + pad;
}

/** True when `outer` fully contains `inner`. */
export function bboxContainsBBox(outer: BBox, inner: BBox): boolean {
  return (
    inner[0] >= outer[0] && inner[1] >= outer[1] && inner[2] <= outer[2] && inner[3] <= outer[3]
  );
}

/** True when the boxes overlap or touch. */
export function bboxIntersects(a: BBox, b: BBox): boolean {
  return a[0] <= b[2] && b[0] <= a[2] && a[1] <= b[3] && b[1] <= a[3];
}

// ------------------------------------------------------------------ hit testing

/** Closest point on segment ab to p, with the segment parameter t in [0, 1]. */
export function projectOnSegment(p: Point, a: Point, b: Point): { point: Point; t: number } {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const len2 = dx * dx + dy * dy;
  if (len2 === 0) return { point: [a[0], a[1]], t: 0 };
  const t = clamp(((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2, 0, 1);
  return { point: [a[0] + t * dx, a[1] + t * dy], t };
}

export function pointSegmentDistance(p: Point, a: Point, b: Point): number {
  return distance(p, projectOnSegment(p, a, b).point);
}

export interface PolylineHit {
  distance: number;
  /** Index of the segment (points[i] -> points[i + 1]). */
  segmentIndex: number;
  /** Closest point on the polyline. */
  point: Point;
}

/** Closest point on a polyline to p, or `null` for an empty polyline. */
export function nearestOnPolyline(p: Point, points: readonly Point[]): PolylineHit | null {
  if (points.length === 0) return null;
  if (points.length === 1) {
    const only = points[0]!;
    return { distance: distance(p, only), segmentIndex: 0, point: [only[0], only[1]] };
  }
  let best: PolylineHit | null = null;
  for (let i = 0; i < points.length - 1; i += 1) {
    const { point } = projectOnSegment(p, points[i]!, points[i + 1]!);
    const d = distance(p, point);
    if (!best || d < best.distance) best = { distance: d, segmentIndex: i, point };
  }
  return best;
}

export function pointPolylineDistance(p: Point, points: readonly Point[]): number {
  return nearestOnPolyline(p, points)?.distance ?? Infinity;
}

/**
 * Point at fraction `t` (0..1) along a polyline, plus the direction there in degrees
 * (screen space, 0 = +x, clockwise positive because y points down). Useful for labels.
 */
export function pointAlongPolyline(
  points: readonly Point[],
  t: number,
): { point: Point; angle: number } | null {
  if (points.length === 0) return null;
  const first = points[0]!;
  if (points.length === 1) return { point: [first[0], first[1]], angle: 0 };
  const total = polylineLength(points);
  let remaining = clamp(t, 0, 1) * total;
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1]!;
    const b = points[i]!;
    const seg = distance(a, b);
    if (remaining <= seg || i === points.length - 1) {
      const f = seg === 0 ? 0 : clamp(remaining / seg, 0, 1);
      return {
        point: [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f],
        angle: (Math.atan2(b[1] - a[1], b[0] - a[0]) * 180) / Math.PI,
      };
    }
    remaining -= seg;
  }
  return { point: [first[0], first[1]], angle: 0 };
}

/** Midpoint along a polyline's length (with direction). */
export function polylineMidpoint(points: readonly Point[]): { point: Point; angle: number } | null {
  return pointAlongPolyline(points, 0.5);
}

/**
 * Snap `p` so the segment origin -> p lies on a multiple of `stepDeg` degrees
 * (45 for ortho + diagonals, 90 for ortho only), preserving the distance.
 */
export function snapToAngle(origin: Point, p: Point, stepDeg = 45): Point {
  const dx = p[0] - origin[0];
  const dy = p[1] - origin[1];
  const len = Math.hypot(dx, dy);
  if (len === 0) return [p[0], p[1]];
  const step = (stepDeg * Math.PI) / 180;
  const angle = Math.round(Math.atan2(dy, dx) / step) * step;
  const x = origin[0] + Math.cos(angle) * len;
  const y = origin[1] + Math.sin(angle) * len;
  // Remove float noise on exact axes.
  return [
    Math.abs(x - origin[0]) < 1e-9 ? origin[0] : x,
    Math.abs(y - origin[1]) < 1e-9 ? origin[1] : y,
  ];
}

/** Convert a client (screen) point to SVG user space using the element's CTM. */
export function clientToSvgPoint(svg: SVGSVGElement, clientX: number, clientY: number): Point {
  const ctm = svg.getScreenCTM();
  if (!ctm) return [clientX, clientY];
  const inv = ctm.inverse();
  return [inv.a * clientX + inv.c * clientY + inv.e, inv.b * clientX + inv.d * clientY + inv.f];
}
