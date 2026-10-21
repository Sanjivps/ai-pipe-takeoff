/**
 * Pure helpers that shape a `Takeoff` for display: grouping lines Category -> System with
 * subtotals, per-line display text, the LF-by-system bar list and quantity formatting.
 *
 * The server already sorts lines (category, then system in `systems.py` order, then size);
 * grouping preserves that order and never re-sorts lines.
 */
import type { SheetOut, Takeoff, TakeoffCategory, TakeoffLine, TakeoffUnit } from '@/api/types';
import { sharedSheetNumbers, sheetLabel, type FileNames } from '@/features/projects/sheetModel';
import { EMPTY, formatNumber } from '@/lib/format';

/** Display order of categories; unknown categories (if the server adds any) follow. */
export const CATEGORY_ORDER: readonly TakeoffCategory[] = ['pipe', 'fitting', 'fixture', 'hanger'];

export const CATEGORY_LABELS: Record<TakeoffCategory, string> = {
  pipe: 'Pipe',
  fitting: 'Fittings',
  fixture: 'Fixtures',
  hanger: 'Hangers',
};

/** Label for a category code, tolerant of codes this build doesn't know. */
export function categoryLabel(category: string): string {
  return (CATEGORY_LABELS as Record<string, string>)[category] ?? category;
}

/** Sums over a set of lines. Money and sticks are `null` when no line carries them. */
export interface Subtotal {
  lineCount: number;
  /** Quantity before waste (LF for pipe, EA otherwise). */
  quantity: number;
  quantityWithWaste: number;
  sticks: number | null;
  extendedCost: number | null;
  /** The shared unit of all lines, or `null` when units are mixed / there are no lines. */
  unit: TakeoffUnit | null;
}

export interface SystemGroup {
  /** Stable key for React lists: the system code, or `'none'` for lines without a system. */
  key: string;
  system: string | null;
  systemName: string | null;
  lines: TakeoffLine[];
  subtotal: Subtotal;
}

export interface CategoryGroup {
  category: TakeoffCategory;
  label: string;
  /**
   * False when no line in the category has a system (fixtures): the table then lists the
   * lines directly, without system header and subtotal rows.
   */
  bySystem: boolean;
  systems: SystemGroup[];
  subtotal: Subtotal;
}

/** Round away float noise from summing many 2-decimal values. */
const round2 = (value: number) => Math.round(value * 100) / 100;

const finite = (value: number | null | undefined): value is number =>
  typeof value === 'number' && Number.isFinite(value);

/** Sum quantities, waste quantities, sticks and extended cost of `lines`. */
export function subtotal(lines: readonly TakeoffLine[]): Subtotal {
  let quantity = 0;
  let quantityWithWaste = 0;
  let sticks: number | null = null;
  let extendedCost: number | null = null;
  const units = new Set<TakeoffUnit>();

  for (const line of lines) {
    if (finite(line.quantity)) quantity += line.quantity;
    if (finite(line.quantity_with_waste)) quantityWithWaste += line.quantity_with_waste;
    if (finite(line.sticks)) sticks = (sticks ?? 0) + line.sticks;
    if (finite(line.extended_cost)) extendedCost = (extendedCost ?? 0) + line.extended_cost;
    units.add(line.unit);
  }

  return {
    lineCount: lines.length,
    quantity: round2(quantity),
    quantityWithWaste: round2(quantityWithWaste),
    sticks,
    extendedCost: extendedCost === null ? null : round2(extendedCost),
    unit: units.size === 1 ? ([...units][0] ?? null) : null,
  };
}

/**
 * Group lines Category -> System. Categories follow `CATEGORY_ORDER` (unknown ones after,
 * in order of appearance); systems and lines keep the server's order.
 */
export function groupTakeoffLines(lines: readonly TakeoffLine[]): CategoryGroup[] {
  const byCategory = new Map<TakeoffCategory, TakeoffLine[]>();
  for (const line of lines) {
    const bucket = byCategory.get(line.category);
    if (bucket) bucket.push(line);
    else byCategory.set(line.category, [line]);
  }

  const categories = [
    ...CATEGORY_ORDER.filter((c) => byCategory.has(c)),
    ...[...byCategory.keys()].filter((c) => !CATEGORY_ORDER.includes(c)),
  ];

  return categories.map((category) => {
    const categoryLines = byCategory.get(category) ?? [];
    const systems = new Map<string, SystemGroup>();
    for (const line of categoryLines) {
      const key = line.system ?? 'none';
      let group = systems.get(key);
      if (!group) {
        group = {
          key,
          system: line.system,
          systemName: line.system_name,
          lines: [],
          subtotal: subtotal([]),
        };
        systems.set(key, group);
      }
      group.lines.push(line);
    }
    const systemGroups = [...systems.values()].map((g) => ({ ...g, subtotal: subtotal(g.lines) }));
    return {
      category,
      label: categoryLabel(category),
      bySystem: categoryLines.some((l) => l.system !== null),
      systems: systemGroups,
      subtotal: subtotal(categoryLines),
    };
  });
}

