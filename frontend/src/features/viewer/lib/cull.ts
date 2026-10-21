/**
 * Viewport culling for the overlay.
 *
 * Big sheets carry 5,000-30,000 items. Every viewBox commit re-lays-out and repaints every
 * SVG node, so zooming stalled for hundreds of milliseconds. The overlay only needs the items
 * that can be on screen: the committed viewBox plus a margin. The SVG clips everything outside
 * its viewBox anyway (also while a pan/zoom moves the layer with a CSS transform), so culling
 * costs nothing visible.
 *
 * The cull box is a padded copy of the visible rect and changes only when the view leaves it
 * or zooms in well past it, so most commits don't re-render the layers at all.
 */
import type { BBox } from '@/api/types';

import type { HitIndex } from './hitTest';

/** Sheets with fewer items render everything: culling would only add churn. */
export const CULL_MIN_ITEMS = 1500;
/** Margin added on each side of the visible rect, as a fraction of its size. */
const MARGIN = 0.5;
/**
 * Re-cull after zooming in when the cull box is this many times the visible area (the padded
 * box starts at (1 + 2 * MARGIN)^2 = 4x, so this is about a 1.75x zoom-in).
 */
const MAX_AREA_RATIO = 12;

const area = (b: BBox) => Math.max(0, b[2] - b[0]) * Math.max(0, b[3] - b[1]);

const contains = (outer: BBox, inner: BBox) =>
  inner[0] >= outer[0] && inner[1] >= outer[1] && inner[2] <= outer[2] && inner[3] <= outer[3];

/** The visible rect padded by MARGIN on each side. */
export function padForCull(visible: BBox): BBox {
  const mx = (visible[2] - visible[0]) * MARGIN;
  const my = (visible[3] - visible[1]) * MARGIN;
  return [visible[0] - mx, visible[1] - my, visible[2] + mx, visible[3] + my];
}

/**
 * The cull box to use for `visible`, or `current` when it still fits (no re-render). Null
 * means "render everything": the padded view covers the whole sheet.
 */
export function nextCullBox(
  current: BBox | null,
  visible: BBox,
  sheet: { width: number; height: number },
): BBox | null {
  const sheetBox: BBox = [0, 0, sheet.width, sheet.height];
  // Whole sheet in view: nothing to cull.
  if (contains(visible, sheetBox)) return null;
  if (current && contains(current, visible) && area(current) <= MAX_AREA_RATIO * area(visible)) {
    return current;
  }
  const padded = padForCull(visible);
  return contains(padded, sheetBox) ? null : padded;
}

/** Items (pipe/fitting/fixture objects) with geometry inside `box`. */
export function itemsInView(index: HitIndex, box: BBox): Set<object> {
  const out = new Set<object>();
  index.grid.visit(box, (entry) => {
    out.add(
      entry.kind === 'pipe' ? entry.pipe : entry.kind === 'fitting' ? entry.fitting : entry.fixture,
    );
  });
  return out;
}

/** `items` limited to `inView` (original order kept: it is the paint order). */
export function cullList<T extends object>(
  items: readonly T[],
  inView: ReadonlySet<object> | null,
): readonly T[] {
  if (!inView) return items;
  return items.filter((item) => inView.has(item));
}
