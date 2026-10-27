import { describe, expect, it } from 'vitest';

import type { TakeoffLine } from '@/api/types';
import { EMPTY } from '@/lib/format';
import { makeSheet, makeTakeoff } from '@/test/fixtures';

import {
  basisSummary,
  basisText,
  groupWarnings,
  lineItemName,
  openReviewSummary,
  pipeBreakdown,
  plainWarning,
  baseSheetLabel,
  categoryLabel,
  compactSheetLabels,
  isFlaggedItemsWarning,
  isUnreviewedSheetsWarning,
  mergeRepeatedSheetWarnings,
  splitWarning,
  takeoffSheetIds,
  formatLF,
  formatQty,
  groupTakeoffLines,
  isPriced,
  lineDescription,
  lineSize,
  subtotal,
  sheetBreakdown,
  lineTag,
  summarizeSheets,
  systemBars,
} from './takeoffModel';

function line(overrides: Partial<TakeoffLine> = {}): TakeoffLine {
  return {
    category: 'pipe',
    system: 'SAN',
    system_name: 'Sanitary / Waste',
    description: '4" PVC DWV Sch 40 — Sanitary / Waste',
    item_type: null,
    size_in: 4,
    size_label: '4"',
    size2_label: null,
    material: 'PVC DWV Sch 40',
    quantity: 100,
    unit: 'LF',
    waste_pct: 10,
    quantity_with_waste: 110,
    sticks: 6,
    unit_cost: null,
    extended_cost: null,
    existing: false,
    sheets: ['P1.0A'],
    by_sheet: {},
    tag: null,
    item_refs: [],
    ...overrides,
  };
}

describe('subtotal', () => {
  it('sums quantities and sticks and keeps the shared unit', () => {
    const total = subtotal([
      line({ quantity: 10.1, quantity_with_waste: 11.11, sticks: 1 }),
      line({ quantity: 20.2, quantity_with_waste: 22.22, sticks: 2 }),
    ]);
    expect(total).toEqual({
      lineCount: 2,
      quantity: 30.3,
      quantityWithWaste: 33.33,
      sticks: 3,
      extendedCost: null,
      unit: 'LF',
    });
  });

  it('rounds float noise to cents', () => {
    const lines = Array.from({ length: 3 }, () =>
      line({ quantity: 0.1, quantity_with_waste: 0.1, extended_cost: 0.1 }),
    );
    const total = subtotal(lines);
    expect(total.quantity).toBe(0.3);
    expect(total.extendedCost).toBe(0.3);
  });

  it('reports cost only when some line is priced, and mixed units as null', () => {
    const total = subtotal([
      line({ extended_cost: 125.5 }),
      line({ unit: 'EA', quantity: 4, quantity_with_waste: 4, sticks: null, extended_cost: null }),
    ]);
    expect(total.extendedCost).toBe(125.5);
    expect(total.unit).toBeNull();
    expect(total.sticks).toBe(6);
  });

  it('handles an empty list', () => {
    expect(subtotal([])).toEqual({
      lineCount: 0,
      quantity: 0,
      quantityWithWaste: 0,
      sticks: null,
      extendedCost: null,
      unit: null,
    });
  });

  it('ignores non-finite values instead of producing NaN', () => {
    const total = subtotal([line({ quantity: Number.NaN, sticks: null }), line({ quantity: 5 })]);
    expect(total.quantity).toBe(5);
  });
});

describe('groupTakeoffLines: valves and specialties', () => {
  it('lists valves and specialties apart, after fittings and couplings', () => {
    const lines = [
      line({ category: 'fitting', item_type: 'elbow_90', unit: 'EA' }),
      line({
        category: 'fitting',
        item_type: 'ball_valve',
        unit: 'EA',
        group: 'valves_specialties',
      }),
      line({
        category: 'fitting',
        item_type: 'coupling',
        unit: 'EA',
        basis: '2 for 20.00 LF of pipe',
      }),
      line({
        category: 'fixture',
        item_type: 'cleanout',
        unit: 'EA',
        system: null,
        group: 'valves_specialties',
      }),
      line({ category: 'fixture', item_type: 'water_closet', unit: 'EA', system: null }),
    ];
    const groups = groupTakeoffLines(lines);
    expect(groups.map((g) => g.key)).toEqual([
      'fitting',
      'coupling',
      'valves_specialties',
      'fixture',
    ]);
    const valves = groups.find((g) => g.key === 'valves_specialties')!;
    expect(valves.label).toBe('Valves & specialties');
    expect(valves.totalLabel).toBe('Total valves & specialties');
    expect(valves.subtotal.quantity).toBe(2 * lines[1]!.quantity);
  });
});

