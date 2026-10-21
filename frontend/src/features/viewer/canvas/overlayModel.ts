/** Pure helpers for the overlay layers (kept out of .tsx so Fast Refresh stays happy). */
import type { FittingOut, FixtureOut, ItemKind, PipeOut } from '@/api/types';
import { clamp } from '@/lib/geometry';

import type { AnyItem } from '../lib/items';
import { needsReview } from '../lib/review';

/** Screen stroke width for a pipe of a given nominal size (bigger pipe, heavier line). */
export function pipeStrokeWidth(sizeIn: number | null | undefined): number {
  if (sizeIn == null || !(sizeIn > 0)) return 1.75;
  return clamp(1.4 + Math.log2(1 + sizeIn) * 0.75, 1.4, 4.4);
}

/** Flagged items among the visible ones (memoize on the inputs). */
export function flaggedEntries(
  pipes: readonly PipeOut[],
  fittings: readonly FittingOut[],
  fixtures: readonly FixtureOut[],
  visible: (kind: ItemKind, system: string | null) => boolean,
): AnyItem[] {
  const out: AnyItem[] = [];
  for (const item of pipes) {
    const e: AnyItem = { kind: 'pipe', item };
    if (visible('pipe', item.system) && needsReview(e)) out.push(e);
  }
  for (const item of fittings) {
    const e: AnyItem = { kind: 'fitting', item };
    if (visible('fitting', item.system) && needsReview(e)) out.push(e);
  }
  for (const item of fixtures) {
    const e: AnyItem = { kind: 'fixture', item };
    if (visible('fixture', item.system) && needsReview(e)) out.push(e);
  }
  return out;
}
