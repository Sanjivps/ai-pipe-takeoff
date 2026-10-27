/**
 * Pure helpers that shape a `Takeoff` for display: grouping lines Category -> System with
 * subtotals, per-line display text, the LF-by-system bar list and quantity formatting.
 *
 * The server already sorts lines (category, then system in `systems.py` order, then size);
 * grouping preserves that order and never re-sorts lines.
 */
import type { SheetOut, Takeoff, TakeoffCategory, TakeoffLine, TakeoffUnit } from '@/api/types';
import { sharedSheetNumbers, sheetLabel, type FileNames } from '@/features/projects/sheetModel';
import { EMPTY, formatNumber, pluralize } from '@/lib/format';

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
  /**
   * Stable key for the group (collapse state, React lists): the category, or `'coupling'` for
   * the computed couplings, which are fittings listed apart.
   */
  key: string;
  category: TakeoffCategory;
  label: string;
  /** The group's footer: "Measured pipe", "Total fittings", "Total couplings", … */
  totalLabel: string;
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
 * A coupling worked out from pipe length and fitting ends (it carries its basis). The server
 * counts these in `summary.couplings`, not in `summary.fittings`; a hand-placed coupling (no
 * basis) stays a fitting. Same rule as the backend's takeoff summary.
 */
export function isComputedCoupling(line: Pick<TakeoffLine, 'category' | 'item_type' | 'basis'>) {
  return line.category === 'fitting' && line.item_type === 'coupling' && !!line.basis?.trim();
}

const COUPLING_KEY = 'coupling';
/** Valves, unions and other in-line components, and specialties (cleanouts, drains, arresters). */
export const VALVES_KEY = 'valves_specialties';

/** Words for a fixture line's sub-category, where it is not a plain fixture. */
export const SUBCATEGORY_LABELS: Record<string, string> = {
  equipment: 'Equipment',
  by_others: 'By others',
};

/** The group a line is listed in: computed couplings and valves & specialties apart. */
function groupKey(line: TakeoffLine): string {
  if (isComputedCoupling(line)) return COUPLING_KEY;
  if (line.group === VALVES_KEY) return VALVES_KEY;
  return line.category;
}

/** The footer of a category group: the glossary's "Measured pipe", else "Total <label>". */
function totalLabel(key: string, label: string): string {
  return key === 'pipe' ? 'Measured pipe' : `Total ${label.toLowerCase()}`;
}

/**
 * Group lines Category -> System. Categories follow `CATEGORY_ORDER` (unknown ones after,
 * in order of appearance); computed couplings get their own group right after Fittings, then
 * Valves & specialties (valves and in-line components from the fittings, specialties such as
 * cleanouts, drains and arresters from the fixtures: the server's `group`). The project's
 * Fittings and Fixtures figures count the valves and specialties too.
 * Systems and lines keep the server's order.
 */
export function groupTakeoffLines(lines: readonly TakeoffLine[]): CategoryGroup[] {
  const byKey = new Map<string, TakeoffLine[]>();
  for (const line of lines) {
    const key = groupKey(line);
    const bucket = byKey.get(key);
    if (bucket) bucket.push(line);
    else byKey.set(key, [line]);
  }

  const order: string[] = CATEGORY_ORDER.flatMap((c) =>
    c === 'fitting' ? [c, COUPLING_KEY, VALVES_KEY] : [c],
  );
  const keys = [
    ...order.filter((k) => byKey.has(k)),
    ...[...byKey.keys()].filter((k) => !order.includes(k)),
  ];

  return keys.map((key) => {
    const categoryLines = byKey.get(key) ?? [];
    const category = categoryLines[0]!.category;
    const label =
      key === COUPLING_KEY
        ? 'Couplings'
        : key === VALVES_KEY
          ? 'Valves & specialties'
          : categoryLabel(category);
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
      key,
      category,
      label,
      totalLabel: totalLabel(key, label),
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
  // A branch size with an unknown run size: '— x 2"'.
  if (!line.size_label) return line.size2_label ? `${EMPTY} x ${line.size2_label}` : EMPTY;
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
  // The server's wording, and the same sentence after `plainWarning`.
  return /\bflagged for review\b|\bstill needs? review\b/i.test(text);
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
 *         are counted 2 times. Turn off In takeoff on the copies you don’t need on the Sheets tab.'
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
          `their quantities are counted ${r.times} times. Turn off In takeoff on the copies you don’t need on the Sheets tab.`,
      );
    }
  }
  return out;
}

// ------------------------------------------------------------------ item names and basis

