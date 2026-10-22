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

/**
 * Flagged items among the visible ones (memoize on the inputs): the ones the review queue
 * holds. An item the takeoff leaves out (`counts` false: reference only, a riser repeat,
 * excluded existing work) gets no amber mark, as its status reads "Reference only" or
 * "Not counted" everywhere else; the drawing shows it like any other item.
 */
export function flaggedEntries(
  pipes: readonly PipeOut[],
  fittings: readonly FittingOut[],
  fixtures: readonly FixtureOut[],
  visible: (kind: ItemKind, system: string | null) => boolean,
  counts: (entry: AnyItem) => boolean = () => true,
): AnyItem[] {
  const out: AnyItem[] = [];
  const add = (e: AnyItem, system: string | null) => {
    if (visible(e.kind, system) && needsReview(e) && counts(e)) out.push(e);
  };
  for (const item of pipes) add({ kind: 'pipe', item }, item.system);
  for (const item of fittings) add({ kind: 'fitting', item }, item.system);
  for (const item of fixtures) add({ kind: 'fixture', item }, item.system);
  return out;
}
