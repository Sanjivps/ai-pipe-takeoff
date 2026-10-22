/**
 * The takeoff's counting rule on one sheet, for the review queue: the viewer's "Needs
 * review" count and N / Shift+N hold the flagged items the takeoff counts, the number on the
 * sheet card, in the takeoff and in the approval (backend `counts_for_review` in
 * `app/takeoff/compute.py`). Items it leaves out keep their mark on the drawing.
 */
import type { ViewOut } from '@/api/types';
import { itemReference, type ReferenceRule } from '@/lib/referenceViews';

import type { AnyItem } from './items';

/** What of this sheet the takeoff counts (backend `ReviewScope`). */
export interface TakeoffScope {
  /** Views whose auto items repeat what is counted elsewhere: riser, detail, reference-only. */
  repeatViews: ReadonlySet<number>;
  /** Fixtures-only reference views (the takeoff's reference rule). */
  reference?: ReferenceRule;
  /** The project includes existing ("(E)") work. */
  includeExisting: boolean;
}

/** A single run longer than this (ft) is corrupt data (backend `_MAX_RUN_FT`). */
const MAX_RUN_FT = 100_000;

/**
 * Does the takeoff count this item, or would it once accepted (a symbol-detector suggestion
 * waits for that decision)? Only then is its review flag one of the sheet's items to review
 * (the card chip, the takeoff, the approval): the backend's `counts_for_review`. Left out:
 * auto items in riser, detail and reference-only views, existing work the project leaves
 * out, riser marks (their vertical pipe is derived) and pipe with no measured length. They
 * keep their mark on the drawing.
 */
export function countsInTakeoff(entry: AnyItem, scope: TakeoffScope): boolean {
  const { item } = entry;
  const inRepeatView =
    item.source !== 'manual' && item.view_id != null && scope.repeatViews.has(item.view_id);
  if (entry.kind === 'fixture') {
    // A fixtures-only reference view repeats the fixtures (some tags, or all of them).
    return !inRepeatView && !itemReference(scope.reference, 'fixture', entry.item);
  }
  if (inRepeatView) return false;
  if (entry.item.existing && !scope.includeExisting) return false;
  if (entry.kind === 'fitting') return entry.item.type !== 'riser';
  const length = entry.item.length_ft;
  return length != null && Number.isFinite(length) && length > 0 && length <= MAX_RUN_FT;
}

/** The scope of `sheet` (its views, the takeoff's reference rule, the existing-work setting). */
export function takeoffScope(
  views: readonly ViewOut[],
  reference: ReferenceRule | undefined,
  includeExisting: boolean,
): TakeoffScope {
  const repeatViews = new Set<number>(reference ? reference.all.keys() : []);
  for (const v of views) if (v.kind === 'riser' || v.kind === 'detail') repeatViews.add(v.id);
  return { repeatViews, reference, includeExisting };
}
