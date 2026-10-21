import { describe, expect, it } from 'vitest';

import type { Point } from '@/api/types';

import {
  bboxArea,
  bboxCenter,
  bboxContainsBBox,
  bboxContainsPoint,
  bboxesUnion,
  bboxFromCorners,
  bboxIntersects,
  bboxOfPoints,
  distance,
  expandBBox,
  nearestOnPolyline,
  pointAlongPolyline,
  pointPolylineDistance,
  pointSegmentDistance,
  polylineLength,
  polylineLengthFt,
  polylineMidpoint,
  ptsPerFtFromScale,
  snapToAngle,
} from './geometry';

const L: Point[] = [
  [0, 0],
  [30, 0],
  [30, 40],
];

describe('lengths', () => {
  it('measures polylines', () => {
    expect(distance([0, 0], [3, 4])).toBe(5);
    expect(polylineLength(L)).toBe(70);
    expect(polylineLength([])).toBe(0);
    expect(polylineLength([[1, 1]])).toBe(0);
  });

  it('converts to feet only with a usable scale', () => {
    expect(ptsPerFtFromScale(0.25)).toBe(18);
    expect(polylineLengthFt(L, 18)).toBeCloseTo(70 / 18);
    expect(polylineLengthFt(L, null)).toBeNull();
    expect(polylineLengthFt(L, 0)).toBeNull();
    expect(polylineLengthFt(L, NaN)).toBeNull();
  });
});

describe('bboxes', () => {
  it('builds and measures boxes', () => {
    expect(bboxFromCorners([10, 20], [0, 5])).toEqual([0, 5, 10, 20]);
    expect(bboxOfPoints(L)).toEqual([0, 0, 30, 40]);
    expect(bboxOfPoints([])).toBeNull();
    expect(bboxArea([0, 0, 10, 5])).toBe(50);
    expect(bboxArea([10, 10, 0, 0])).toBe(0);
    expect(bboxCenter([0, 0, 10, 20])).toEqual([5, 10]);
    expect(expandBBox([0, 0, 10, 10], 2)).toEqual([-2, -2, 12, 12]);
    expect(
      bboxesUnion([
        [0, 0, 1, 1],
        [5, -2, 6, 3],
      ]),
    ).toEqual([0, -2, 6, 3]);
    expect(bboxesUnion([])).toBeNull();
  });

  it('tests containment and intersection', () => {
    expect(bboxContainsPoint([0, 0, 10, 10], [10, 10])).toBe(true);
    expect(bboxContainsPoint([0, 0, 10, 10], [11, 5])).toBe(false);
    expect(bboxContainsPoint([0, 0, 10, 10], [11, 5], 1)).toBe(true);
    expect(bboxContainsBBox([0, 0, 10, 10], [2, 2, 8, 8])).toBe(true);
    expect(bboxContainsBBox([0, 0, 10, 10], [2, 2, 18, 8])).toBe(false);
    expect(bboxIntersects([0, 0, 10, 10], [10, 10, 20, 20])).toBe(true);
    expect(bboxIntersects([0, 0, 10, 10], [11, 0, 20, 10])).toBe(false);
  });
});

describe('hit testing', () => {
  it('finds distances to segments and polylines', () => {
    expect(pointSegmentDistance([5, 5], [0, 0], [10, 0])).toBe(5);
    expect(pointSegmentDistance([-3, 4], [0, 0], [10, 0])).toBe(5);
    expect(pointSegmentDistance([1, 1], [0, 0], [0, 0])).toBeCloseTo(Math.SQRT2);
    expect(pointPolylineDistance([35, 20], L)).toBe(5);
    expect(pointPolylineDistance([0, 0], [])).toBe(Infinity);
    const hit = nearestOnPolyline([35, 20], L);
    expect(hit?.segmentIndex).toBe(1);
    expect(hit?.point).toEqual([30, 20]);
  });

  it('walks along a polyline', () => {
    expect(pointAlongPolyline(L, 0)?.point).toEqual([0, 0]);
    expect(pointAlongPolyline(L, 1)?.point).toEqual([30, 40]);
    const mid = polylineMidpoint(L);
    expect(mid?.point[0]).toBeCloseTo(30);
    expect(mid?.point[1]).toBeCloseTo(5);
    expect(mid?.angle).toBeCloseTo(90);
    expect(pointAlongPolyline([], 0.5)).toBeNull();
  });

  it('snaps to angle steps preserving length', () => {
    expect(snapToAngle([0, 0], [10, 1])).toEqual([10.04987562112089, 0]);
    const diag = snapToAngle([0, 0], [10, 9]);
    expect(diag[0]).toBeCloseTo(diag[1]);
    expect(snapToAngle([0, 0], [1, 10], 90)[0]).toBe(0);
    expect(snapToAngle([5, 5], [5, 5])).toEqual([5, 5]);
  });
});