describe('groupTakeoffLines', () => {
  const lines: TakeoffLine[] = [
    line({ description: '2" PVC — Sanitary / Waste', quantity: 50, quantity_with_waste: 55 }),
    line({ description: '4" PVC — Sanitary / Waste', quantity: 100, quantity_with_waste: 110 }),
    line({
      system: 'VENT',
      system_name: 'Vent',
      description: '2" PVC — Vent',
      quantity: 40,
      quantity_with_waste: 44,
      sticks: 3,
    }),
    line({
      category: 'fixture',
      system: null,
      system_name: null,
      description: 'Water Closet (WC)',
      unit: 'EA',
      quantity: 6,
      quantity_with_waste: 6,
      sticks: null,
    }),
    line({
      category: 'fitting',
      system: 'SAN',
      description: '4" 90° Elbow — Sanitary / Waste',
      unit: 'EA',
      quantity: 12,
      quantity_with_waste: 12,
      sticks: null,
    }),
    line({
      category: 'hanger',
      system: 'SAN',
      unit: 'EA',
      quantity: 13,
      quantity_with_waste: 13,
      sticks: null,
    }),
  ];

  it('orders categories pipe, fitting, fixture, hanger regardless of input order', () => {
    expect(groupTakeoffLines(lines).map((g) => g.category)).toEqual([
      'pipe',
      'fitting',
      'fixture',
      'hanger',
    ]);
  });

  it('groups by system in order of appearance with subtotals', () => {
    const [pipe] = groupTakeoffLines(lines);
    expect(pipe?.label).toBe('Pipe');
    expect(pipe?.bySystem).toBe(true);
    expect(pipe?.systems.map((s) => [s.key, s.systemName, s.lines.length])).toEqual([
      ['SAN', 'Sanitary / Waste', 2],
      ['VENT', 'Vent', 1],
    ]);
    expect(pipe?.systems[0]?.subtotal).toMatchObject({
      quantity: 150,
      quantityWithWaste: 165,
      sticks: 12,
      unit: 'LF',
    });
    expect(pipe?.subtotal).toMatchObject({ quantity: 190, quantityWithWaste: 209, sticks: 15 });
  });

  it('lists fixtures without system sub-groups', () => {
    const fixture = groupTakeoffLines(lines).find((g) => g.category === 'fixture');
    expect(fixture?.bySystem).toBe(false);
    expect(fixture?.systems).toHaveLength(1);
    expect(fixture?.systems[0]?.key).toBe('none');
    expect(fixture?.subtotal).toMatchObject({ quantity: 6, unit: 'EA', sticks: null });
  });

  it('keeps line order within a system', () => {
    const [pipe] = groupTakeoffLines(lines);
    expect(pipe?.systems[0]?.lines.map((l) => l.description)).toEqual([
      '2" PVC — Sanitary / Waste',
      '4" PVC — Sanitary / Waste',
    ]);
  });

  it('appends unknown categories after the known ones', () => {
    const odd = line({ category: 'labor' as TakeoffLine['category'], system: null });
    const groups = groupTakeoffLines([odd, ...lines]);
    expect(groups.at(-1)?.category).toBe('labor');
    expect(groups.at(-1)?.label).toBe('labor');
  });

  it('returns no groups for no lines', () => {
    expect(groupTakeoffLines([])).toEqual([]);
  });

  it('names the pipe footer "Measured pipe" and the others "Total …"', () => {
    expect(groupTakeoffLines(lines).map((g) => g.totalLabel)).toEqual([
      'Measured pipe',
      'Total fittings',
      'Total fixtures',
      'Total hangers',
    ]);
  });

  it('lists computed couplings apart, right after fittings; hand-placed ones stay fittings', () => {
    const coupling = (basis: string | null, quantity: number) =>
      line({
        category: 'fitting',
        item_type: 'coupling',
        system: 'SAN',
        description: '4" Coupling (No-hub cast iron) — Sanitary / Waste',
        unit: 'EA',
        quantity,
        quantity_with_waste: quantity,
        sticks: null,
        basis,
      });
    const groups = groupTakeoffLines([
      ...lines,
      coupling('100 LF / 10 ft sticks = 10 joints', 10),
      coupling(null, 2),
    ]);
    expect(groups.map((g) => [g.key, g.label, g.totalLabel])).toEqual([
      ['pipe', 'Pipe', 'Measured pipe'],
      ['fitting', 'Fittings', 'Total fittings'],
      ['coupling', 'Couplings', 'Total couplings'],
      ['fixture', 'Fixtures', 'Total fixtures'],
      ['hanger', 'Hangers', 'Total hangers'],
    ]);
    // Fittings: the elbows plus the hand-placed coupling, as summary.fittings counts them.
    expect(groups[1]?.subtotal.quantity).toBe(14);
    expect(groups[2]?.category).toBe('fitting');
    expect(groups[2]?.subtotal.quantity).toBe(10);
  });
});

