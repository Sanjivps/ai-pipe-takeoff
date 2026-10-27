import { describe, expect, it } from 'vitest';

import { closeUpFor, closeUpPath, closeUpRect, CLOSE_UP_GRID_PT } from './closeUp';

const sheet = { width: 2592, height: 1728, image_dpi: 150 };

describe('closeUpFor', () => {
  it('asks for nothing while the sheet image is sharp enough', () => {
    expect(closeUpFor([0, 0, 2592, 1728], 0.5, 2, sheet)).toBeNull();
    expect(closeUpFor([0, 0, 1000, 800], 1.5, 1, sheet)).toBeNull(); // 108 dpi on screen
    expect(closeUpFor([0, 0, 1000, 800], 2.5, 1, sheet)).toBeNull(); // 180 dpi: within 1.25x
  });

  it('asks for the visible part, on the grid, at the first resolution that covers the screen', () => {
    // 900% on a 1440 x 900 CSS px canvas at DPR 2: 1296 dpi needed, 1200 is the finest.
    const visible: [number, number, number, number] = [1000, 500, 1160, 600];
    const c = closeUpFor(visible, 9, 2, sheet)!;
    expect(c.dpi).toBe(1200);
    expect(c.x % CLOSE_UP_GRID_PT).toBe(0);
    expect(c.y % CLOSE_UP_GRID_PT).toBe(0);
    expect(c.x).toBeLessThanOrEqual(1000);
    expect(c.x + c.w).toBeGreaterThanOrEqual(1160);
    // 300% at DPR 1: 216 dpi needed, so 300 dpi (200 would not cover the screen)
    expect(closeUpFor([0, 0, 480, 300], 3, 1, sheet)!.dpi).toBe(300);
  });

  it('stays inside the sheet and the pixel limit', () => {
    const c = closeUpFor([2500, 1650, 2700, 1800], 6, 2, sheet)!;
    expect(c.x + c.w).toBeLessThanOrEqual(2592);
    expect(c.y + c.h).toBeLessThanOrEqual(1728);
    // A huge window at a high zoom: a coarser close-up rather than none.
    const big = closeUpFor([0, 0, 1200, 800], 4, 2, sheet)!;
    expect(big.w * big.h * (big.dpi / 72) ** 2).toBeLessThanOrEqual(16_000_000);
    expect(big.dpi).toBeGreaterThan(150);
  });

  it('places the image on whole pixels and builds the request', () => {
    const c = { x: 18, y: 36, w: 72, h: 36, dpi: 600 };
    expect(closeUpRect(c)).toEqual({ x: 18, y: 36, w: 72, h: 36 });
    const edge = closeUpRect({ x: 2556, y: 0, w: 36.4, h: 18, dpi: 600 });
    expect(edge.w).toBeGreaterThanOrEqual(36.4);
    expect(edge.w - 36.4).toBeLessThan(72 / 600);
    expect(closeUpPath('s1', c)).toBe('/api/sheets/s1/image/region?x=18&y=36&w=72&h=36&dpi=600');
  });
});