const capitalize = (text: string) => (text ? text[0]!.toUpperCase() + text.slice(1) : text);

/**
 * What the line is, without what other columns already show (size, material, system):
 *
 *   pipe  '2" Cast Iron No-Hub (CISPI 301)'                      -> 'Pipe'
 *   riser '2" Cast Iron No-Hub (CISPI 301) — Vent, vertical'     -> 'Vertical pipe (risers)'
 *   fitting '4" x 2" Tee'                                         -> 'Tee'
 *   coupling '2" Coupling (No-hub cast iron)'                     -> 'Coupling'
 *   hanger '2" Pipe hanger / support'                             -> 'Pipe hanger / support'
 *
 * A pipe line without a material keeps its description (the material column would be empty).
 */
export function lineItemName(line: TakeoffLine): string {
  const text = lineDescription(line);
  if (line.category === 'pipe') {
    if (line.item_type === 'riser') return 'Vertical pipe (risers)';
    if (!line.material) return text;
    return line.size_label ? 'Pipe' : 'Pipe, no size';
  }
  let name = text;
  const sizes = [
    line.size_label && line.size2_label ? `${line.size_label} x ${line.size2_label}` : null,
    // an older takeoff put a lone branch size first: '2" Tee' with no run size
    line.size_label ?? line.size2_label,
  ].filter((s): s is string => Boolean(s));
  for (const size of sizes) {
    if (name.startsWith(`${size} `)) {
      name = name.slice(size.length).trimStart();
      break;
    }
  }
  if (line.item_type === 'coupling') name = name.replace(/\s*\([^()]*(?:\([^()]*\)[^()]*)*\)$/, '');
  return capitalize(name.trim()) || text;
}

/** A server length (`128.47`, `1,234.50`) at the table's 1 decimal. */
const basisFeet = (text: string) =>
  formatNumber(Number(text.replace(/,/g, '')), { digits: 1, minDigits: 1 });

/**
 * How a derived quantity was worked out, in words: the server writes `ceil(a / b)` with
 * 2-decimal lengths and the full rule name. Lengths are shown at 1 decimal like the rest of
 * the table, an all-vertical length drops its "0.00 plan" part and the rule loses its
 * parenthetical (the Material column already says what it covers):
 *
 *   'ceil(128.47 LF / 20 ft) = 7 sticks (Plastic (PVC / CPVC / ABS) rule)'
 *     -> '128.5 LF ÷ 20 ft, rounded up = 7 sticks (plastic rule)'
 *   'ceil(14.00 LF (0.00 plan + 14.00 vertical) / 10 ft) = 2 sticks + 6 fitting ends (…)'
 *     -> '14.0 LF vertical ÷ 10 ft, rounded up = 2 sticks + 6 fitting ends (…)'
 */
export function basisText(basis: string | null | undefined): string | null {
  if (!basis?.trim()) return null;
  return basis
    .replace(/ceil\((.+) \/ ([^()]+)\)(?= =)/g, '$1 ÷ $2, rounded up')
    .replace(/\b(\d[\d,]*\.\d+)(?= (?:LF|plan|vertical)\b)/g, (n: string) => basisFeet(n))
    .replace(/ \(0\.0 plan \+ [\d.,]+ vertical\)/g, ' vertical')
    .replace(/ \+ 0 (?:for )?fitting ends\b/g, '')
    .replace(/\(([^()]*(?:\([^()]*\)[^()]*)*) rule\)$/, (_, name: string) => {
      const short = name.replace(/\s*\([^()]*\)/g, '').trim();
      // "Plastic" -> "plastic"; an acronym or a name like "ACME steel" keeps its case.
      const lead = /^[A-Z][a-z]/.test(short) ? short[0]!.toLowerCase() + short.slice(1) : short;
      return `(${lead} rule)`;
    });
}

/**
 * The one-line summary under a coupling line, read from its basis (the full derivation goes
 * in a tooltip), in one shape: '13 for 249.4 LF of pipe (1 per 20 LF)', '3 for 25.0 LF of
 * pipe (1 per 10 LF) + 2 for fitting ends', '3 for 28.0 LF of vertical pipe (1 per 10 LF)',
 * '6 for fitting ends'. Couplings are counted on the pipe before waste, so the summary never
 * says "sticks": the Sticks column (sticks to order, with waste) can differ.
 * Null when the line is not a coupling or the basis has an unexpected shape.
 */