/**
 * The line's description without what the table already shows elsewhere: the trailing
 * ` — <system name>` (shown as the group header) and a leading `(E) ` (shown as a badge).
 *
 *   '(E) 4" PVC DWV Sch 40 — Sanitary / Waste'  ->  '4" PVC DWV Sch 40'
 */
export function lineDescription(line: TakeoffLine): string {
  let text = line.description.trim();
  if (line.system_name) {
    for (const dash of [' — ', ' – ', ' - ']) {
      const suffix = `${dash}${line.system_name}`;
      if (text.endsWith(suffix)) {
        text = text.slice(0, -suffix.length).trimEnd();
        break;
      }
    }
  }
  if (line.existing) text = text.replace(/^\(E\)\s*/i, '');
  return text || line.description;
}

/** Size column text: `2"` or `2" x 1-1/2"` for reducing fittings. */
export function lineSize(line: TakeoffLine): string {
  if (!line.size_label) return EMPTY;
  return line.size2_label ? `${line.size_label} x ${line.size2_label}` : line.size_label;
}

/** Whether any pricing is present (unit cost columns are shown only then). */
export function isPriced(takeoff: Pick<Takeoff, 'lines' | 'summary'>): boolean {
  return (
    finite(takeoff.summary.total_cost) ||
    takeoff.lines.some((l) => finite(l.unit_cost) || finite(l.extended_cost))
  );
}

/** Format a quantity for its unit: LF with one decimal, EA as an integer. */
export function formatQty(value: number | null | undefined, unit: TakeoffUnit | null): string {
  if (!finite(value)) return EMPTY;
  return unit === 'LF'
    ? formatNumber(value, { digits: 1, minDigits: 1 })
    : formatNumber(value, { digits: unit === 'EA' ? 0 : 1 });
}

/** `1234.4` -> `1,234 LF` (whole feet, for headline figures). */
export function formatLF(value: number | null | undefined, digits = 0): string {
  if (!finite(value)) return EMPTY;
  return `${formatNumber(value, { digits, minDigits: digits })} LF`;
}

export interface SystemBar {
  code: string;
  feet: number;
  /** 0..1 relative to the largest system. */
  fraction: number;
}

/** `summary.by_system_ft` as bars, largest first; zero / invalid entries are dropped. */
export function systemBars(bySystemFt: Record<string, number>): SystemBar[] {
  const entries = Object.entries(bySystemFt).filter(
    (entry): entry is [string, number] => finite(entry[1]) && entry[1] > 0,
  );
  const max = Math.max(0, ...entries.map(([, ft]) => ft));
  return entries
    .map(([code, feet]) => ({ code, feet, fraction: max > 0 ? feet / max : 0 }))
    .sort((a, b) => b.feet - a.feet || a.code.localeCompare(b.code));
}