describe('line display helpers', () => {
  it('strips the system suffix and the existing marker', () => {
    expect(lineDescription(line())).toBe('4" PVC DWV Sch 40');
    expect(
      lineDescription(
        line({ existing: true, description: '(E) 4" Cast Iron No-Hub — Sanitary / Waste' }),
      ),
    ).toBe('4" Cast Iron No-Hub');
  });

  it('leaves descriptions without a system alone', () => {
    expect(
      lineDescription(line({ system: null, system_name: null, description: 'Floor Drain (FD)' })),
    ).toBe('Floor Drain (FD)');
  });

  it('keeps "(E)" when the line is not flagged existing', () => {
    expect(lineDescription(line({ description: '(E) odd — Sanitary / Waste' }))).toBe('(E) odd');
  });

  it('formats single and reducing sizes', () => {
    expect(lineSize(line())).toBe('4"');
    expect(lineSize(line({ size_label: '2"', size2_label: '1-1/2"' }))).toBe('2" x 1-1/2"');
    expect(lineSize(line({ size_label: null }))).toBe(EMPTY);
    // a branch size with an unknown run size
    expect(lineSize(line({ size_label: null, size2_label: '2"' }))).toBe(`${EMPTY} x 2"`);
  });

  it('labels categories', () => {
    expect(categoryLabel('fitting')).toBe('Fittings');
    expect(categoryLabel('mystery')).toBe('mystery');
  });
});

describe('formatting', () => {
  it('formats LF with one decimal and EA as integers', () => {
    expect(formatQty(1234.56, 'LF')).toBe('1,234.6');
    expect(formatQty(12, 'LF')).toBe('12.0');
    expect(formatQty(12, 'EA')).toBe('12');
    expect(formatQty(null, 'EA')).toBe(EMPTY);
    expect(formatQty(Number.NaN, 'LF')).toBe(EMPTY);
  });

  it('formats headline feet', () => {
    expect(formatLF(2875.5)).toBe('2,876 LF');
    expect(formatLF(12.25, 1)).toBe('12.3 LF');
    expect(formatLF(undefined)).toBe(EMPTY);
  });

  it('summarizes contributing sheets', () => {
    expect(summarizeSheets(['P1.0A', 'P1.0B', 'P2.0', 'P3.0'], 2)).toEqual({
      text: 'P1.0A, P1.0B',
      hidden: 2,
    });
    expect(summarizeSheets(['P1.0A'])).toEqual({ text: 'P1.0A', hidden: 0 });
    expect(summarizeSheets([])).toEqual({ text: EMPTY, hidden: 0 });
  });
});

describe('systemBars', () => {
  it('sorts largest first, scales to the max and drops empty systems', () => {
    expect(systemBars({ VENT: 50, SAN: 200, CW: 0, HW: Number.NaN, GAS: 100 })).toEqual([
      { code: 'SAN', feet: 200, fraction: 1 },
      { code: 'GAS', feet: 100, fraction: 0.5 },
      { code: 'VENT', feet: 50, fraction: 0.25 },
    ]);
  });

  it('returns nothing for an empty summary', () => {
    expect(systemBars({})).toEqual([]);
  });
});

