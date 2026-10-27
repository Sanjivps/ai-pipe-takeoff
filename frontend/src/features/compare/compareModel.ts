/** Pure helpers for the Compare tab: statuses, filters, grouping, column mapping, tolerances. */
import type { BadgeTone } from '@/components/ui';
import { EMPTY, formatInteger, formatNumber, pluralize } from '@/lib/format';

import type {
  BenchmarkSettings,
  ColumnRole,
  CompareCategory,
  Comparison,
  ComparisonRow,
  RowStatus,
  WorksheetMapping,
} from './types';

// ------------------------------------------------------------------ statuses

export const STATUS_ORDER: readonly RowStatus[] = ['match', 'over', 'under', 'missing', 'extra'];

export const STATUS_META: Record<RowStatus, { label: string; tone: BadgeTone; hint: string }> = {
  match: { label: 'Match', tone: 'success', hint: 'Within tolerance' },
  over: { label: 'Over', tone: 'warning', hint: 'The takeoff has more than the manual takeoff' },
  under: { label: 'Under', tone: 'warning', hint: 'The takeoff has less than the manual takeoff' },
  missing: {
    label: 'Only in manual',
    tone: 'warning',
    hint: 'Only in the manual takeoff: not found on the drawings, or found with a different size or system',
  },
  extra: {
    label: 'Only in takeoff',
    tone: 'warning',
    hint: 'Only in the takeoff. Check it on the drawing: it may be a detection error, or the manual takeoff missed it.',
  },
};

/**
 * Text style for a difference figure: ink when outside tolerance, muted within it. The status
 * badge carries the colour (one rule for the summary tiles, Pipe by system and the table).
 */
export function differenceTone(status: RowStatus): string {
  return status === 'match' ? 'text-ink-subtle' : 'font-medium text-ink';
}

export type StatusFilter = 'all' | 'differences' | 'missing' | 'extra';

export const STATUS_FILTERS: { value: StatusFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'differences', label: 'Differences' },
  { value: 'missing', label: 'Only in manual' },
  { value: 'extra', label: 'Only in takeoff' },
];

export type CategoryFilter = 'all' | CompareCategory;

export const CATEGORY_LABELS: Record<CompareCategory, string> = {
  pipe: 'Pipe',
  fitting: 'Fittings',
  valve: 'Valves',
  fixture: 'Fixtures',
};
const CATEGORY_ORDER: readonly CompareCategory[] = ['pipe', 'fitting', 'valve', 'fixture'];

export function matchesStatus(status: RowStatus, filter: StatusFilter): boolean {
  switch (filter) {
    case 'all':
      return true;
    case 'differences':
      return status !== 'match';
    default:
      return status === filter;
  }
}

export function statusCount(rows: readonly ComparisonRow[], filter: StatusFilter): number {
  return rows.filter((r) => matchesStatus(r.status, filter)).length;
}

export interface RowFilters {
  status: StatusFilter;
  category: CategoryFilter;
  query: string;
}

/** Rows passing the filters; the search matches the label, system, sheets and manual text. */
export function filterRows(rows: readonly ComparisonRow[], f: RowFilters): ComparisonRow[] {
  const q = f.query.trim().toLowerCase();
  return rows.filter((r) => {
    if (!matchesStatus(r.status, f.status)) return false;
    if (f.category !== 'all' && r.category !== f.category) return false;
    if (!q) return true;
    const hay = [
      r.label,
      r.system_name ?? '',
      r.item_name ?? '',
      ...r.our_sheets,
      ...r.manual_refs.map((m) => m.text),
    ]
      .join(' ')
      .toLowerCase();
    return hay.includes(q);
  });
}

// ------------------------------------------------------------------ grouping

export interface RowGroup {
  key: string;
  category: CompareCategory;
  /** System code (pipe / fittings / valves keyed by system), else null. */
  system: string | null;
  title: string;
  rows: ComparisonRow[];
  unit: 'LF' | 'EA';
  ours: number;
  theirs: number;
}

export interface CategorySection {
  category: CompareCategory;
  label: string;
  groups: RowGroup[];
}

