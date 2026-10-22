import { describe, expect, it } from 'vitest';

import type { ScaleOut, ViewOut } from '@/api/types';
import { makeSheet } from '@/test/fixtures';

import { scaleSnapshot, scaleUndoRequests } from './scaleUndo';

const scale = (pts_per_ft: number | null, nts = false): ScaleOut => ({
  pts_per_ft,
  text: null,
  source: pts_per_ft ? 'text' : 'none',
  nts,
  confidence: 1,
  warning: null,
});
const view = (id: number, s: ScaleOut): ViewOut => ({
  id,
  bbox: [0, 0, 100, 100],
  title: `View ${id}`,
  number: null,
  kind: 'plan',
  scale: s,
});

describe('scaleUndoRequests', () => {
  it('sets the sheet back, and a view that had its own scale', () => {
    const before = makeSheet({
      scale: scale(9),
      views: [view(1, scale(9)), view(2, scale(18)), view(3, scale(null, true))],
    });
    const after = makeSheet({
      scale: scale(54),
      views: [view(1, scale(54)), view(2, scale(54)), view(3, scale(null, true))],
    });
    expect(scaleUndoRequests(scaleSnapshot(before), after, null)).toEqual([
      { view_id: null, pts_per_ft: 9 },
      { view_id: 2, pts_per_ft: 18 },
    ]);
  });

  it('sets one view back, NTS included', () => {
    const before = makeSheet({ scale: scale(9), views: [view(1, scale(null, true))] });
    const after = makeSheet({ scale: scale(9), views: [view(1, scale(18))] });
    expect(scaleUndoRequests(scaleSnapshot(before), after, 1)).toEqual([
      { view_id: 1, preset: 'NTS' },
    ]);
  });

  it('cannot undo a first-time scale', () => {
    const before = makeSheet({ scale: scale(null), views: [] });
    const after = makeSheet({ scale: scale(18), views: [] });
    expect(scaleUndoRequests(scaleSnapshot(before), after, null)).toBeNull();
  });
});