describe('isPriced', () => {
  it('is false when nothing carries a price', () => {
    expect(isPriced(makeTakeoff())).toBe(false);
  });

  it('is true when a line or the summary is priced', () => {
    const base = makeTakeoff();
    expect(isPriced({ ...base, summary: { ...base.summary, total_cost: 10 } })).toBe(true);
    expect(isPriced({ ...base, lines: [line({ unit_cost: 2.5, extended_cost: 275 })] })).toBe(true);
  });
});

describe('per-sheet breakdown and tags', () => {
  it('lists quantities per sheet in sheet order and tolerates a missing by_sheet', () => {
    expect(
      sheetBreakdown(line({ sheets: ['P1.0A', 'P1.1'], by_sheet: { 'P1.1': 7, 'P1.0A': 72.5 } })),
    ).toEqual([
      ['P1.0A', 72.5],
      ['P1.1', 7],
    ]);
    const old = { ...line({}), by_sheet: undefined } as unknown as TakeoffLine;
    expect(sheetBreakdown(old)).toEqual([]);
  });

  it('shows a fixture tag only when the description lacks it', () => {
    expect(lineTag(line({ tag: 'WC-1', description: 'Water Closet' }))).toBe('WC-1');
    expect(lineTag(line({ tag: 'WC-1', description: 'Water Closet (WC-1)' }))).toBeNull();
    expect(lineTag(line({ tag: null }))).toBeNull();
  });
});

describe('sheet labels in warnings', () => {
  it('labels counted sheets the way the takeoff does', () => {
    const names = new Map([
      ['a', 'Set rev A.pdf'],
      ['b', 'Set rev B.pdf'],
    ]);
    const ids = takeoffSheetIds(
      [
        makeSheet({ id: '1', document_id: 'a', sheet_number: 'P1.0A' }),
        makeSheet({ id: '2', document_id: 'a', sheet_number: null, page_index: 2 }),
        makeSheet({ id: '3', document_id: 'b', sheet_number: 'P1.0A' }),
      ],
      names,
    );
    expect([...ids]).toEqual([
      ['P1.0A (Set rev A.pdf)', '1'],
      ['Sheet 3 (unnumbered)', '2'],
      ['P1.0A (Set rev B.pdf)', '3'],
    ]);
  });

  it('splits out the sheet labels a warning names', () => {
    expect(splitWarning('P1.0A has no scale. Set the sheet scale.', ['P1.0A'])).toEqual([
      { label: 'P1.0A' },
      ' has no scale. Set the sheet scale.',
    ]);
    expect(
      splitWarning('3 items are still flagged for review (P1.0A: 2, P1.0B: 1).', [
        'P1.0A',
        'P1.0B',
      ]),
    ).toEqual([
      '3 items are still flagged for review (',
      { label: 'P1.0A' },
      ': 2, ',
      { label: 'P1.0B' },
      ': 1).',
    ]);
    // A sentence may end on a label.
    expect(splitWarning('Not reviewed: P1.', ['P1'])).toEqual([
      'Not reviewed: ',
      { label: 'P1' },
      '.',
    ]);
  });

  it('matches whole labels only, longest first', () => {
    expect(splitWarning('P1.0A and P10 and XP1', ['P1'])).toEqual(['P1.0A and P10 and XP1']);
    expect(splitWarning('Sheet 30 (unnumbered) is a scan', ['Sheet 3'])).toEqual([
      'Sheet 30 (unnumbered) is a scan',
    ]);
    expect(splitWarning('P1.0A (Set B.pdf) has no scale', ['P1.0A', 'P1.0A (Set B.pdf)'])).toEqual([
      { label: 'P1.0A (Set B.pdf)' },
      ' has no scale',
    ]);
    expect(splitWarning('Nothing to link', [])).toEqual(['Nothing to link']);
  });

  it('recognizes the review warnings', () => {
    expect(isFlaggedItemsWarning('1 item is still flagged for review (P1: 1).')).toBe(true);
    expect(isFlaggedItemsWarning('3 items still need review (P1: 3).')).toBe(true);
    expect(isFlaggedItemsWarning('1 item still needs review (P1: 1).')).toBe(true);
    expect(isUnreviewedSheetsWarning('2 sheets in the takeoff are not marked reviewed yet')).toBe(
      true,
    );
    expect(isFlaggedItemsWarning('P1 has no scale.')).toBe(false);
  });
});