/** Category sections, each split by system (fixtures and cross-system rows in one group). */
export function groupRows(
  rows: readonly ComparisonRow[],
  systemName: (code: string | null) => string,
): CategorySection[] {
  const sections: CategorySection[] = [];
  for (const category of CATEGORY_ORDER) {
    const inCat = rows.filter((r) => r.category === category);
    if (inCat.length === 0) continue;
    const groups = new Map<string, RowGroup>();
    for (const row of inCat) {
      const system = category === 'fixture' ? null : row.system;
      const key = `${category}|${system ?? '*'}`;
      let g = groups.get(key);
      if (!g) {
        g = {
          key,
          category,
          system,
          title:
            category === 'fixture'
              ? 'Fixtures and equipment'
              : system
                ? (row.system_name ?? systemName(system))
                : 'All systems',
          rows: [],
          unit: row.unit,
          ours: 0,
          theirs: 0,
        };
        groups.set(key, g);
      }
      g.rows.push(row);
      g.ours += row.ours;
      g.theirs += row.theirs;
    }
    sections.push({ category, label: CATEGORY_LABELS[category], groups: [...groups.values()] });
  }
  return sections;
}

// ------------------------------------------------------------------ numbers

export function formatAmount(value: number, unit: 'LF' | 'EA'): string {
  return formatNumber(value, unit === 'LF' ? { digits: 1, minDigits: 1 } : { digits: 0 });
}

/** `+12.5`, `−3`, `0` (difference = takeoff − manual). */
export function formatDifference(value: number, unit: 'LF' | 'EA'): string {
  const small = unit === 'LF' ? 0.05 : 0.5;
  if (Math.abs(value) < small) return '0';
  const text = formatAmount(Math.abs(value), unit);
  return value > 0 ? `+${text}` : `−${text}`;
}

/** Below this manual count, an EA difference reads as a count ("+11 EA"), not a percentage. */
const SMALL_COUNT = 20;

/**
 * A summary total's difference: the percentage, except for small counts, where "+1,100.0%"
 * (12 vs 1) reads like an alarm and says less than "+11 EA".
 */
export function totalDifferenceText(total: {
  unit: 'LF' | 'EA';
  theirs: number;
  difference: number;
  difference_pct: number | null;
}): string {
  if (total.unit === 'EA' && total.theirs < SMALL_COUNT) {
    const diff = formatDifference(total.difference, 'EA');
    return diff === '0' ? '0 EA' : `${diff} EA`;
  }
  return formatPct(total.difference_pct);
}

export function formatPct(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return EMPTY;
  // Always one decimal, so the figures line up down a column ("+100.0%", "−17.9%", "0.0%").
  if (Math.abs(value) < 0.05) return '0.0%';
  return `${value > 0 ? '+' : '−'}${formatNumber(Math.abs(value), { digits: 1, minDigits: 1 })}%`;
}

/** Where a row's numbers come from: the takeoff's sheets and the manual takeoff's rows. */
export function sourcesText(row: ComparisonRow): string {
  const ours = row.our_sheets.length ? row.our_sheets.join(', ') : null;
  const manual = row.manual_refs.length
    ? `rows ${row.manual_refs
        .slice(0, 4)
        .map((m) => m.row)
        .join(', ')}${row.manual_refs.length > 4 ? ` +${row.manual_refs.length - 4}` : ''}`
    : null;
  return [ours, manual].filter(Boolean).join(' · ') || EMPTY;
}

// ------------------------------------------------------------------ mapping

export const ROLE_LABELS: Record<ColumnRole, string> = {
  description: 'Description',
  size: 'Size',
  system: 'System / service',
  material: 'Material',
  quantity: 'Quantity',
  length: 'Length (LF)',
  count: 'Count (EA)',
  unit: 'Unit',
  category: 'Category / section',
  sheet: 'Sheet',
  tag: 'Tag',
  notes: 'Notes',
};

export const ROLE_ORDER: readonly ColumnRole[] = [
  'description',
  'size',
  'system',
  'material',
  'quantity',
  'length',
  'count',
  'unit',
  'category',
  'sheet',
  'tag',
  'notes',
];