/** The takeoff's suffix for a sheet sharing its number: ` (Set B.pdf)`, ` (file 2)`, ` #2`. */
const COPY_SUFFIX = / (?:\((?:file \d+|[^()]+\.pdf)\)|#\d+)$/i;

/** A takeoff sheet label without the file that tells copies apart: `P1.0A (Set B.pdf)` -> `P1.0A`. */
export function baseSheetLabel(label: string): string {
  return label.replace(COPY_SUFFIX, '');
}

/**
 * Sheet numbers for a narrow column: copies of one sheet number (from different files) are
 * listed once, in order. The full labels go in a tooltip.
 */
export function compactSheetLabels(sheets: readonly string[]): string[] {
  return [...new Set(sheets.map(baseSheetLabel))];
}

/**
 * Compact list of contributing sheets: the first `max` numbers, plus how many are hidden.
 *   (['P1.0A','P1.0B','P2.0','P3.0'], 2) -> { text: 'P1.0A, P1.0B', hidden: 2 }
 */
export function summarizeSheets(
  sheets: readonly string[],
  max = 3,
): { text: string; hidden: number } {
  if (sheets.length === 0) return { text: EMPTY, hidden: 0 };
  const shown = sheets.slice(0, Math.max(1, max));
  return { text: shown.join(', '), hidden: sheets.length - shown.length };
}

/**
 * Quantity per contributing sheet, in the order of `line.sheets` (then any others).
 * Tolerates servers that don't send `by_sheet` yet.
 */
export function sheetBreakdown(line: Pick<TakeoffLine, 'sheets' | 'by_sheet'>): [string, number][] {
  const bySheet: Partial<Record<string, number>> | undefined = line.by_sheet;
  if (!bySheet) return [];
  const order = [...line.sheets, ...Object.keys(bySheet).filter((s) => !line.sheets.includes(s))];
  return order.flatMap((sheet) => {
    const qty = bySheet[sheet];
    return finite(qty) ? [[sheet, qty] as [string, number]] : [];
  });
}

/** Fixture tag to show next to the description, unless the description already has it. */
export function lineTag(line: Pick<TakeoffLine, 'tag' | 'description'>): string | null {
  const tag: string | null | undefined = line.tag;
  if (!tag?.trim()) return null;
  return line.description.toUpperCase().includes(tag.trim().toUpperCase()) ? null : tag.trim();
}

// ------------------------------------------------------------------ sheet labels in warnings

/**
 * The takeoff's label of each counted sheet (`backend/app/takeoff/compute.py` `sheet_labels`):
 * its number, plus the file name (or copy number) when two counted sheets share it. Maps
 * label -> sheet id, so warnings and sheet lists can link to the sheet.
 */
export function takeoffSheetIds(
  sheets: readonly SheetOut[],
  fileNames: FileNames,
): Map<string, string> {
  const shared = sharedSheetNumbers(sheets, fileNames);
  return new Map(sheets.map((s) => [sheetLabel(s) + (shared.get(s.id)?.suffix ?? ''), s.id]));
}

export type WarningPart = string | { label: string };

const LABEL_CHAR = /[A-Za-z0-9]/;

/**
 * Split a takeoff warning into text and the sheet labels it names, so the labels can link to
 * their sheet. Longer labels win (`P1.0A (Set B.pdf)` over `P1.0A`), and a label only matches
 * on its own (`P1` doesn't match inside `P1.0A`; a sentence's final period is fine).
 *
 *   ('P1.0A has no scale.', ['P1.0A'])  ->  [{ label: 'P1.0A' }, ' has no scale.']
 */
export function splitWarning(text: string, labels: Iterable<string>): WarningPart[] {
  const sorted = [...labels].filter(Boolean).sort((a, b) => b.length - a.length);
  if (sorted.length === 0) return [text];
  const parts: WarningPart[] = [];
  let plain = '';
  let i = 0;
  const standsAlone = (start: number, end: number) => {
    const before = text[start - 1];
    if (before !== undefined && (LABEL_CHAR.test(before) || before === '.' || before === '-'))
      return false;
    const after = text[end];
    if (after === undefined) return true;
    if (LABEL_CHAR.test(after)) return false;
    // "P1." ends a sentence; "P1.0A" / "P1-2" continue the number.
    if (after === '.' || after === '-') return !LABEL_CHAR.test(text[end + 1] ?? '');
    return true;
  };
  while (i < text.length) {
    const label = sorted.find((l) => text.startsWith(l, i) && standsAlone(i, i + l.length));
    if (label) {
      if (plain) parts.push(plain);
      plain = '';
      parts.push({ label });
      i += label.length;
    } else {
      plain += text[i];
      i += 1;
    }
  }
  if (plain) parts.push(plain);
  return parts;
}

/** Warnings about items the viewer still flags: their sheet links open its review list. */
export function isFlaggedItemsWarning(text: string): boolean {
  return /\bflagged for review\b/i.test(text);
}

/** Warnings about sheets not marked reviewed: the Sheets tab can list just those. */
export function isUnreviewedSheetsWarning(text: string): boolean {
  return /\bnot marked reviewed\b/i.test(text);
}

const REPEATED_SHEET =
  /^Sheet (.+?) is included (\d+) times(?: \(in (.+?)\))?, so its quantities are counted \2 times\. (.+)$/;

/**
 * The server warns once per sheet number that is included more than once. When a whole
 * revision sits next to the original that is one line per sheet, pushing everything else
 * below the fold; sheets repeated the same way (same count, same files) are merged into one
 * line. Warnings that don't match the server's wording are left as they are.
 *
 *   'Sheet P1.0A is included 2 times (in A.pdf, B.pdf), so its quantities are counted 2 times. …'
 *   'Sheet P1.0B is included 2 times (in A.pdf, B.pdf), so …'
 *     -> '2 sheets are included 2 times (P1.0A, P1.0B, in A.pdf, B.pdf), so their quantities
 *         are counted 2 times. Exclude the copies you don’t need on the Sheets tab.'
 */
export function mergeRepeatedSheetWarnings(warnings: readonly string[]): string[] {
  const parse = (w: string) => {
    const m = REPEATED_SHEET.exec(w);
    if (!m) return null;
    const [, label = '', times = '', files = ''] = m;
    return { label, times, files, key: `${times}|${files}` };
  };
  const labels = new Map<string, string[]>();
  for (const w of warnings) {
    const r = parse(w);
    if (r) labels.set(r.key, [...(labels.get(r.key) ?? []), r.label]);
  }
  const out: string[] = [];
  const done = new Set<string>();
  for (const w of warnings) {
    const r = parse(w);
    const group = r ? (labels.get(r.key) ?? []) : [];
    if (!r || group.length < 2) {
      out.push(w);
    } else if (!done.has(r.key)) {
      done.add(r.key);
      const where = r.files ? `, in ${r.files}` : '';
      out.push(
        `${group.length} sheets are included ${r.times} times (${group.join(', ')}${where}), so ` +
          `their quantities are counted ${r.times} times. Exclude the copies you don’t need on the Sheets tab.`,
      );
    }
  }
  return out;
}