describe('compact sheet labels', () => {
  it('drops the file that tells copies of a sheet apart', () => {
    expect(baseSheetLabel('P1.0A (Set rev B.pdf)')).toBe('P1.0A');
    expect(baseSheetLabel('P1.0A (file 2)')).toBe('P1.0A');
    expect(baseSheetLabel('P1.0A #2')).toBe('P1.0A');
    expect(baseSheetLabel('Sheet 3 (unnumbered) (Scan.PDF)')).toBe('Sheet 3 (unnumbered)');
    // Not a copy suffix: left alone.
    expect(baseSheetLabel('P1.0 (A)')).toBe('P1.0 (A)');
  });

  it('lists each sheet number once, in order', () => {
    expect(
      compactSheetLabels(['P1.0A (A.pdf)', 'P1.0A (B.pdf)', 'P1.1 (A.pdf)', 'P2', 'P1.1 (B.pdf)']),
    ).toEqual(['P1.0A', 'P1.1', 'P2']);
  });
});

describe('mergeRepeatedSheetWarnings', () => {
  const repeated = (label: string, files = 'A.pdf, B.pdf') =>
    `Sheet ${label} is included 2 times (in ${files}), so its quantities are counted 2 times. Turn off In takeoff on the copy you don’t need on the Sheets tab.`;

  it('merges sheets repeated across the same files into one line, where the first was', () => {
    expect(
      mergeRepeatedSheetWarnings([
        repeated('P1.0A'),
        repeated('P1.0B'),
        repeated('M1.0', 'A.pdf, C.pdf'),
        '1 item is still flagged for review (P1.1: 1).',
        repeated('P2.0'),
      ]),
    ).toEqual([
      '3 sheets are included 2 times (P1.0A, P1.0B, P2.0, in A.pdf, B.pdf), so their quantities are counted 2 times. Turn off In takeoff on the copies you don’t need on the Sheets tab.',
      repeated('M1.0', 'A.pdf, C.pdf'),
      '1 item is still flagged for review (P1.1: 1).',
    ]);
  });

  it('leaves a single repeat and other wording alone', () => {
    const warnings = [repeated('P1.0A'), 'P1.0B has no scale. Set the sheet scale.'];
    expect(mergeRepeatedSheetWarnings(warnings)).toEqual(warnings);
    const sameFile =
      'Sheet P3 is included 2 times, so its quantities are counted 2 times. Turn off In takeoff on the copy you don’t need on the Sheets tab.';
    expect(mergeRepeatedSheetWarnings([sameFile, sameFile.replace('P3', 'P4')])[0]).toBe(
      '2 sheets are included 2 times (P3, P4), so their quantities are counted 2 times. Turn off In takeoff on the copies you don’t need on the Sheets tab.',
    );
  });
});