const QTY_ROLES: readonly ColumnRole[] = ['quantity', 'length', 'count'];

/** `0` -> `A`, `25` -> `Z`, `26` -> `AA`. */
export function columnLetter(index: number): string {
  let n = index + 1;
  let out = '';
  while (n > 0) {
    const rem = (n - 1) % 26;
    out = String.fromCharCode(65 + rem) + out;
    n = Math.floor((n - 1) / 26);
  }
  return out;
}

/** Column index -> role. */
export function rolesByColumn(mapping: WorksheetMapping): Map<number, ColumnRole> {
  const out = new Map<number, ColumnRole>();
  for (const role of ROLE_ORDER) {
    const col = mapping.columns[role];
    if (col !== undefined && !out.has(col)) out.set(col, role);
  }
  return out;
}

/** Give column `col` the role (or none); a role belongs to one column only. */
export function setColumnRole(
  mapping: WorksheetMapping,
  col: number,
  role: ColumnRole | null,
): WorksheetMapping {
  const columns: Partial<Record<ColumnRole, number>> = {};
  for (const r of ROLE_ORDER) {
    const c = mapping.columns[r];
    if (c === undefined || c === col || r === role) continue;
    columns[r] = c;
  }
  if (role) columns[role] = col;
  return { ...mapping, columns };
}

/** What is missing for a worksheet to be read (a sentence), or null when it can be read. */
export function mappingProblem(mapping: WorksheetMapping): string | null {
  if (!mapping.included) return null;
  if (!QTY_ROLES.some((r) => mapping.columns[r] !== undefined)) {
    return 'Choose the column with the quantities (Quantity, Length or Count).';
  }
  if (mapping.columns.description === undefined) {
    return 'Choose the column with the item descriptions.';
  }
  return null;
}

// ------------------------------------------------------------------ tolerances

export interface ToleranceForm {
  pipePct: number;
  pipeLf: number;
  countPct: number;
  /** 'auto' follows the manual takeoff (on when it lists existing work). */
  existing: 'auto' | 'on' | 'off';
}

export function toleranceForm(s: BenchmarkSettings): ToleranceForm {
  return {
    pipePct: s.pipe_tolerance_pct,
    pipeLf: s.pipe_tolerance_lf,
    countPct: s.fitting_tolerance_pct,
    existing: s.include_existing === null ? 'auto' : s.include_existing ? 'on' : 'off',
  };
}

export function applyToleranceForm(s: BenchmarkSettings, f: ToleranceForm): BenchmarkSettings {
  return {
    ...s,
    pipe_tolerance_pct: f.pipePct,
    pipe_tolerance_lf: f.pipeLf,
    fitting_tolerance_pct: f.countPct,
    valve_tolerance_pct: f.countPct,
    fixture_tolerance_pct: f.countPct,
    include_existing: f.existing === 'auto' ? null : f.existing === 'on',
  };
}

export function toleranceSummary(s: BenchmarkSettings): string {
  const pipe = `Pipe ±${formatNumber(s.pipe_tolerance_pct)}%${
    s.pipe_tolerance_lf > 0 ? ` (or ±${formatNumber(s.pipe_tolerance_lf)} LF)` : ''
  }`;
  const counts =
    s.fitting_tolerance_pct === 0 && s.valve_tolerance_pct === 0 && s.fixture_tolerance_pct === 0
      ? 'counts exact'
      : `counts ±${formatNumber(s.fitting_tolerance_pct)}%`;
  return `${pipe}, ${counts}`;
}

// ------------------------------------------------------------------ reasons

