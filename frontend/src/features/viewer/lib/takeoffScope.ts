/**
 * The takeoff's counting rule on one sheet, for the review queue: the viewer's "Needs
 * review" count and N / Shift+N hold the flagged items the takeoff counts, the number on the
 * sheet card, in the takeoff and in the approval (backend `counts_for_review` in
 * `app/takeoff/compute.py`). Every status display uses the same rule (the model's
 * `countsForReview`): an item it leaves out reads "Reference only" or "Not counted", never
 * "Needs review", and gets no amber mark on the drawing.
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
  /**
   * Riser-diagram items the takeoff counts anyway (`SheetDetail.diagram_items`: the drop marks
   * behind a single-storey job's vertical pipe and the riser-only fittings).
   */
  diagramItems?: ReadonlySet<string>;
}

/** A single run longer than this (ft) is corrupt data (backend `_MAX_RUN_FT`). */
const MAX_RUN_FT = 100_000;

/**
 * Does the takeoff count this item, or would it once accepted (a symbol-detector suggestion
 * waits for that decision)? Only then is its review flag one of the sheet's items to review
 * (the card chip, the takeoff, the approval): the backend's `counts_for_review`. Left out:
 * auto items in riser, detail and reference-only views, existing work the project leaves
 * out, riser marks (their vertical pipe is derived) and pipe with no measured length. Kept:
 * the riser-diagram items the takeoff counts (`scope.diagramItems`).
 */
export function countsInTakeoff(entry: AnyItem, scope: TakeoffScope): boolean {
  const { item } = entry;
  if (entry.kind === 'fitting' && scope.diagramItems?.has(item.id)) return true;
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

/**
 * The scope of `sheet` (its views, the takeoff's reference rule, the existing-work setting and
 * the riser-diagram items the takeoff counts, `SheetDetail.diagram_items`).
 */
export function takeoffScope(
  views: readonly ViewOut[],
  reference: ReferenceRule | undefined,
  includeExisting: boolean,
  diagramItems: readonly string[] = [],
): TakeoffScope {
  const repeatViews = new Set<number>(reference ? reference.all.keys() : []);
  for (const v of views) if (v.kind === 'riser' || v.kind === 'detail') repeatViews.add(v.id);
  return { repeatViews, reference, includeExisting, diagramItems: new Set(diagramItems) };
}

/**
 * Why the takeoff leaves out an item that is not reference-only (`ReferenceNotice` covers
 * those), in one sentence; null when it counts or the reason is the reference rule.
 */
export function notCountedReason(entry: AnyItem, scope: TakeoffScope): string | null {
  if (countsInTakeoff(entry, scope)) return null;
  const { item } = entry;
  if (item.source !== 'manual' && item.view_id != null && scope.repeatViews.has(item.view_id))
    return scope.reference?.all.has(item.view_id)
      ? null
      : 'It is drawn in a riser diagram or detail, which repeat what the plans count.';
  if (entry.kind === 'fixture') return null;
  if (entry.item.existing && !scope.includeExisting)
    return 'Existing work is left out of the takeoff unless you include it.';
  if (entry.kind === 'fitting') return 'A riser mark: its vertical pipe is counted on its own.';
  return 'It has no measured length yet, so the takeoff can’t count it.';
}
