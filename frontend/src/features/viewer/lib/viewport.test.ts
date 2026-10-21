import { describe, expect, it } from 'vitest';

import {
  clampPan,
  fitRect,
  fitSheet,
  frameRect,
  isRectVisible,
  lerpViewport,
  panBy,
  scaleLimits,
  screenToSheet,
  sheetToScreen,
  viewBoxFor,
  wheelZoomFactor,
  zoomAt,
  zoomPercent,
  zoomTo,
  type Viewport,
} from './viewport';

const close = (a: number, b: number, eps = 1e-6) => expect(Math.abs(a - b)).toBeLessThan(eps);

describe('screen <-> sheet transforms', () => {
  const v: Viewport = { scale: 2, tx: 100, ty: -50 };

  it('round-trips points', () => {
    const p: [number, number] = [123.5, 456.25];
    const back = screenToSheet(v, sheetToScreen(v, p));
    close(back[0], p[0]);
    close(back[1], p[1]);
  });

  it('maps with scale and translation', () => {
    expect(sheetToScreen(v, [10, 20])).toEqual([120, -10]);
    expect(screenToSheet(v, [120, -10])).toEqual([10, 20]);
  });

  it('derives the viewBox covering the container', () => {
    expect(viewBoxFor(v, { width: 800, height: 600 })).toEqual([-50, 25, 400, 300]);
  });

  it('never yields a zero-size viewBox', () => {
    const [, , w, h] = viewBoxFor(v, { width: 0, height: 0 });
    expect(w).toBeGreaterThan(0);
    expect(h).toBeGreaterThan(0);
  });
});

describe('fit', () => {
  it('fits and centers a landscape sheet in a container', () => {
    const v = fitSheet({ width: 1224, height: 792 }, { width: 1000, height: 800 }, 0);
    close(v.scale, 1000 / 1224);
    // Horizontally flush, vertically centered.
    close(v.tx, 0);
    close(v.ty, (800 - 792 * v.scale) / 2);
  });

  it('respects padding', () => {
    const v = fitRect([0, 0, 100, 100], { width: 300, height: 300 }, 50);
    close(v.scale, 2);
    expect(sheetToScreen(v, [0, 0])).toEqual([50, 50]);
  });

  it('handles degenerate rects and containers without NaN', () => {
    const v = fitRect([5, 5, 5, 5], { width: 0, height: 0 }, 24);
    expect(Number.isFinite(v.scale)).toBe(true);
    expect(Number.isFinite(v.tx)).toBe(true);
    expect(Number.isFinite(v.ty)).toBe(true);
  });
});

describe('zoom toward the cursor', () => {
  it('keeps the sheet point under the anchor fixed', () => {
    const v: Viewport = { scale: 1.3, tx: 40, ty: 17 };
    const anchor: [number, number] = [321, 222];
    const before = screenToSheet(v, anchor);
    const z = zoomAt(v, 1.8, anchor);
    close(z.scale, 1.3 * 1.8);
    const after = screenToSheet(z, anchor);
    close(after[0], before[0]);
    close(after[1], before[1]);
  });

  it('clamps to limits and keeps the anchor fixed at the clamp', () => {
    const v: Viewport = { scale: 1, tx: 0, ty: 0 };
    const z = zoomAt(v, 1000, [50, 50], { min: 0.5, max: 4 });
    expect(z.scale).toBe(4);
    close(screenToSheet(z, [50, 50])[0], 50);
  });

  it('returns the same object when nothing changes', () => {
    const v: Viewport = { scale: 4, tx: 0, ty: 0 };
    expect(zoomAt(v, 2, [0, 0], { min: 1, max: 4 })).toBe(v);
    expect(zoomAt(v, Number.NaN, [0, 0])).toBe(v);
    expect(zoomAt(v, -1, [0, 0])).toBe(v);
  });

  it('zoomTo sets an absolute scale', () => {
    const z = zoomTo({ scale: 0.5, tx: 10, ty: 10 }, 1, [100, 100]);
    expect(z.scale).toBe(1);
    expect(zoomPercent(z)).toBe(100);
  });

  it('derives zoom limits relative to fit', () => {
    const limits = scaleLimits(0.8);
    close(limits.min, 0.2);
    expect(limits.max).toBeGreaterThanOrEqual(limits.min);
  });

  it('maps wheel deltas to symmetric factors', () => {
    const inF = wheelZoomFactor(-40);
    const outF = wheelZoomFactor(40);
    expect(inF).toBeGreaterThan(1);
    expect(outF).toBeLessThan(1);
    close(inF * outF, 1);
    // Line-mode deltas are larger per notch but clamped.
    expect(wheelZoomFactor(-3, 1)).toBeGreaterThan(wheelZoomFactor(-3, 0));
    expect(wheelZoomFactor(-10_000)).toBe(wheelZoomFactor(-120));
  });
});

describe('pan', () => {
  it('pans by screen pixels', () => {
    expect(panBy({ scale: 2, tx: 1, ty: 2 }, 10, -5)).toEqual({ scale: 2, tx: 11, ty: -3 });
  });

  it('keeps part of the sheet on screen', () => {
    const sheet = { width: 1000, height: 500 };
    const container = { width: 800, height: 600 };
    const far = clampPan({ scale: 1, tx: 5000, ty: -5000 }, sheet, container, 64);
    expect(far.tx).toBe(800 - 64);
    expect(far.ty).toBe(64 - 500);
    const ok: Viewport = { scale: 1, tx: 0, ty: 0 };
    expect(clampPan(ok, sheet, container)).toBe(ok);
  });
});

describe('framing items', () => {
  const container = { width: 1000, height: 800 };

  it('centers on the item without changing zoom when it fits', () => {
    const v: Viewport = { scale: 2, tx: 0, ty: 0 };
    const f = frameRect(v, [100, 100, 120, 110], container, { padding: 50, maxScale: 8 });
    expect(f.scale).toBe(2);
    const c = sheetToScreen(f, [110, 105]);
    close(c[0], 500);
    close(c[1], 400);
  });

  it('zooms out for items larger than the view', () => {
    const v: Viewport = { scale: 4, tx: 0, ty: 0 };
    const f = frameRect(v, [0, 0, 1000, 100], container, { padding: 0 });
    close(f.scale, 1);
  });

  it('zooms in to the minimum context scale', () => {
    const v: Viewport = { scale: 0.5, tx: 0, ty: 0 };
    const f = frameRect(v, [0, 0, 10, 10], container, { minScale: 2, maxScale: 8 });
    expect(f.scale).toBe(2);
  });

  it('detects visibility', () => {
    const v: Viewport = { scale: 1, tx: 0, ty: 0 };
    expect(isRectVisible(v, [100, 100, 200, 200], container)).toBe(true);
    expect(isRectVisible(v, [900, 100, 1100, 200], container)).toBe(false);
  });

  it('interpolates in log space and hits both ends', () => {
    const a: Viewport = { scale: 1, tx: 0, ty: 0 };
    const b: Viewport = { scale: 4, tx: -300, ty: -200 };
    const start = lerpViewport(a, b, 0, container);
    const end = lerpViewport(a, b, 1, container);
    close(start.scale, 1);
    close(end.scale, 4);
    close(end.tx, b.tx);
    close(end.ty, b.ty);
    close(lerpViewport(a, b, 0.5, container).scale, 2);
  });
});
