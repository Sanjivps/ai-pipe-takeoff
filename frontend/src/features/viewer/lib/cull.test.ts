import { describe, expect, it } from 'vitest';

import type { BBox } from '@/api/types';
import { makeFitting, makeFixture, makePipe } from '@/test/fixtures';

import { cullList, itemsInView, nextCullBox, padForCull } from './cull';
import { buildHitIndex } from './hitTest';

const SHEET = { width: 2592, height: 1728 };

describe('nextCullBox', () => {
  it('renders everything while the whole sheet is in view', () => {
    expect(nextCullBox(null, [-100, -50, 2700, 1800], SHEET)).toBeNull();
    // Zoomed in only a little: the padded box still covers the sheet.
    expect(nextCullBox(null, [200, 200, 2400, 1500], SHEET)).toBeNull();
  });

  it('pads the view when zoomed in, and keeps the box while the view stays inside it', () => {
    const view: BBox = [1000, 600, 1400, 900];
    const box = nextCullBox(null, view, SHEET);
    expect(box).toEqual(padForCull(view));
    expect(box).toEqual([800, 450, 1600, 1050]);
    // A small pan inside the margin: same box (same object, so React skips the re-render).
    expect(nextCullBox(box, [1100, 650, 1500, 950], SHEET)).toBe(box);
  });

  it('re-culls when the view leaves the box or zooms in well past it', () => {
    const box = nextCullBox(null, [1000, 600, 1400, 900], SHEET);
    expect(nextCullBox(box, [1500, 600, 1900, 900], SHEET)).toEqual([1300, 450, 2100, 1050]);
    // 2x zoom-in around the same center: the box is 16x the view, so it shrinks.
    const zoomed = nextCullBox(box, [1100, 675, 1300, 825], SHEET);
    expect(zoomed).toEqual([1000, 600, 1400, 900]);
    // Zooming back out to the whole sheet drops culling.
    expect(nextCullBox(zoomed, [0, 0, 2592, 1728], SHEET)).toBeNull();
  });
});

describe('itemsInView / cullList', () => {
  it('keeps items touching the box, in their original (paint) order', () => {
    const across = makePipe({
      id: 'across',
      points: [
        [0, 100],
        [2000, 100],
      ],
    });
    const far = makePipe({
      id: 'far',
      points: [
        [1800, 1500],
        [1900, 1500],
      ],
    });
    const near = makePipe({
      id: 'near',
      points: [
        [150, 150],
        [180, 150],
      ],
    });
    const fit = makeFitting({ id: 'f', x: 160, y: 120 });
    const farFit = makeFitting({ id: 'g', x: 2000, y: 1600 });
    const fix = makeFixture({ id: 'x', bbox: [190, 190, 230, 230] });
    const index = buildHitIndex({
      pipes: [across, far, near],
      fittings: [fit, farFit],
      fixtures: [fix],
    });
    const inView = itemsInView(index, [100, 50, 200, 200]);
    // The long pipe crosses the box although neither end is inside it.
    expect(cullList([across, far, near], inView).map((p) => p.id)).toEqual(['across', 'near']);
    expect(cullList([fit, farFit], inView).map((f) => f.id)).toEqual(['f']);
    expect(cullList([fix], inView)).toEqual([fix]);
    const all = [across, far];
    expect(cullList(all, null)).toBe(all);
  });
});
