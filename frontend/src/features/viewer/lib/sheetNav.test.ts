import { describe, expect, it } from 'vitest';

import { makeSheet } from '@/test/fixtures';

import { adjacentSheets, sheetSequence } from './sheetNav';

const cover = makeSheet({ id: 'g0', sheet_type: 'cover', discipline: 'other', status: 'skipped' });
const legend = makeSheet({ id: 'mp', sheet_type: 'legend', discipline: 'mep', status: 'skipped' });
const p1 = makeSheet({ id: 'p1', discipline: 'plumbing', sheet_type: 'plan' });
const m1 = makeSheet({ id: 'm1', discipline: 'mechanical', sheet_type: 'plan' });
const p2 = makeSheet({ id: 'p2', discipline: 'plumbing', sheet_type: 'enlarged_plan' });
const sheets = [cover, legend, p1, m1, p2];

describe('sheet paging', () => {
  it('pages through takeoff sheets in sheet-list order, skipping other sheets', () => {
    expect(sheetSequence(sheets, 'p1').map((s) => s.id)).toEqual(['p1', 'p2', 'm1']);
    expect(adjacentSheets(sheets, 'p1')).toEqual({ prev: undefined, next: p2 });
    expect(adjacentSheets(sheets, 'm1')).toEqual({ prev: p2, next: undefined });
  });

  it('includes other sheets when one of them is open, or when there is nothing else', () => {
    expect(adjacentSheets(sheets, 'g0')).toEqual({ prev: m1, next: legend });
    const scans = [cover, legend];
    expect(adjacentSheets(scans, 'g0').next).toBe(legend);
  });
});
