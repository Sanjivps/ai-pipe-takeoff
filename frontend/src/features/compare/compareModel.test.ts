import { describe, expect, it } from 'vitest';

import {
  applyToleranceForm,
  columnLetter,
  filterRows,
  formatDifference,
  formatPct,
  groupRows,
  leftOutText,
  mappingProblem,
  notComparedSummary,
  rowsCompared,
  totalDifferenceText,
  reasonsSummary,
  rolesByColumn,
  setColumnRole,
  sourcesText,
  statusCount,
  toleranceForm,
  toleranceSummary,
} from './compareModel';
import { makeComparison, makeComparisonRow, makeSettings } from './testData';
import type { WorksheetMapping } from './types';

const rows = [
  makeComparisonRow({
    key: 'p1',
    category: 'pipe',
    system: 'SAN',
    system_name: 'Sanitary / Waste',
    ours: 100,
    theirs: 100,
  }),
  makeComparisonRow({
    key: 'p2',
    category: 'pipe',
    system: 'CW',
    system_name: 'Domestic Cold Water',
    status: 'under',
    ours: 80,
    theirs: 100,
  }),
  makeComparisonRow({
    key: 'p3',
    category: 'pipe',
    system: 'SAN',
    system_name: 'Sanitary / Waste',
    status: 'extra',
    ours: 12,
    theirs: 0,
    our_sheets: ['P1.1'],
  }),
  makeComparisonRow({
    key: 'f1',
    category: 'fitting',
    system: null,
    system_name: null,
    unit: 'EA',
    item_name: 'Tee',
    label: '4" Tee',
    ours: 3,
    theirs: 3,
  }),
  makeComparisonRow({
    key: 'x1',
    category: 'fixture',
    system: null,
    system_name: null,
    unit: 'EA',
    item_name: 'Water Closet',
    label: 'Water Closet',
    status: 'missing',
    ours: 0,
    theirs: 2,
  }),
];

describe('filters', () => {
  it('filters by status, category and text', () => {
    const all = { status: 'all', category: 'all', query: '' } as const;
    expect(filterRows(rows, all)).toHaveLength(5);
    expect(filterRows(rows, { ...all, status: 'differences' }).map((r) => r.key)).toEqual([
      'p2',
      'p3',
      'x1',
    ]);
    expect(filterRows(rows, { ...all, status: 'missing' }).map((r) => r.key)).toEqual(['x1']);
    expect(filterRows(rows, { ...all, category: 'pipe' })).toHaveLength(3);
    expect(filterRows(rows, { ...all, query: 'closet' }).map((r) => r.key)).toEqual(['x1']);
    expect(filterRows(rows, { ...all, query: 'p1.1' }).map((r) => r.key)).toEqual(['p3']);
  });

  it('counts rows per status filter', () => {
    expect(statusCount(rows, 'all')).toBe(5);
    expect(statusCount(rows, 'differences')).toBe(3);
    expect(statusCount(rows, 'extra')).toBe(1);
  });
});

describe('groupRows', () => {
  it('groups by category, then system, in category order', () => {
    const sections = groupRows(rows, (c) => c ?? 'None');
    expect(sections.map((s) => s.label)).toEqual(['Pipe', 'Fittings', 'Fixtures']);
    const pipe = sections[0]!;
    expect(pipe.groups.map((g) => [g.title, g.rows.length, g.ours, g.theirs])).toEqual([
      ['Sanitary / Waste', 2, 112, 100],
      ['Domestic Cold Water', 1, 80, 100],
    ]);
    expect(sections[1]!.groups[0]!.title).toBe('All systems');
    expect(sections[2]!.groups[0]!.title).toBe('Fixtures and equipment');
  });
});

describe('numbers', () => {
  it('formats differences and percentages with signs', () => {
    expect(formatDifference(12.34, 'LF')).toBe('+12.3');
    expect(formatDifference(-3, 'EA')).toBe('−3');
    expect(formatDifference(0.02, 'LF')).toBe('0');
    expect(formatPct(-20.6)).toBe('−20.6%');
    expect(formatPct(0.01)).toBe('0.0%');
    expect(formatPct(100)).toBe('+100.0%');
    expect(formatPct(-50)).toBe('−50.0%');
    expect(formatPct(null)).toBe('—');
  });

  it('describes where a row comes from', () => {
    const row = makeComparisonRow({
      our_sheets: ['P1.0A', 'P1.1'],
      manual_refs: [1, 2, 3, 4, 5, 6].map((n) => ({
        worksheet: 'T',
        row: n,
        text: 'x',
        quantity: 1,
        sheet_ref: null,
      })),
    });
    expect(sourcesText(row)).toBe('P1.0A, P1.1 · rows 1, 2, 3, 4 +2');
    expect(sourcesText(makeComparisonRow({ our_sheets: [], manual_refs: [] }))).toBe('—');
  });
});

