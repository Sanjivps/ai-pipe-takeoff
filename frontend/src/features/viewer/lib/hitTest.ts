/**
 * Geometric hit testing for the sheet overlay: click/hover picking with a screen-space
 * tolerance, marquee (box) selection, and "nearest point on a pipe" for placing fittings.
 *
 * Picking is done in geometry rather than with DOM events so thin 1–2 px pipes are easy to
 * hit, overlapping items resolve predictably, and hover never re-renders the overlay.
 */
import type { BBox, FittingOut, FixtureOut, PipeOut, Point, SheetDetail } from '@/api/types';
import { bboxContainsPoint, distance, projectOnSegment } from '@/lib/geometry';

import { itemKey, type ItemKey, type ItemKind } from './items';
import { GridIndex } from './spatialIndex';

type Entry =
  | { kind: 'pipe'; pipe: PipeOut; seg: number }
  | { kind: 'fitting'; fitting: FittingOut }
  | { kind: 'fixture'; fixture: FixtureOut };

export interface HitIndex {
  readonly grid: GridIndex<Entry>;
  readonly count: number;
}

export interface Hit {
  key: ItemKey;
  kind: ItemKind;
  /** Pick score in sheet points (smaller wins); not always a true distance. */
  score: number;
}

/** Filter deciding which items are pickable (e.g. visible systems/categories only). */
export type ItemFilter = (kind: ItemKind, system: string | null) => boolean;

const acceptAll: ItemFilter = () => true;

/** Grid cell size in points: about one pipe-label length, a good balance for real sheets. */
const CELL = 24;

/** Build the index for a sheet's items. O(total segments). */
export function buildHitIndex(
  detail: Pick<SheetDetail, 'pipes' | 'fittings' | 'fixtures'>,
): HitIndex {
  const grid = new GridIndex<Entry>(CELL);
  let count = 0;
  for (const pipe of detail.pipes) {
    const pts = pipe.points;
    for (let i = 0; i < pts.length - 1; i += 1) {
      const a = pts[i]!;
      const b = pts[i + 1]!;
      grid.insert(
        [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])],
        { kind: 'pipe', pipe, seg: i },
      );
    }
    if (pts.length === 1) {
      const a = pts[0]!;
      grid.insert([a[0], a[1], a[0], a[1]], { kind: 'pipe', pipe, seg: -1 });
    }
    count += 1;
  }
  for (const fitting of detail.fittings) {
    grid.insert([fitting.x, fitting.y, fitting.x, fitting.y], { kind: 'fitting', fitting });
    count += 1;
  }
  for (const fixture of detail.fixtures) {
    grid.insert(fixture.bbox, { kind: 'fixture', fixture });
    count += 1;
  }
  return { grid, count };
}

function pipeSegmentDistance(p: Point, pipe: PipeOut, seg: number): number {
  const pts = pipe.points;
  if (seg < 0) return distance(p, pts[0]!);
  return distance(p, projectOnSegment(p, pts[seg]!, pts[seg + 1]!).point);
}

/**
 * Pick the item under `p` within `tolerance` sheet points.
 *
 * Scoring: fittings (small point targets) get a bonus so they win over the pipe they sit on;
 * a click inside a fixture box scores as if it were `0.6 × tolerance` away, so a pipe running
 * through the fixture is still pickable by clicking right on it.
 */
export function hitTest(
  index: HitIndex,
  p: Point,
  tolerance: number,
  filter: ItemFilter = acceptAll,
): Hit | null {
  let best: Hit | null = null;
  const box: BBox = [p[0] - tolerance, p[1] - tolerance, p[0] + tolerance, p[1] + tolerance];
  index.grid.visit(box, (entry) => {
    let score: number;
    let hit: Hit;
    switch (entry.kind) {
      case 'pipe': {
        if (!filter('pipe', entry.pipe.system)) return;
        const d = pipeSegmentDistance(p, entry.pipe, entry.seg);
        if (d > tolerance) return;
        score = d;
        hit = { key: itemKey('pipe', entry.pipe.id), kind: 'pipe', score };
        break;
      }
      case 'fitting': {
        if (!filter('fitting', entry.fitting.system)) return;
        const d = distance(p, [entry.fitting.x, entry.fitting.y]);
        if (d > tolerance) return;
        score = d * 0.5;
        hit = { key: itemKey('fitting', entry.fitting.id), kind: 'fitting', score };
        break;
      }
      case 'fixture': {
        if (!filter('fixture', entry.fixture.system)) return;
        const b = entry.fixture.bbox;
        let d: number;
        if (bboxContainsPoint(b, p)) d = tolerance * 0.6;
        else {
          const dx = Math.max(b[0] - p[0], 0, p[0] - b[2]);
          const dy = Math.max(b[1] - p[1], 0, p[1] - b[3]);
          d = Math.hypot(dx, dy);
          if (d > tolerance) return;
          d = tolerance * 0.6 + d * 0.4;
        }
        score = d;
        hit = { key: itemKey('fixture', entry.fixture.id), kind: 'fixture', score };
        break;
      }
    }
    if (!best || score < best.score) best = hit;
  });
  return best;
}