describe('lineItemName', () => {
  it('names the item without the size, material and system shown in other columns', () => {
    expect(lineItemName(line())).toBe('Pipe');
    expect(lineItemName(line({ size_label: null }))).toBe('Pipe, no size');
    expect(
      lineItemName(
        line({
          item_type: 'riser',
          description: '2" Cast Iron No-Hub (CISPI 301) — Vent, vertical',
          system_name: 'Vent',
        }),
      ),
    ).toBe('Vertical pipe (risers)');
    expect(
      lineItemName(
        line({
          category: 'fitting',
          description: '4" x 2" Tee — Sanitary / Waste',
          size2_label: '2"',
          material: null,
        }),
      ),
    ).toBe('Tee');
    expect(
      lineItemName(
        line({
          category: 'fitting',
          item_type: 'coupling',
          description: '3" Coupling (Plastic (PVC / CPVC / ABS)) — Sanitary / Waste',
          size_label: '3"',
        }),
      ),
    ).toBe('Coupling');
    expect(
      lineItemName(
        line({
          category: 'fixture',
          system: null,
          system_name: null,
          description: 'Water Closet (WC)',
          size_label: null,
        }),
      ),
    ).toBe('Water Closet (WC)');
  });

  it('names a fitting with only a branch size without that size', () => {
    const branchOnly = {
      category: 'fitting',
      size_label: null,
      size2_label: '2"',
      material: null,
    } as const;
    expect(lineItemName(line({ ...branchOnly, description: 'Tee — Sanitary / Waste' }))).toBe(
      'Tee',
    );
    // an older takeoff (or an approved copy) put the branch size first
    expect(lineItemName(line({ ...branchOnly, description: '2" Tee — Sanitary / Waste' }))).toBe(
      'Tee',
    );
    expect(lineSize(line(branchOnly))).toBe(`${EMPTY} x 2"`);
  });

  it('keeps the description of a pipe line without a material', () => {
    expect(lineItemName(line({ material: null }))).toBe('4" PVC DWV Sch 40');
  });
});

describe('basisText', () => {
  it('writes ceil() as words, lengths at 1 decimal and a short rule name', () => {
    expect(
      basisText('ceil(6.50 LF / 10 ft) = 1 stick + 3 fitting ends (No-hub cast iron rule)'),
    ).toBe('6.5 LF ÷ 10 ft, rounded up = 1 stick + 3 fitting ends (no-hub cast iron rule)');
    expect(
      basisText('ceil(23.80 LF (9.80 plan + 14.00 vertical) / 10 ft) = 3 sticks + 14 fitting ends'),
    ).toBe('23.8 LF (9.8 plan + 14.0 vertical) ÷ 10 ft, rounded up = 3 sticks + 14 fitting ends');
    expect(basisText('ceil(128.47 LF / 20 ft) = 7 sticks (Plastic (PVC / CPVC / ABS) rule)')).toBe(
      '128.5 LF ÷ 20 ft, rounded up = 7 sticks (plastic rule)',
    );
    expect(basisText('ceil(1,234.56 LF / 21 ft) = 59 sticks (PVC rule)')).toBe(
      '1,234.6 LF ÷ 21 ft, rounded up = 59 sticks (PVC rule)',
    );
    expect(basisText('Riser WS-1: LEVEL 1 0\'-0" to LEVEL 2 14\'-0" = 14 LF')).toBe(
      'Riser WS-1: LEVEL 1 0\'-0" to LEVEL 2 14\'-0" = 14 LF',
    );
    expect(basisText(null)).toBeNull();
    expect(basisText('  ')).toBeNull();
  });

  it('keeps the current wording, with lengths at 1 decimal and no zero fitting ends', () => {
    expect(
      basisText(
        '3 for 25.00 LF of pipe at 1 per 10 ft, rounded up + 0 for fitting ends (No-hub cast iron rule)',
      ),
    ).toBe('3 for 25.0 LF of pipe at 1 per 10 ft, rounded up (no-hub cast iron rule)');
    expect(
      basisText(
        '59 for 1,234.56 LF of pipe (1,220.56 plan + 14.00 vertical) at 1 per 21 ft, rounded up (PVC rule)',
      ),
    ).toBe(
      '59 for 1,234.6 LF of pipe (1,220.6 plan + 14.0 vertical) at 1 per 21 ft, rounded up (PVC rule)',
    );
  });

  it('drops the plan part of an all-vertical length and zero fitting ends', () => {
    expect(
      basisText(
        'ceil(28.00 LF (0.00 plan + 28.00 vertical) / 10 ft) = 3 sticks + 0 fitting ends (No-hub cast iron rule)',
      ),
    ).toBe('28.0 LF vertical ÷ 10 ft, rounded up = 3 sticks (no-hub cast iron rule)');
    expect(
      basisText(
        'ceil(14.00 LF (0.00 plan + 14.00 vertical) / 10 ft) = 2 sticks + 6 fitting ends (No-hub cast iron rule)',
      ),
    ).toBe(
      '14.0 LF vertical ÷ 10 ft, rounded up = 2 sticks + 6 fitting ends (no-hub cast iron rule)',
    );
  });
});

