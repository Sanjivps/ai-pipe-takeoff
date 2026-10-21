import { afterEach, describe, expect, it, vi } from 'vitest';

import { screenToSheet } from '../lib/viewport';
import { ViewportController } from './viewportController';

const SHEET = { width: 1224, height: 792 };
const RECT = { left: 100, top: 50, width: 1000, height: 700 };

function setup() {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const c = new ViewportController();
  c.attach(svg);
  c.setSheet(SHEET);
  c.setContainer(RECT);
  return { c, svg };
}

/** Run queued animation frames. */
async function frames(n = 3) {
  for (let i = 0; i < n; i += 1) await new Promise((r) => requestAnimationFrame(() => r(null)));
}

afterEach(() => {
  vi.useRealTimers();
});

describe('ViewportController', () => {
  it('fits the sheet once the container is measured and writes the viewBox', async () => {
    const { c, svg } = setup();
    expect(c.ready).toBe(true);
    const fit = c.fitScale();
    expect(c.viewport.scale).toBeCloseTo(fit, 9);
    await frames();
    const [x, , w] = (svg.getAttribute('viewBox') ?? '').split(' ').map(Number);
    expect(w).toBeCloseTo(RECT.width / fit, 6);
    expect(x).toBeLessThan(0); // centered horizontally with padding
    expect(svg.style.getPropertyValue('--mk')).not.toBe('');
  });

  it('converts client coordinates using the canvas origin', () => {
    const { c } = setup();
    const p = c.clientToSheet(RECT.left + 500, RECT.top + 350);
    const expected = screenToSheet(c.viewport, [500, 350]);
    expect(p[0]).toBeCloseTo(expected[0], 9);
    expect(p[1]).toBeCloseTo(expected[1], 9);
    expect(c.pxToPts(10)).toBeCloseTo(10 / c.viewport.scale, 9);
  });

  it('zooms toward a point and clamps to the zoom limits', () => {
    const { c } = setup();
    const anchor: [number, number] = [300, 200];
    const before = screenToSheet(c.viewport, anchor);
    c.zoomAt(2, anchor);
    const after = screenToSheet(c.viewport, anchor);
    expect(after[0]).toBeCloseTo(before[0], 6);
    expect(after[1]).toBeCloseTo(before[1], 6);
    c.zoomAt(1e-6, anchor);
    expect(c.viewport.scale).toBeCloseTo(c.fitScale() / 4, 6);
  });

  it('compounds rapid zoom clicks from the animation target', () => {
    const { c } = setup();
    const start = c.viewport.scale;
    c.zoomBy(1.25);
    c.zoomBy(1.25);
    // Not animated yet in this tick; finishing jumps to the compounded target.
    c.zoomBy(1, false);
    expect(c.viewport.scale).toBeCloseTo(start * 1.25 * 1.25, 6);
  });

  it('keeps the sheet center fixed when the canvas is resized', () => {
    const { c } = setup();
    c.zoomAt(3, [400, 300]);
    const center = screenToSheet(c.viewport, [RECT.width / 2, RECT.height / 2]);
    c.setContainer({ ...RECT, width: 700 });
    const after = screenToSheet(c.viewport, [350, RECT.height / 2]);
    expect(after[0]).toBeCloseTo(center[0], 6);
    expect(after[1]).toBeCloseTo(center[1], 6);
  });

  it('moves the layer with a transform while panning, then commits the viewBox', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const { c, svg } = setup();
    await frames();
    const committed = svg.getAttribute('viewBox');
    c.panBy(40, 0);
    await frames();
    expect(svg.style.transform).toContain('translate(40px');
    expect(svg.getAttribute('viewBox')).toBe(committed);
    vi.advanceTimersByTime(500);
    expect(svg.style.transform).toBe('');
    expect(svg.getAttribute('viewBox')).not.toBe(committed);
  });

  it('notifies subscribers after applying', async () => {
    const { c } = setup();
    const listener = vi.fn();
    const unsubscribe = c.subscribe(listener);
    c.panBy(5, 5);
    await frames();
    expect(listener).toHaveBeenCalled();
    unsubscribe();
    c.dispose();
  });
});
