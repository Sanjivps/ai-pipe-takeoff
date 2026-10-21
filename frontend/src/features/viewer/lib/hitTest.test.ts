import { describe, expect, it } from 'vitest';

import { makeFitting, makeFixture, makePipe } from '@/test/fixtures';

import {
  buildHitIndex,
  hitTest,
  itemsInBox,
  nearestPipePoint,
  segmentIntersectsBox,
} from './hitTest';
import { GridIndex } from './spatialIndex';

describe('GridIndex', () => {
  it('returns each value once even when it spans many cells', () => {
    const grid = new GridIndex<string>(10);
    grid.insert([0, 0, 100, 5], 'long');
    grid.insert([50, 50, 52, 52], 'small');
    expect(grid.query([0, 0, 100, 100]).sort()).toEqual(['long', 'small']);
    expect(grid.query([60, 0, 70, 4])).toEqual(['long']);
    expect(grid.query([200, 200, 300, 300])).toEqual([]);
  });

  it('handles negative coordinates and ignores non-finite boxes', () => {
    const grid = new GridIndex<number>(16);
    grid.insert([-40, -40, -30, -30], 1);
    grid.insert([Number.NaN, 0, 1, 1], 2);
    expect(grid.query([-35, -35, -34, -34])).toEqual([1]);
    expect(grid.size).toBe(1);
  });

  it('keeps oversized entries queryable', () => {
    const grid = new GridIndex<string>(1);
    grid.insert([0, 0, 1_000, 1_000], 'huge');
    expect(grid.query([500, 500, 501, 501])).toEqual(['huge']);
  });

  it('stops visiting when the callback returns false', () => {
    const grid = new GridIndex<number>(10);
    for (let i = 0; i < 10; i += 1) grid.insert([i, i, i + 1, i + 1], i);
    let seen = 0;
    grid.visit([0, 0, 20, 20], () => {
      seen += 1;
      return seen < 3;
    });
    expect(seen).toBe(3);
  });
});

describe('segmentIntersectsBox', () => {
  const box: [number, number, number, number] = [10, 10, 20, 20];
  it('detects crossing, containment and misses', () => {
    expect(segmentIntersectsBox([0, 15], [30, 15], box)).toBe(true); // crosses
    expect(segmentIntersectsBox([12, 12], [14, 14], box)).toBe(true); // inside
    expect(segmentIntersectsBox([0, 0], [30, 5], box)).toBe(false); // passes above
    expect(segmentIntersectsBox([0, 0], [30, 30], box)).toBe(true); // diagonal through
    expect(segmentIntersectsBox([0, 19], [19, 0], box)).toBe(false); // misses the corner
    expect(segmentIntersectsBox([15, 0], [15, 9.9], box)).toBe(false); // stops short
  });
});

describe('hitTest', () => {
  const pipe = makePipe({
    id: 'p1',
    points: [
      [100, 100],
      [200, 100],
      [200, 200],
    ],
  });
  const other = makePipe({
    id: 'p2',
    system: 'CW',
    points: [
      [100, 104],
      [200, 104],
    ],
  });
  const fitting = makeFitting({ id: 'f1', x: 200, y: 100 });
  const fixture = makeFixture({ id: 'x1', bbox: [300, 300, 340, 330] });
  const index = buildHitIndex({ pipes: [pipe, other], fittings: [fitting], fixtures: [fixture] });

  it('picks the closest pipe within tolerance', () => {
    expect(hitTest(index, [150, 101], 4)?.key).toBe('pipe:p1');
    expect(hitTest(index, [150, 103.5], 4)?.key).toBe('pipe:p2');
    expect(hitTest(index, [150, 140], 4)).toBeNull();
  });

  it('prefers a fitting over the pipe it sits on', () => {
    expect(hitTest(index, [201, 101], 5)?.key).toBe('fitting:f1');
  });

  it('picks fixtures by their box', () => {
    expect(hitTest(index, [320, 315], 4)?.key).toBe('fixture:x1');
    expect(hitTest(index, [342, 315], 4)?.key).toBe('fixture:x1');
  });

  it('a pipe through a fixture is still pickable right on the pipe', () => {
    const through = makePipe({
      id: 'p3',
      points: [
        [280, 315],
        [360, 315],
      ],
    });
    const idx = buildHitIndex({ pipes: [through], fittings: [], fixtures: [fixture] });
    expect(hitTest(idx, [320, 315.5], 4)?.key).toBe('pipe:p3');
    expect(hitTest(idx, [320, 302], 4)?.key).toBe('fixture:x1');
  });

  it('honours the visibility filter', () => {
    const onlyCw = (_kind: string, system: string | null) => system === 'CW';
    expect(hitTest(index, [150, 101], 4, onlyCw)?.key).toBe('pipe:p2');
  });

  it('marquee selects crossing pipes, contained fittings and overlapping fixtures', () => {
    expect(itemsInBox(index, [140, 90, 160, 110]).sort()).toEqual(['pipe:p1', 'pipe:p2']);
    expect(itemsInBox(index, [190, 150, 210, 160])).toEqual(['pipe:p1']);
    expect(itemsInBox(index, [195, 95, 205, 102]).sort()).toEqual(['fitting:f1', 'pipe:p1']);
    expect(itemsInBox(index, [330, 320, 400, 400])).toEqual(['fixture:x1']);
    expect(itemsInBox(index, [500, 500, 600, 600])).toEqual([]);
  });

  it('finds the nearest point on a pipe, preferring vertices', () => {
    const mid = nearestPipePoint(index, [150, 98], 6);
    expect(mid?.pipe.id).toBe('p1');
    expect(mid?.point).toEqual([150, 100]);
    expect(mid?.atVertex).toBe(false);
    const corner = nearestPipePoint(index, [198, 101], 8);
    expect(corner?.point).toEqual([200, 100]);
    expect(corner?.atVertex).toBe(true);
  });

  it('scales to thousands of pipes', () => {
    const pipes = Array.from({ length: 5000 }, (_, i) =>
      makePipe({
        id: `bulk-${i}`,
        points: [
          [(i % 100) * 20, Math.floor(i / 100) * 20],
          [(i % 100) * 20 + 15, Math.floor(i / 100) * 20],
        ],
      }),
    );
    const big = buildHitIndex({ pipes, fittings: [], fixtures: [] });
    const start = performance.now();
    for (let i = 0; i < 2000; i += 1) hitTest(big, [(i % 100) * 20 + 7, 40], 3);
    expect(performance.now() - start).toBeLessThan(500);
    expect(hitTest(big, [207, 40], 3)?.key).toBe('pipe:bulk-210');
  });
});