describe('basisSummary', () => {
  const coupling = (basis: string | null) => ({ item_type: 'coupling', basis });

  it('says how many for what length of pipe, never "sticks" (plastic)', () => {
    expect(
      basisSummary(
        coupling('ceil(128.47 LF / 20 ft) = 7 sticks (Plastic (PVC / CPVC / ABS) rule)'),
      ),
    ).toBe('7 for 128.5 LF of pipe (1 per 20 LF)');
    expect(basisSummary(coupling('ceil(6.50 LF / 10 ft) = 1 stick (Copper rule)'))).toBe(
      '1 for 6.5 LF of pipe (1 per 10 LF)',
    );
  });

  it('adds fitting ends (cast iron)', () => {
    expect(
      basisSummary(
        coupling('ceil(23.00 LF / 10 ft) = 3 sticks + 14 fitting ends (No-hub cast iron rule)'),
      ),
    ).toBe('3 for 23.0 LF of pipe (1 per 10 LF) + 14 for fitting ends');
    expect(basisSummary(coupling('6 fitting ends (No-hub cast iron rule)'))).toBe(
      '6 for fitting ends',
    );
  });

  it('reads a plan + vertical split the same way', () => {
    expect(
      basisSummary(
        coupling(
          'ceil(23.80 LF (9.80 plan + 14.00 vertical) / 10 ft) = 3 sticks + 1 fitting end (No-hub cast iron rule)',
        ),
      ),
    ).toBe('3 for 23.8 LF of pipe (1 per 10 LF) + 1 for a fitting end');
  });

  it('reads the current wording (count for length at 1 per stick, rounded up)', () => {
    expect(
      basisSummary(
        coupling(
          '3 for 25.00 LF of pipe at 1 per 10 ft, rounded up + 2 for fitting ends (No-hub cast iron rule)',
        ),
      ),
    ).toBe('3 for 25.0 LF of pipe (1 per 10 LF) + 2 for fitting ends');
    expect(
      basisSummary(
        coupling(
          '2 for 39.00 LF of pipe (25.00 plan + 14.00 vertical) at 1 per 20 ft, rounded up (Plastic (PVC / CPVC / ABS) rule)',
        ),
      ),
    ).toBe('2 for 39.0 LF of pipe (1 per 20 LF)');
    expect(
      basisSummary(
        coupling('1 for 14.00 LF of vertical pipe at 1 per 10 ft, rounded up (Copper rule)'),
      ),
    ).toBe('1 for 14.0 LF of vertical pipe (1 per 10 LF)');
    expect(basisSummary(coupling('6 for fitting ends (No-hub cast iron rule)'))).toBe(
      '6 for fitting ends',
    );
    // one template for every line: LF for both figures, 'vertical pipe' when it is all riser
    expect(
      basisSummary(
        coupling(
          '3 for 28.00 LF of vertical pipe at 1 per 10 LF, rounded up + 1 for a fitting end (No-hub cast iron rule)',
        ),
      ),
    ).toBe('3 for 28.0 LF of vertical pipe (1 per 10 LF) + 1 for a fitting end');
    expect(
      basisSummary(
        coupling(
          '7 for 62.40 LF of pipe at 1 per 10 LF, rounded up + 21 for fitting ends (No-hub cast iron rule)',
        ),
      ),
    ).toBe('7 for 62.4 LF of pipe (1 per 10 LF) + 21 for fitting ends');
  });

  it('is null for other lines or a basis it cannot read', () => {
    expect(basisSummary(coupling('Counted by hand'))).toBeNull();
    expect(basisSummary(coupling(null))).toBeNull();
    expect(
      basisSummary({ item_type: 'riser', basis: 'Riser WS-1: LEVEL 1 to LEVEL 2 = 14 LF' }),
    ).toBeNull();
  });
});

describe('pipeBreakdown', () => {
  it('splits measured pipe into plan, vertical and existing', () => {
    const takeoff = makeTakeoff({
      lines: [
        line({ quantity: 100, quantity_with_waste: 110 }),
        line({ item_type: 'riser', quantity: 28, quantity_with_waste: 30.8 }),
        line({ existing: true, quantity: 2, quantity_with_waste: 2.2 }),
      ],
    });
    takeoff.summary = { ...takeoff.summary, total_pipe_ft: 130, total_pipe_ft_with_waste: 143 };
    expect(pipeBreakdown(takeoff)).toEqual({
      plan: 100,
      vertical: 28,
      existing: 2,
      measured: 130,
      withWaste: 143,
      wastePct: 10,
    });
  });
});