// ------------------------------------------------------------------ marquee

/** Liang–Barsky style test: does segment ab intersect the axis-aligned box? */
export function segmentIntersectsBox(a: Point, b: Point, box: BBox): boolean {
  if (bboxContainsPoint(box, a) || bboxContainsPoint(box, b)) return true;
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  let t0 = 0;
  let t1 = 1;
  const clip = (p: number, q: number): boolean => {
    if (p === 0) return q >= 0;
    const r = q / p;
    if (p < 0) {
      if (r > t1) return false;
      if (r > t0) t0 = r;
    } else {
      if (r < t0) return false;
      if (r < t1) t1 = r;
    }
    return true;
  };
  return (
    clip(-dx, a[0] - box[0]) &&
    clip(dx, box[2] - a[0]) &&
    clip(-dy, a[1] - box[1]) &&
    clip(dy, box[3] - a[1]) &&
    t0 <= t1
  );
}

/**
 * Items touched by a marquee box ("crossing" selection): pipes with any segment crossing the
 * box, fittings inside it, fixtures overlapping it. Returned in a stable order.
 */
export function itemsInBox(index: HitIndex, box: BBox, filter: ItemFilter = acceptAll): ItemKey[] {
  const found = new Set<ItemKey>();
  index.grid.visit(box, (entry) => {
    switch (entry.kind) {
      case 'pipe': {
        const key = itemKey('pipe', entry.pipe.id);
        if (found.has(key) || !filter('pipe', entry.pipe.system)) return;
        const pts = entry.pipe.points;
        const hit =
          entry.seg < 0
            ? bboxContainsPoint(box, pts[0]!)
            : segmentIntersectsBox(pts[entry.seg]!, pts[entry.seg + 1]!, box);
        if (hit) found.add(key);
        return;
      }
      case 'fitting':
        if (filter('fitting', entry.fitting.system))
          found.add(itemKey('fitting', entry.fitting.id));
        return;
      case 'fixture':
        if (filter('fixture', entry.fixture.system))
          found.add(itemKey('fixture', entry.fixture.id));
        return;
    }
  });
  return [...found];
}

// ------------------------------------------------------------------ nearest pipe

export interface PipePoint {
  pipe: PipeOut;
  point: Point;
  distance: number;
  /** True when `point` is one of the pipe's vertices. */
  atVertex: boolean;
}

/**
 * Nearest point on any (filtered) pipe within `tolerance`. A vertex within `tolerance / 2`
 * always wins over mid-segment points, since fittings sit at vertices.
 */
export function nearestPipePoint(
  index: HitIndex,
  p: Point,
  tolerance: number,
  filter: ItemFilter = acceptAll,
): PipePoint | null {
  let best: PipePoint | null = null;
  let bestScore = Infinity;
  const box: BBox = [p[0] - tolerance, p[1] - tolerance, p[0] + tolerance, p[1] + tolerance];
  index.grid.visit(box, (entry) => {
    if (entry.kind !== 'pipe' || entry.seg < 0 || !filter('pipe', entry.pipe.system)) return;
    const a = entry.pipe.points[entry.seg]!;
    const b = entry.pipe.points[entry.seg + 1]!;
    for (const v of [a, b]) {
      const d = distance(p, v);
      // Vertex scores are offset by -tolerance so any vertex in range beats any segment point.
      if (d <= tolerance / 2 && d - tolerance < bestScore) {
        bestScore = d - tolerance;
        best = { pipe: entry.pipe, point: [v[0], v[1]], distance: d, atVertex: true };
      }
    }
    const { point } = projectOnSegment(p, a, b);
    const d = distance(p, point);
    if (d <= tolerance && d < bestScore) {
      bestScore = d;
      best = { pipe: entry.pipe, point, distance: d, atVertex: false };
    }
  });
  return best;
}