describe('column mapping', () => {
  const mapping: WorksheetMapping = {
    name: 'Takeoff',
    included: true,
    header_row: 4,
    columns: { description: 1, size: 2, quantity: 5, unit: 6 },
    detected: true,
    note: null,
  };

  it('names columns like a spreadsheet', () => {
    expect([0, 1, 25, 26, 27, 51, 52].map(columnLetter)).toEqual([
      'A',
      'B',
      'Z',
      'AA',
      'AB',
      'AZ',
      'BA',
    ]);
  });

  it('gives a role to one column at a time', () => {
    expect(rolesByColumn(mapping).get(5)).toBe('quantity');
    const moved = setColumnRole(mapping, 3, 'quantity');
    expect(moved.columns).toEqual({ description: 1, size: 2, quantity: 3, unit: 6 });
    const replaced = setColumnRole(mapping, 2, 'system');
    expect(replaced.columns).toEqual({ description: 1, system: 2, quantity: 5, unit: 6 });
    const cleared = setColumnRole(mapping, 6, null);
    expect(cleared.columns).toEqual({ description: 1, size: 2, quantity: 5 });
  });

  it('says what is missing', () => {
    expect(mappingProblem(mapping)).toBeNull();
    expect(mappingProblem({ ...mapping, columns: { description: 1 } })).toMatch(/quantities/);
    expect(mappingProblem({ ...mapping, columns: { length: 2 } })).toMatch(/descriptions/);
    expect(mappingProblem({ ...mapping, included: false, columns: {} })).toBeNull();
  });
});

describe('tolerances', () => {
  it('round-trips the simple form and sets every count tolerance', () => {
    const settings = makeSettings();
    const form = toleranceForm(settings);
    expect(form).toEqual({ pipePct: 5, pipeLf: 1, countPct: 0, existing: 'auto' });
    const next = applyToleranceForm(settings, {
      pipePct: 10,
      pipeLf: 0,
      countPct: 5,
      existing: 'off',
    });
    expect(next).toMatchObject({
      pipe_tolerance_pct: 10,
      pipe_tolerance_lf: 0,
      fitting_tolerance_pct: 5,
      valve_tolerance_pct: 5,
      fixture_tolerance_pct: 5,
      include_existing: false,
      accept_total_lf_pct: 3,
    });
    expect(toleranceSummary(settings)).toBe('Pipe ±5% (or ±1 LF), counts exact');
    expect(toleranceSummary(next)).toBe('Pipe ±10%, counts ±5%');
  });

  it('summarizes reasons, count first', () => {
    expect(reasonsSummary({ subtotal: 9, insulation: 1, hangers: 2 })).toBe(
      '9 subtotal rows, 2 hangers and supports, 1 insulation',
    );
    expect(reasonsSummary({ pipe_in_pieces: 2 })).toBe('2 pipe in pieces (EA)');
    expect(reasonsSummary({ subtotal: 1, formula: 1 })).toBe(
      '1 subtotal row, 1 formula without a saved value',
    );
  });

  it('states small count differences as counts, larger ones as percentages', () => {
    const t = (unit: 'LF' | 'EA', theirs: number, difference: number, pct: number | null) =>
      totalDifferenceText({ unit, theirs, difference, difference_pct: pct });
    expect(t('EA', 1, 11, 1100)).toBe('+11 EA');
    expect(t('EA', 4, -4, -100)).toBe('−4 EA');
    expect(t('EA', 3, 0, 0)).toBe('0 EA');
    expect(t('EA', 40, 4, 10)).toBe('+10.0%');
    expect(t('LF', 2, 6, 300)).toBe('+300.0%');
  });

  it('counts compared and skipped lines in words', () => {
    expect(rowsCompared(1)).toBe('1 spreadsheet row compared');
    expect(rowsCompared(1204)).toBe('1,204 spreadsheet rows compared');
    expect(notComparedSummary(4, { subtotal: 4 })).toBe('4 subtotal rows left out');
    expect(notComparedSummary(6, { subtotal: 4, labor_pricing: 2 })).toBe(
      '6 left out: 4 subtotal rows, 2 labor and pricing',
    );
    expect(notComparedSummary(3, {})).toBe('3 left out');
  });
});

describe('leftOutText', () => {
  it('says what of the takeoff the pipe and fitting totals leave out', () => {
    const c = makeComparison({
      left_out_vertical_ft: 166,
      left_out_vertical_items: 11,
      left_out_couplings: 0,
    });
    expect(leftOutText(c, 'pipe')).toBe(
      '+166.0 LF of vertical pipe not compared (the manual takeoff lists none)',
    );
    expect(leftOutText(c, 'fitting')).toBe(
      '+11 riser-diagram fittings and VTRs not compared (the manual takeoff lists none)',
    );
    expect(leftOutText(c, 'fixture')).toBeNull();
    expect(leftOutText(makeComparison(), 'pipe')).toBeNull();
  });
});