export function basisSummary(line: Pick<TakeoffLine, 'item_type' | 'basis'>): string | null {
  if (line.item_type !== 'coupling' || !line.basis?.trim()) return null;
  const basis = line.basis;
  const count = (text: string | undefined) => (text ? Number(text.replace(/,/g, '')) : null);
  // Current server: '3 for 25.00 LF of pipe at 1 per 10 LF, rounded up + 2 for fitting ends (…)'
  // (an earlier one wrote '… at 1 per 10 ft …'); an older one 'ceil(25.00 LF / 10 ft) = 3
  // sticks + 2 fitting ends (…)'.
  const current = /^([\d,]+) for ([\d.,]+) LF\b/.exec(basis);
  const older = /^ceil\(([\d.,]+) LF\b.*\) = ([\d,]+) sticks?\b/.exec(basis);
  const forLength = count(current?.[1] ?? older?.[2]);
  const feet = current?.[2] ?? older?.[1];
  const vertical =
    /^[\d,]+ for [\d.,]+ LF of vertical pipe\b/.test(basis) ||
    /^ceil\([\d.,]+ LF \(0\.00 plan \+/.test(basis);
  const stickFt = (/\bat 1 per ([\d.]+) (?:LF|ft)\b/.exec(basis) ??
    /\/ ([\d.]+) ft\)/.exec(basis))?.[1];
  const ends = count(/(?:^|\+ )([\d,]+) (?:for )?(?:a )?fitting ends?\b/.exec(basis)?.[1]);
  const parts: string[] = [];
  if (forLength !== null && forLength > 0) {
    if (!stickFt || !feet) return null;
    const pipe = vertical ? 'vertical pipe' : 'pipe';
    parts.push(
      `${formatNumber(forLength, { digits: 0 })} for ${basisFeet(feet)} LF of ${pipe} (1 per ${stickFt} LF)`,
    );
  }
  if (ends !== null && ends > 0) {
    parts.push(
      `${formatNumber(ends, { digits: 0 })} for ${ends === 1 ? 'a fitting end' : 'fitting ends'}`,
    );
  }
  return parts.length > 0 ? parts.join(' + ') : null;
}

// ------------------------------------------------------------------ pipe breakdown

export interface PipeBreakdown {
  /** New pipe measured on the plans. */
  plan: number;
  /** Vertical riser pipe worked out from riser marks and floor elevations. */
  vertical: number;
  /** Existing pipe, when the takeoff includes it. */
  existing: number;
  /** Everything counted (the takeoff's measured total). */
  measured: number;
  withWaste: number;
  /** Waste factor of the pipe lines (they share one). */
  wastePct: number;
}

/** How the measured pipe total is made up, from the takeoff's pipe lines. */
export function pipeBreakdown(takeoff: Pick<Takeoff, 'lines' | 'summary'>): PipeBreakdown {
  let vertical = 0;
  let existing = 0;
  for (const line of takeoff.lines) {
    if (line.category !== 'pipe' || !finite(line.quantity)) continue;
    if (line.existing) existing += line.quantity;
    else if (line.item_type === 'riser') vertical += line.quantity;
  }
  const measured = takeoff.summary.total_pipe_ft;
  return {
    plan: round2(Math.max(0, measured - vertical - existing)),
    vertical: round2(vertical),
    existing: round2(existing),
    measured,
    withWaste: takeoff.summary.total_pipe_ft_with_waste,
    wastePct: takeoff.lines.find((l) => l.category === 'pipe')?.waste_pct ?? 0,
  };
}

// ------------------------------------------------------------------ warnings by kind

export type WarningKind = 'repeated' | 'flagged' | 'unreviewed' | 'scale' | 'fix' | 'not_counted';

export interface WarningGroup {
  kind: WarningKind;
  /** Short summary with the count: "30 items need review". */
  title: string;
  /** `warning` needs action before export; `info` explains what isn't counted. */
  tone: 'warning' | 'info';
  warnings: string[];
}

const KIND_ORDER: readonly WarningKind[] = [
  'repeated',
  'flagged',
  'unreviewed',
  'scale',
  'fix',
  'not_counted',
];

export function warningKind(text: string): WarningKind {
  if (isFlaggedItemsWarning(text)) return 'flagged';
  if (isUnreviewedSheetsWarning(text)) return 'unreviewed';
  if (/\bis included \d+ times\b|\bare included \d+ times\b/.test(text)) return 'repeated';
  if (
    /reference-only|^Existing|\bexisting .*\bnot included\b|not counted because|counted there, not here/i.test(
      text,
    )
  )
    return 'not_counted';
  if (/\bno scale\b|scanned sheet|lengths (?:here )?are provisional/i.test(text)) return 'scale';
  return 'fix';
}

const leadingCount = (warnings: readonly string[]) => {
  const n = /^(\d[\d,]*)\b/.exec(warnings[0] ?? '')?.[1];
  return n ? Number(n.replace(/,/g, '')) : null;
};

const plural = (n: number, one: string, many: string) => pluralize(n, one, many);

function groupTitle(kind: WarningKind, warnings: readonly string[]): string {
  const n = leadingCount(warnings);
  switch (kind) {
    case 'flagged':
      return n !== null
        ? `${plural(n, 'item', 'items')} ${n === 1 ? 'needs' : 'need'} review`
        : 'Items that need review';
    case 'unreviewed':
      return n !== null ? `${plural(n, 'sheet', 'sheets')} not reviewed` : 'Sheets not reviewed';
    case 'repeated':
      return 'Sheets counted more than once';
    case 'scale':
      return warnings.length === 1 ? 'A sheet needs its scale' : 'Sheets need their scale';
    case 'fix':
      return warnings.length === 1 ? fixTitle(warnings[0]!, n) : 'Check these on the drawings';
    case 'not_counted':
      return 'Not counted in this takeoff';
  }
}

/**
 * What a single "to check" warning is about, as a short title, with the count when the
 * sentence leads with one: "1 pipe with no size", "3 pipes with no system".
 */
function fixTitle(text: string, n: number | null): string {
  const pipes = (what: string) =>
    n !== null && /^\d[\d,]* pipes?\b/.test(text)
      ? `${plural(n, 'pipe', 'pipes')} with ${what}`
      : `Pipe with ${what}`;
  if (/has no size|have no size/.test(text)) return pipes('no size');
  if (/not-to-scale/.test(text)) return 'Pipe with no length';
  if (/has no system|have no system/.test(text)) return pipes('no system');
  if (/does not match|do not match/.test(text)) return 'Fittings that don’t match their pipe';
  if (/no longer on any pipe/.test(text)) return 'Fittings off their pipe';
  if (/coupling rule/i.test(text)) return 'Material without a coupling rule';
  if (/left out because/.test(text)) return 'Items left out';
  if (/could not be worked out/.test(text)) return 'Vertical pipe couldn’t be worked out';
  return 'Check this on the drawing';
}

/**
 * A server warning in the app's words: "Existing" for "Existing (E)" (the drawing's "(E)" is
 * not UI vocabulary) and "3 items still need review" for "3 items are still flagged for review"
 * (the glossary says "needs review"). Classify the raw text first (`warningKind`).
 */
export function plainWarning(text: string): string {
  return text
    .replace(/\bExisting \(E\) /g, 'Existing ')
    .replace(
      /\b(\d[\d,]*) (items?) (is|are) still flagged for review\b/g,
      (_, n: string, noun: string, verb: string) =>
        `${n} ${noun} still ${verb === 'is' ? 'needs' : 'need'} review`,
    );
}

/**
 * The takeoff's warnings grouped by what to do about them, most important first: sheets
 * counted twice, items that need review, sheets not reviewed, missing scales, items to check, then
 * what isn't counted (reference-only areas, existing work). Repeated-sheet warnings are
 * merged first (`mergeRepeatedSheetWarnings`).
 */
export function groupWarnings(warnings: readonly string[]): WarningGroup[] {
  const by = new Map<WarningKind, string[]>();
  for (const w of mergeRepeatedSheetWarnings(warnings)) {
    const kind = warningKind(w);
    by.set(kind, [...(by.get(kind) ?? []), plainWarning(w)]);
  }
  return KIND_ORDER.filter((k) => by.has(k)).map((kind) => {
    const list = by.get(kind)!;
    return {
      kind,
      title: groupTitle(kind, list),
      tone: kind === 'not_counted' ? 'info' : 'warning',
      warnings: list,
    };
  });
}

/**
 * "30 items that need review and 3 sheets not reviewed": open review work in one line (approve
 * dialog).
 */
export function openReviewSummary(warnings: readonly string[]): string | null {
  const parts: string[] = [];
  const flagged = warnings.filter(isFlaggedItemsWarning);
  const unreviewed = warnings.filter(isUnreviewedSheetsWarning);
  const f = leadingCount(flagged);
  const u = leadingCount(unreviewed);
  if (flagged.length)
    parts.push(
      f !== null
        ? plural(f, 'item that needs review', 'items that need review')
        : 'items that need review',
    );
  if (unreviewed.length)
    parts.push(
      u !== null ? plural(u, 'sheet not reviewed', 'sheets not reviewed') : 'sheets not reviewed',
    );
  return parts.length ? parts.join(' and ') : null;
}
