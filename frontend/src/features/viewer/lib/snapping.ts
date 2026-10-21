/**
 * Point snapping for the drawing tools (Draw pipe, Calibrate, Measure, Add fitting).
 *
 * Precedence:
 *  1. Angle lock (Shift): the point is constrained to the nearest 45° ray from the anchor.
 *     A vertex lying close to that ray is then honoured by sliding along the ray to it, so a
 *     locked line can still end exactly level with an existing endpoint.
 *  2. Vertex snap: the nearest pipe endpoint (preferred) or interior vertex within tolerance,
 *     including the points of the polyline being drawn (to close loops / join back).
 *  3. Otherwise the raw cursor.
 */
import type { BBox, PipeOut, Point } from '@/api/types';
import { distance, snapToAngle } from '@/lib/geometry';

import { GridIndex } from './spatialIndex';

export type SnapKind = 'endpoint' | 'vertex' | 'angle' | 'none';

export interface SnapResult {
  point: Point;
  kind: SnapKind;
  /** The vertex snapped to, when any. */
  target?: Point;
}

interface VertexEntry {
  point: Point;
  endpoint: boolean;
}

export interface VertexIndex {
  readonly grid: GridIndex<VertexEntry>;
}

/** Index every pipe vertex (endpoints flagged). */
export function buildVertexIndex(pipes: readonly Pick<PipeOut, 'points'>[]): VertexIndex {
  const grid = new GridIndex<VertexEntry>(16);
  for (const pipe of pipes) {
    const pts = pipe.points;
    for (let i = 0; i < pts.length; i += 1) {
      const p = pts[i]!;
      grid.insert([p[0], p[1], p[0], p[1]], {
        point: p,
        endpoint: i === 0 || i === pts.length - 1,
      });
    }
  }
  return { grid };
}

/** Endpoints are "stickier": they win against an interior vertex up to this distance ratio. */
const ENDPOINT_PREFERENCE = 1.5;

/** Nearest vertex within `tolerance` of `p` (endpoints preferred), or null. */
export function nearestVertex(
  index: VertexIndex | null,
  p: Point,
  tolerance: number,
  extra: readonly Point[] = [],
): { point: Point; endpoint: boolean; distance: number } | null {
  let best: { point: Point; endpoint: boolean; distance: number } | null = null;
  let bestScore = Infinity;
  const consider = (point: Point, endpoint: boolean) => {
    const d = distance(p, point);
    if (d > tolerance) return;
    const score = endpoint ? d / ENDPOINT_PREFERENCE : d;
    if (score < bestScore) {
      bestScore = score;
      best = { point, endpoint, distance: d };
    }
  };
  if (index) {
    const box: BBox = [p[0] - tolerance, p[1] - tolerance, p[0] + tolerance, p[1] + tolerance];
    index.grid.visit(box, (entry) => consider(entry.point, entry.endpoint));
  }
  for (const point of extra) consider(point, true);
  return best;
}

export interface SnapOptions {
  /** Raw cursor in sheet points. */
  cursor: Point;
  /** Previous point of the polyline being drawn (enables angle lock). */
  anchor?: Point | null;
  /** Shift held: lock to 0/45/90°. */
  angleLock?: boolean;
  /** Angle step for the lock, degrees (default 45). */
  angleStep?: number;
  vertices: VertexIndex | null;
  /** Snap radius in sheet points (derive from a screen-pixel radius and the zoom). */
  tolerance: number;
  /** Additional snap targets, e.g. the draft polyline's own points. */
  extraPoints?: readonly Point[];
  /** Disable vertex snapping (e.g. Alt held). */
  disableVertexSnap?: boolean;
}

/** Project `p` onto the ray from `origin` through `dir` (unit direction); t >= 0. */
function projectOnRay(p: Point, origin: Point, dir: Point): { point: Point; t: number } {
  const t = Math.max(0, (p[0] - origin[0]) * dir[0] + (p[1] - origin[1]) * dir[1]);
  return { point: [origin[0] + dir[0] * t, origin[1] + dir[1] * t], t };
}

export function snapPoint({
  cursor,
  anchor = null,
  angleLock = false,
  angleStep = 45,
  vertices,
  tolerance,
  extraPoints = [],
  disableVertexSnap = false,
}: SnapOptions): SnapResult {
  if (angleLock && anchor) {
    const locked = snapToAngle(anchor, cursor, angleStep);
    const len = distance(anchor, locked);
    if (len === 0) return { point: locked, kind: 'angle' };
    const dir: Point = [(locked[0] - anchor[0]) / len, (locked[1] - anchor[1]) / len];
    if (!disableVertexSnap) {
      // A vertex near the locked point, slid onto the ray: keeps the angle, matches its extent.
      const near = nearestVertex(vertices, locked, tolerance * 2, extraPoints);
      if (near && near.point !== anchor) {
        const proj = projectOnRay(near.point, anchor, dir);
        if (proj.t > 0 && distance(proj.point, near.point) <= tolerance) {
          // Exactly on the ray: a true vertex snap.
          if (distance(proj.point, near.point) < 1e-6) {
            return {
              point: [near.point[0], near.point[1]],
              kind: near.endpoint ? 'endpoint' : 'vertex',
              target: near.point,
            };
          }
          return { point: proj.point, kind: 'angle', target: near.point };
        }
      }
    }
    return { point: locked, kind: 'angle' };
  }

  if (!disableVertexSnap) {
    const near = nearestVertex(vertices, cursor, tolerance, extraPoints);
    if (near) {
      return {
        point: [near.point[0], near.point[1]],
        kind: near.endpoint ? 'endpoint' : 'vertex',
        target: near.point,
      };
    }
  }
  return { point: [cursor[0], cursor[1]], kind: 'none' };
}