describe('groupWarnings', () => {
  it('puts provisional lengths (print size not known) with the scales to set', () => {
    const groups = groupWarnings([
      'P1.0A (PLUMBING PLAN): Lengths here are provisional: the print size of this 11 × 17 sheet is not known.',
      'P1.1: This 11 × 17 sheet is a 30 × 42 (ARCH E1) drawing printed to fit the page (reduced to 0.367), so lengths use 3/32" = 1\'-0". But the door swings read 3\'-0" only at 0.500 of the printed scale, so lengths are provisional until you calibrate a known dimension or pick the print size.',
    ]);
    expect(groups.map((g) => [g.kind, g.warnings.length])).toEqual([['scale', 2]]);
  });

  it('groups by what to do, most important first, with a count in the title', () => {
    const groups = groupWarnings([
      '30 items are still flagged for review (P1.0: 3, P1.1: 27). Open the sheet and check them before you export.',
      '3 sheets in the takeoff are not marked reviewed yet (P1.0, P1.1, P1.2).',
      'P1.0: 5 pipe runs (94.4 LF) are in reference-only areas (drawn enlarged on P1.1) and are counted there, not here.',
      '1 existing pipe (1.3 LF) is not included.',
      '1 pipe (12.6 LF) on P1.1 has no size. Set the size before you export.',
      'P1.0B has no scale. Set the sheet scale before measuring pipe.',
    ]);
    expect(groups.map((g) => [g.kind, g.title, g.tone, g.warnings.length])).toEqual([
      ['flagged', '30 items need review', 'warning', 1],
      ['unreviewed', '3 sheets not reviewed', 'warning', 1],
      ['scale', 'A sheet needs its scale', 'warning', 1],
      ['fix', '1 pipe with no size', 'warning', 1],
      ['not_counted', 'Not counted in this takeoff', 'info', 2],
    ]);
    // "(E)" is drawing vocabulary, not UI wording; "flagged" is not the glossary's word.
    expect(groups[4]!.warnings[1]).toBe('1 existing pipe (1.3 LF) is not included.');
    expect(groups[0]!.warnings[0]).toBe(
      '30 items still need review (P1.0: 3, P1.1: 27). Open the sheet and check them before you export.',
    );
  });

  it('merges sheets included more than once', () => {
    const [group] = groupWarnings([
      'Sheet P1.0A is included 2 times (in A.pdf, B.pdf), so its quantities are counted 2 times. Turn off In takeoff on the copy you don’t need on the Sheets tab.',
      'Sheet P1.0B is included 2 times (in A.pdf, B.pdf), so its quantities are counted 2 times. Turn off In takeoff on the copy you don’t need on the Sheets tab.',
    ]);
    expect(group).toMatchObject({ kind: 'repeated', title: 'Sheets counted more than once' });
    expect(group!.warnings).toHaveLength(1);
  });
});

describe('plainWarning and openReviewSummary', () => {
  it('rewrites "(E)" and sums up open review work', () => {
    expect(plainWarning('Existing (E) fittings are not included: 2.')).toBe(
      'Existing fittings are not included: 2.',
    );
    expect(plainWarning('1 item is still flagged for review (P1.0: 1).')).toBe(
      '1 item still needs review (P1.0: 1).',
    );
    expect(plainWarning('1,204 items are still flagged for review (P1.0: 1,204).')).toBe(
      '1,204 items still need review (P1.0: 1,204).',
    );
    expect(
      openReviewSummary([
        '1 item is still flagged for review (P1.0: 1). Open the sheet and check them before you export.',
        '2 sheets in the takeoff are not marked reviewed yet (P1.0, P1.1).',
      ]),
    ).toBe('1 item that needs review and 2 sheets not reviewed');
    expect(openReviewSummary(['P1.0 has no scale.'])).toBeNull();
  });
});
