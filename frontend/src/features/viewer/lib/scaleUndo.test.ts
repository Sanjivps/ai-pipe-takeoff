import { describe, expect, it } from 'vitest';

import type { ScaleOut, ViewOut } from '@/api/types';
import { makeSheet } from '@/test/fixtures';

import { scaleRestoreRequest, scaleSnapshot } from './scaleUndo';

const scale = (
  pts_per_ft: number | null,
  nts = false,
  warning: string | null = null,
): ScaleOut => ({
  pts_per_ft,
  text: null,
  source: pts_per_ft ? 'text' : 'none',
  nts,
  confidence: 1,
  warning,
});
const view = (id: number, s: ScaleOut): ViewOut => ({
  id,
  bbox: [0, 0, 100, 100],
  title: `View ${id}`,
  number: null,
  kind: 'plan',
  scale: s,
});

describe('scaleRestoreRequest', () => {
  it('puts back the sheet, every view and the warnings exactly as they were', () => {
    const warning = 'This page is 11x17, which is often a half-size print.';
    const before = makeSheet({
      scale: scale(9, false, warning),
      views: [view(1, scale(9)), view(2, scale(18)), view(3, scale(null, true))],
      warnings: [warning],
    });
    expect(scaleRestoreRequest(scaleSnapshot(before))).toEqual({
      scale: scale(9, false, warning),
      views: [
        { id: 1, scale: scale(9) },
        { id: 2, scale: scale(18) },
        { id: 3, scale: scale(null, true) },
      ],
      warnings: [warning],
    });
  });

  it('can put back "no scale" (a first scale is undoable too)', () => {
    const before = makeSheet({ scale: scale(null), views: [], warnings: [] });
    expect(scaleRestoreRequest(scaleSnapshot(before))).toEqual({
      scale: scale(null),
      views: [],
      warnings: [],
    });
  });

  it('is a copy: later changes to the sheet do not reach the snapshot', () => {
    const sheet = makeSheet({ scale: scale(9), views: [view(1, scale(9))], warnings: ['w'] });
    const snap = scaleSnapshot(sheet);
    sheet.scale.pts_per_ft = 54;
    sheet.views[0]!.scale.pts_per_ft = 54;
    sheet.warnings.length = 0;
    const req = scaleRestoreRequest(snap);
    expect(req.scale.pts_per_ft).toBe(9);
    expect(req.views[0]!.scale.pts_per_ft).toBe(9);
    expect(req.warnings).toEqual(['w']);
  });
});
