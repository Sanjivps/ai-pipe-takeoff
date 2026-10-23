/**
 * Reference-only drawing views (`ViewOut.reference`): the takeoff's counting rule, mirrored
 * from the backend (`app/schemas_views.py` `reference_view_ids`).
 *
 * - `enlarged`: the area of a main plan drawn enlarged on another sheet. Its auto-detected
 *   items count on that sheet while it is in the takeoff; otherwise they count here.
 * - `matchline`: the strip of a plan beyond a matchline, drawn again on the sheet that
 *   continues the plan. Its items count there while that sheet is in the takeoff (`sheet`
 *   when the matchline names it, otherwise any other sheet with the same discipline letters).
 * - `duplicate`: a second plan of the same rooms on this sheet. `items: 'all'` repeats
 *   everything; `items: 'fixtures'` repeats only the fixtures (tags in `tags`, or all of them).
 *
 * Items placed by hand always count.
 */
import type { ItemKind, SheetOut, ViewOut, ViewReference } from '@/api/types';

/** 'P-1.1', 'p1.1 ', 'P1.1' -> 'P1.1' (same key as the backend). */
export function normalizeSheetNumber(n: string | null | undefined): string {
  return (n ?? '').toUpperCase().replace(/[\s\-_]+/g, '');
}

/** The letters a sheet number starts with ('P' of 'P1.0A'), as the backend. */
export function disciplineDesignator(n: string | null | undefined): string {
  return /^[A-Z]+/.exec(normalizeSheetNumber(n))?.[0] ?? '';
}

/** Short reason shown next to an item or a figure: "Shown for reference, counted on P1.1". */
export function referenceLabel(ref: ViewReference): string {
  if (ref.kind === 'enlarged' && ref.sheet) return `Shown for reference, counted on ${ref.sheet}`;
  if (ref.kind === 'matchline')
    return ref.sheet
      ? `Beyond the matchline, counted on ${ref.sheet}`
      : 'Beyond the matchline, counted on the sheet that continues the plan';
  return 'Shown for reference, counted once on the other plan of these rooms';
}

/** Where a reference view's items are counted, for "counted on …" sentences. */
export function referencePlace(ref: ViewReference): string {
  if ((ref.kind === 'enlarged' || ref.kind === 'matchline') && ref.sheet) return ref.sheet;
  if (ref.kind === 'matchline') return 'the sheet that continues the plan';
  return 'the other plan of these rooms';
}

export interface ReferenceRule {
  /** View id -> reference, for views whose auto items all repeat. */
  all: Map<number, ViewReference>;
  /** View id -> reference, for views whose auto fixtures repeat (pipe and fittings count). */
  fixtures: Map<number, ViewReference>;
}

/** The reference views of `sheet` whose rule applies, given the sheet numbers in the takeoff. */
export function referenceRule(
  sheet: Pick<SheetOut, 'sheet_number'> & { views?: readonly ViewOut[] | null },
  includedNumbers: Iterable<string | null | undefined>,
): ReferenceRule {
  const numbers = new Set<string>();
  for (const n of includedNumbers) if (n) numbers.add(normalizeSheetNumber(n));
  const own = normalizeSheetNumber(sheet.sheet_number);
  const rule: ReferenceRule = { all: new Map(), fixtures: new Map() };
  for (const v of sheet.views ?? []) {
    const ref = v.reference;
    if (!ref) continue;
    if (ref.kind === 'enlarged' || (ref.kind === 'matchline' && ref.sheet)) {
      const target = normalizeSheetNumber(ref.sheet);
      if (!target || target === own || !numbers.has(target)) continue; // counts here
    } else if (ref.kind === 'matchline') {
      const d = disciplineDesignator(own);
      const others = [...numbers].filter((n) => n !== own);
      if (!(d ? others.some((n) => disciplineDesignator(n) === d) : others.length > 0)) continue;
    } else if (ref.kind !== 'duplicate') continue;
    (ref.items === 'fixtures' ? rule.fixtures : rule.all).set(v.id, ref);
  }
  return rule;
}

/** Does a fixture tagged `tag` repeat in a fixtures-only view (backend `fixture_repeats`)? */
function fixtureRepeats(tags: readonly string[] | null | undefined, tag: string | null): boolean {
  if (tags == null || !tag) return true;
  const t = tag.toUpperCase();
  const set = new Set(tags.map((x) => x.toUpperCase()));
  return set.has(t) || set.has(t.split(/[-\s.]/, 1)[0] ?? t);
}

/**
 * The reference this item is shown for (it is counted elsewhere, not in this sheet's
 * takeoff), or null when it counts here.
 */
export function itemReference(
  rule: ReferenceRule | null | undefined,
  kind: ItemKind,
  item: { source: string; view_id: number | null; tag?: string | null },
): ViewReference | null {
  if (!rule || item.source === 'manual' || item.view_id == null) return null;
  const all = rule.all.get(item.view_id);
  if (all) return all;
  const dup = rule.fixtures.get(item.view_id);
  if (dup && kind === 'fixture' && fixtureRepeats(dup.tags, item.tag ?? null)) return dup;
  return null;
}

/** Sheet card: the distinct reasons auto pipe on this sheet is not counted here. */
export function referencePipeReasons(sheet: Pick<SheetOut, 'views'>): string[] {
  const out = new Set<string>();
  for (const v of sheet.views ?? []) {
    if (v.reference && v.reference.items === 'all') out.add(referenceLabel(v.reference));
    else if (v.kind === 'riser' || v.kind === 'detail')
      out.add('Riser diagrams and details repeat the plans; their pipe is not counted');
  }
  return [...out];
}