/** Short names for the reasons lines are not compared (stats keys). */
export const REASON_LABELS: Record<string, string> = {
  subtotal: 'Subtotal rows',
  no_quantity: 'No quantity',
  formula: 'Formulas without a saved value',
  zero: 'Zero quantity',
  negative: 'Negative quantity',
  lump_sum: 'Lump sum',
  pipe_in_pieces: 'Pipe in pieces (EA)',
  count_in_lf: 'Counted items in LF',
  unknown_fitting: 'Fitting type not recognized',
  unknown_fixture: 'Fixture type not recognized',
  not_recognized: 'Not recognized',
  existing: 'Existing work',
  insulation: 'Insulation',
  hangers: 'Hangers and supports',
  labor_pricing: 'Labor and pricing',
  ductwork: 'Ductwork',
  fire: 'Fire protection',
  electrical: 'Electrical',
  site_work: 'Site work, penetrations, testing',
  hvac_equipment: 'Mechanical equipment',
};

/** Reasons needing the estimator's attention (the others are expected, e.g. subtotals). */
export const ATTENTION_REASONS = new Set([
  'no_quantity',
  'formula',
  'unknown_fitting',
  'unknown_fixture',
  'not_recognized',
  'pipe_in_pieces',
  'count_in_lf',
]);

/** Labels that are plural nouns, in the singular (for a count of 1). */
const REASON_SINGULAR: Record<string, string> = {
  subtotal: 'Subtotal row',
  formula: 'Formula without a saved value',
  count_in_lf: 'Counted item in LF',
};

/** A reason label after its count: "Subtotal rows" -> "subtotal rows"; "EA" keeps its case. */
const reasonPhrase = (code: string, n: number) => {
  const label = (n === 1 ? REASON_SINGULAR[code] : undefined) ?? REASON_LABELS[code] ?? code;
  return /^[A-Z][a-z]/.test(label) ? label[0]!.toLowerCase() + label.slice(1) : label;
};

/** "3 subtotal rows, 2 labor and pricing": the count first, most frequent reason first. */
export function reasonsSummary(byReason: Record<string, number>): string {
  return Object.entries(byReason)
    .filter(([, n]) => n > 0)
    .sort((a, b) => b[1] - a[1])
    .map(([code, n]) => `${formatNumber(n, { digits: 0 })} ${reasonPhrase(code, n)}`)
    .join(', ');
}

/**
 * "1 spreadsheet row compared", "75 spreadsheet rows compared". "Row" always means a row of the
 * uploaded spreadsheet; the comparison itself is counted in lines (one size/system/category total).
 */
export function rowsCompared(n: number): string {
  return `${formatNumber(n, { digits: 0 })} spreadsheet ${n === 1 ? 'row' : 'rows'} compared`;
}

/**
 * The manual-takeoff rows left out, in one phrase: "4 subtotal rows left out" when they
 * share one reason, else "6 left out: 4 subtotal rows, 2 labor and pricing".
 */
export function notComparedSummary(total: number, byReason: Record<string, number>): string {
  const reasons = reasonsSummary(byReason);
  const kinds = Object.values(byReason).filter((n) => n > 0);
  if (kinds.length === 1 && kinds[0] === total) return `${reasons} left out`;
  return reasons
    ? `${formatNumber(total, { digits: 0 })} left out: ${reasons}`
    : `${formatNumber(total, { digits: 0 })} left out`;
}

/**
 * What of the takeoff a tile's total leaves out because the manual takeoff lists nothing to
 * compare it with, so a takeoff figure lower than the project header's says why.
 */
export function leftOutText(comparison: Comparison, category: string): string | null {
  if (category === 'pipe') {
    const lf = comparison.left_out_vertical_ft ?? 0;
    return lf >= 0.05
      ? `+${formatAmount(lf, 'LF')} LF of vertical pipe not compared (the manual takeoff lists none)`
      : null;
  }
  if (category === 'fitting') {
    const parts: string[] = [];
    const vertical = comparison.left_out_vertical_items ?? 0;
    const couplings = comparison.left_out_couplings ?? 0;
    if (vertical > 0)
      parts.push(
        `${formatInteger(vertical)} riser-diagram ${vertical === 1 ? 'fitting or VTR' : 'fittings and VTRs'}`,
      );
    if (couplings > 0) parts.push(pluralize(couplings, 'calculated coupling'));
    return parts.length > 0
      ? `+${parts.join(' and ')} not compared (the manual takeoff lists none)`
      : null;
  }
  return null;
}
