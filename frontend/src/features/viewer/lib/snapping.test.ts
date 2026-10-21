import { describe, expect, it } from 'vitest';

import { buildVertexIndex, nearestVertex, snapPoint } from './snapping';

const pipes = [
  {
    points: [
      [100, 100],
      [200, 100],
      [200, 200],
    ] as [number, number][],
  },
  {
    points: [
      [300, 300],
      [400, 300],
    ] as [number, number][],
  },
];

describe('vertex index', () => {
  const index = buildVertexIndex(pipes);

  it('finds the nearest vertex within tolerance', () => {
    expect(nearestVertex(index, [203, 98], 6)?.point).toEqual([200, 100]);
    expect(nearestVertex(index, [250, 250], 6)).toBeNull();
  });

  it('prefers endpoints over interior vertices at similar distance', () => {
    // [200,100] is an interior vertex at distance 4; [200, 200] endpoint is far. Make a case
    // where an endpoint is slightly farther than an interior vertex.
    const idx = buildVertexIndex([
      {
        points: [
          [0, 0],
          [10, 0],
          [20, 0],
        ],
      },
      {
        points: [
          [13, 0],
          [13, 50],
        ],
      },
    ]);
    const hit = nearestVertex(idx, [11.5, 0], 5);
    // Interior [10,0] at 1.5, endpoint [13,0] at 1.5 -> endpoint wins.
    expect(hit?.point).toEqual([13, 0]);
    expect(hit?.endpoint).toBe(true);
  });

  it('includes extra points (the draft polyline)', () => {
    expect(nearestVertex(null, [51, 50], 3, [[50, 50]])?.point).toEqual([50, 50]);
  });
});

describe('snapPoint', () => {
  const vertices = buildVertexIndex(pipes);

  it('snaps to an endpoint', () => {
    const r = snapPoint({ cursor: [398, 303], vertices, tolerance: 6 });
    expect(r.kind).toBe('endpoint');
    expect(r.point).toEqual([400, 300]);
  });

  it('snaps to an interior vertex', () => {
    const r = snapPoint({ cursor: [202, 101], vertices, tolerance: 6 });
    expect(r.kind).toBe('vertex');
    expect(r.point).toEqual([200, 100]);
  });

  it('returns the raw cursor when nothing is near', () => {
    const r = snapPoint({ cursor: [250.5, 250.5], vertices, tolerance: 6 });
    expect(r).toEqual({ point: [250.5, 250.5], kind: 'none' });
  });

  it('locks to 0/45/90 degrees from the anchor', () => {
    const horizontal = snapPoint({
      cursor: [600, 512],
      anchor: [500, 500],
      angleLock: true,
      vertices: null,
      tolerance: 6,
    });
    expect(horizontal.kind).toBe('angle');
    expect(horizontal.point[1]).toBeCloseTo(500, 9);

    const diagonal = snapPoint({
      cursor: [560, 548],
      anchor: [500, 500],
      angleLock: true,
      vertices: null,
      tolerance: 6,
    });
    const [dx, dy] = [diagonal.point[0] - 500, diagonal.point[1] - 500];
    expect(dx).toBeCloseTo(dy, 9);

    const vertical = snapPoint({
      cursor: [503, 300],
      anchor: [500, 500],
      angleLock: true,
      vertices: null,
      tolerance: 6,
    });
    expect(vertical.point[0]).toBeCloseTo(500, 9);
  });

  it('slides along a locked ray to line up with a nearby vertex', () => {
    // Anchor level with the endpoint [400, 300]: locked horizontal ray reaches it exactly.
    const r = snapPoint({
      cursor: [398, 304],
      anchor: [250, 300],
      angleLock: true,
      vertices,
      tolerance: 6,
    });
    expect(r.kind).toBe('endpoint');
    expect(r.point).toEqual([400, 300]);

    // Anchor slightly off: the result stays on the ray but at the vertex's extent.
    const off = snapPoint({
      cursor: [399, 305],
      anchor: [250, 303],
      angleLock: true,
      vertices,
      tolerance: 6,
    });
    expect(off.kind).toBe('angle');
    expect(off.point[1]).toBeCloseTo(303, 9);
    expect(off.point[0]).toBeCloseTo(400, 9);
  });

  it('can disable vertex snapping', () => {
    const r = snapPoint({
      cursor: [398, 303],
      vertices,
      tolerance: 6,
      disableVertexSnap: true,
    });
    expect(r.kind).toBe('none');
  });
});
