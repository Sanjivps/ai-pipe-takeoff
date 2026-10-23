import { describe, expect, it } from 'vitest';

import type { ViewOut } from '@/api/types';

import {
  disciplineDesignator,
  itemReference,
  normalizeSheetNumber,
  referenceLabel,
  referencePipeReasons,
  referencePlace,
  referenceRule,
} from './referenceViews';

const scale = {
  pts_per_ft: 18,
  text: null,
  source: 'text',
  nts: false,
  confidence: 1,
  warning: null,
} as const;

const view = (id: number, extra: Partial<ViewOut> = {}): ViewOut => ({
  id,
  bbox: [0, 0, 10, 10],
  title: null,
  number: null,
  kind: 'plan',
  scale,
  ...extra,
});

const enlarged = view(2, {
  reference: {
    kind: 'enlarged',
    sheet: 'P1.1',
    view: null,
    items: 'all',
    note: 'Counted on P1.1.',
  },
});
const fixturesDup = view(3, {
  reference: { kind: 'duplicate', sheet: null, view: 1, items: 'fixtures', tags: ['WC'], note: '' },
});
const sheet = { sheet_number: 'P1.0', views: [view(1), enlarged, fixturesDup] };

describe('referenceRule', () => {
  it('applies an enlarged-plan reference only while that sheet is in the takeoff', () => {
    const on = referenceRule(sheet, ['P1.0', 'p-1.1']);
    expect([...on.all.keys()]).toEqual([2]);
    expect([...on.fixtures.keys()]).toEqual([3]);
    const off = referenceRule(sheet, ['P1.0']);
    expect(off.all.size).toBe(0);
    expect(off.fixtures.size).toBe(1); // a repeated plan on the same sheet always applies
  });

  it('marks auto items only, and fixtures-only views only for repeated fixtures', () => {
    const rule = referenceRule(sheet, ['P1.0', 'P1.1']);
    expect(itemReference(rule, 'pipe', { source: 'auto', view_id: 2 })?.sheet).toBe('P1.1');
    expect(itemReference(rule, 'pipe', { source: 'manual', view_id: 2 })).toBeNull();
    expect(itemReference(rule, 'pipe', { source: 'auto', view_id: 3 })).toBeNull();
    expect(
      itemReference(rule, 'fixture', { source: 'auto', view_id: 3, tag: 'WC-1' }),
    ).not.toBeNull();
    expect(itemReference(rule, 'fixture', { source: 'auto', view_id: 3, tag: 'CO' })).toBeNull();
    expect(itemReference(undefined, 'pipe', { source: 'auto', view_id: 2 })).toBeNull();
  });

  it('explains reference pipe for the sheet card', () => {
    expect(referenceLabel(enlarged.reference!)).toBe('Shown for reference, counted on P1.1');
    expect(
      referencePipeReasons({ views: [enlarged, fixturesDup, view(4, { kind: 'riser' })] }),
    ).toEqual([
      'Shown for reference, counted on P1.1',
      'Riser diagrams and details repeat the plans; their pipe is not counted',
    ]);
    expect(normalizeSheetNumber(' p-1.1 ')).toBe('P1.1');
  });
});

describe('matchline strips', () => {
  const strip = (sheetRef: string | null) =>
    view(5, {
      reference: { kind: 'matchline', sheet: sheetRef, view: null, items: 'all', note: '' },
    });

  it('are reference while a sheet that continues the plan is in the takeoff', () => {
    const a = { sheet_number: 'P1.0A', views: [view(0), strip(null)] };
    expect([...referenceRule(a, ['P1.0A', 'P1.0B']).all.keys()]).toEqual([5]);
    expect(referenceRule(a, ['P1.0A', 'M1.0A']).all.size).toBe(0); // another discipline only
    expect(referenceRule(a, ['P1.0A']).all.size).toBe(0); // the plan's only sheet
    const named = { sheet_number: 'P1.0A', views: [view(0), strip('P1.0B')] };
    expect([...referenceRule(named, ['P1.0A', 'P1.0B']).all.keys()]).toEqual([5]);
    expect(referenceRule(named, ['P1.0A', 'P1.1']).all.size).toBe(0);
    expect(disciplineDesignator('mp-1.0')).toBe('MP');
  });

  it('say where the strip is counted', () => {
    expect(referenceLabel(strip('P1.0B').reference!)).toBe(
      'Beyond the matchline, counted on P1.0B',
    );
    expect(referenceLabel(strip(null).reference!)).toBe(
      'Beyond the matchline, counted on the sheet that continues the plan',
    );
    expect(referencePlace(strip(null).reference!)).toBe('the sheet that continues the plan');
    expect(referencePlace(fixturesDup.reference!)).toBe('the other plan of these rooms');
    expect(referencePlace(enlarged.reference!)).toBe('P1.1');
  });
});
