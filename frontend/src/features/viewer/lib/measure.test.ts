import { describe, expect, it } from 'vitest';

import type { ScaleOut, ViewOut } from '@/api/types';
import { makeSheet } from '@/test/fixtures';

import {
  calibrationPtsPerFt,
  describeScale,
  formatLengthFtIn,
  formatPipeLength,
  halfSizeFormat,
  lengthFtAt,
  lengthIsProvisional,
  presetFor,
  printSizeChoices,
  scaleIsProvisional,
  scaleNeedsAttention,
  SCALE_PRESETS,
  scaleAt,
  sheetHasProvisionalScale,
  viewAt,
} from './measure';

const scale = (pts: number | null, nts = false) => ({
  pts_per_ft: pts,
  text: null,
  source: 'text' as const,
  nts,
  confidence: 1,
  warning: null,
});

const plan: ViewOut = {
  id: 1,
  bbox: [0, 0, 600, 600],
  title: 'Plan',
  number: '1',
  kind: 'plan',
  scale: scale(18),
};
const detail: ViewOut = {
  id: 2,
  bbox: [400, 400, 550, 550],
  title: 'Enlarged',
  number: '2',
  kind: 'detail',
  scale: scale(36),
};
const riser: ViewOut = {
  id: 3,
  bbox: [700, 0, 1000, 500],
  title: 'Riser',
  number: '3',
  kind: 'riser',
  scale: scale(null, true),
};

describe('scaleAt', () => {
  const sheet = makeSheet({ scale: scale(9), views: [plan, detail, riser] });

  it('uses the smallest containing view', () => {
    expect(viewAt(sheet.views, [450, 450])?.id).toBe(2);
    expect(scaleAt(sheet, [450, 450]).ptsPerFt).toBe(36);
    expect(scaleAt(sheet, [100, 100])).toMatchObject({ ptsPerFt: 18, from: 'view' });
  });

  it('returns no length in NTS views', () => {
    expect(scaleAt(sheet, [800, 100])).toMatchObject({ ptsPerFt: null, nts: true });
  });

  it('falls back to the sheet scale outside views', () => {
    expect(scaleAt(sheet, [1100, 700])).toMatchObject({ ptsPerFt: 9, from: 'sheet' });
  });

  it('reports none when nothing is known', () => {
    const bare = makeSheet({ scale: scale(null), views: [] });
    expect(scaleAt(bare, [1, 1])).toMatchObject({ ptsPerFt: null, from: 'none' });
  });
});

describe('lengths', () => {
  const sheet = makeSheet({ scale: scale(18), views: [] });

  it('computes polyline length in feet', () => {
    expect(
      lengthFtAt(sheet, [
        [0, 0],
        [180, 0],
        [180, 90],
      ]),
    ).toBeCloseTo(15, 9);
    expect(lengthFtAt(sheet, [[0, 0]])).toBeNull();
  });

  it('formats feet-inches', () => {
    expect(formatLengthFtIn(15)).toBe('15\'-0"');
    expect(formatLengthFtIn(12.5)).toBe('12\'-6"');
    expect(formatLengthFtIn(0.25)).toBe('0\'-3"');
    expect(formatLengthFtIn(null)).toBe('—');
  });

  it('calibrates points per foot', () => {
    expect(calibrationPtsPerFt([0, 0], [180, 0], 10)).toBe(18);
    expect(calibrationPtsPerFt([0, 0], [0, 0], 10)).toBeNull();
    expect(calibrationPtsPerFt([0, 0], [10, 0], 0)).toBeNull();
    expect(calibrationPtsPerFt([0, 0], [10, 0], Number.NaN)).toBeNull();
  });
});

describe('scale presets', () => {
  it('cover 1/16" through 1" and match the server labels', () => {
    expect(SCALE_PRESETS.map((p) => p.ptsPerFt)).toEqual([4.5, 6.75, 9, 13.5, 18, 27, 36, 54, 72]);
    expect(SCALE_PRESETS[4]?.label).toBe('1/4" = 1\'-0"');
  });

  it('describes a value as a preset or a ratio', () => {
    expect(presetFor(18.05)?.label).toBe('1/4" = 1\'-0"');
    expect(describeScale(9)).toBe('1/8" = 1\'-0"');
    expect(describeScale(7.2)).toBe('1" = 10\'-0"');
    expect(describeScale(null)).toBeNull();
    expect(describeScale(0)).toBeNull();
  });
});

describe('halfSizeFormat', () => {
  it('recognizes 11x17 and friends in either orientation, mirroring the server', () => {
    expect(halfSizeFormat(1224, 792)).toBe('11×17');
    expect(halfSizeFormat(792, 1224)).toBe('11×17');
    expect(halfSizeFormat(1296, 864)).toBe('12×18');
    expect(halfSizeFormat(1512, 1080)).toBe('15×21');
  });

  it('rejects full-size sheets and junk', () => {
    expect(halfSizeFormat(2592, 1728)).toBeNull(); // 24x36
    expect(halfSizeFormat(3024, 2160)).toBeNull(); // 30x42
    expect(halfSizeFormat(0, 792)).toBeNull();
    expect(halfSizeFormat(Number.NaN, 792)).toBeNull();
  });
});

describe('scaleNeedsAttention', () => {
  const scale = (over: Partial<ScaleOut> = {}): ScaleOut => ({
    pts_per_ft: 18,
    text: '1/4" = 1\'-0"',
    source: 'text',
    nts: false,
    confidence: 0.9,
    warning: null,
    ...over,
  });
  const view = (s: ScaleOut): ViewOut => ({
    id: 1,
    bbox: [0, 0, 10, 10],
    title: 'A',
    number: null,
    kind: 'plan',
    scale: s,
  });

  it('flags a view whose scale has a warning that was not calibrated', () => {
    expect(
      scaleNeedsAttention({ scale: scale(), views: [view(scale({ warning: 'Half size?' }))] }),
    ).toBe(true);
    expect(
      scaleNeedsAttention({
        scale: scale(),
        views: [view(scale({ warning: 'Half size?', source: 'calibrated' }))],
      }),
    ).toBe(false);
    expect(scaleNeedsAttention({ scale: scale(), views: [view(scale())] })).toBe(false);
  });

  it('does not flag a riser sheet without a scale', () => {
    const none = scale({ pts_per_ft: null, text: null, source: 'none' });
    expect(scaleNeedsAttention({ scale: none, sheet_type: 'plan' })).toBe(true);
    expect(scaleNeedsAttention({ scale: none, sheet_type: 'riser' })).toBe(false);
  });
});

describe('provisional scales (print size not known)', () => {
  const sizes = [
    { label: 'Full size (11 × 17)', factor: 1 },
    { label: 'Half size (22 × 34)', factor: 0.5 },
  ];
  const guess: ScaleOut = {
    ...scale(9),
    source: 'inferred',
    needs_calibration: true,
    printed_pts_per_ft: 18,
    print_sizes: sizes,
  };
  const view = (id: number, s: ScaleOut, reference = false): ViewOut => ({
    id,
    bbox: [0, 0, 600, 600],
    title: 'PLAN',
    number: null,
    kind: 'plan',
    scale: s,
    reference: reference
      ? {
          kind: 'enlarged',
          sheet: 'P1.1',
          view: null,
          items: 'all',
          note: 'Drawn enlarged on P1.1.',
        }
      : null,
  });

  it('is provisional until calibrated, never when not to scale', () => {
    expect(scaleIsProvisional(guess)).toBe(true);
    expect(scaleIsProvisional({ ...guess, source: 'calibrated' })).toBe(false);
    expect(scaleIsProvisional({ ...guess, nts: true })).toBe(false);
    expect(scaleIsProvisional(scale(9))).toBe(false);
    expect(scaleIsProvisional(null)).toBe(false);
  });

  it('marks the lengths measured with a provisional view or sheet scale', () => {
    const sheet = makeSheet({ scale: scale(18), views: [view(1, guess), view(2, scale(18))] });
    expect(lengthIsProvisional(sheet, { view_id: 1, length_ft: 12 })).toBe(true);
    expect(lengthIsProvisional(sheet, { view_id: 2, length_ft: 12 })).toBe(false);
    expect(lengthIsProvisional(sheet, { view_id: null, length_ft: 12 })).toBe(false);
    expect(lengthIsProvisional(sheet, { view_id: 1, length_ft: null })).toBe(false);
    // no view: the sheet's scale
    expect(lengthIsProvisional(makeSheet({ scale: guess }), { view_id: null, length_ft: 3 })).toBe(
      true,
    );
    expect(formatPipeLength(12.25, true)).toBe(`≈ ${formatLengthFtIn(12.25)}`);
    expect(formatPipeLength(12.25, false)).toBe(formatLengthFtIn(12.25));
    expect(formatPipeLength(null, true)).toBe(formatLengthFtIn(null));
  });

  it('flags the sheet for a counted view only', () => {
    expect(sheetHasProvisionalScale(makeSheet({ views: [view(1, guess)] }))).toBe(true);
    expect(sheetHasProvisionalScale(makeSheet({ views: [view(1, guess, true)] }))).toBe(false);
    expect(sheetHasProvisionalScale(makeSheet({ scale: guess }))).toBe(true);
  });

  it('lists the print sizes with the scale each gives, and the one picked', () => {
    const open = printSizeChoices(makeSheet({ scale: guess, views: [] }));
    expect(open.provisional).toBe(true);
    expect(open.current).toBeNull();
    expect(open.choices.map((c) => [c.label, c.ptsPerFt])).toEqual([
      ['Full size (11 × 17)', 18],
      ['Half size (22 × 34)', 9],
    ]);
    const picked = printSizeChoices(
      makeSheet({ scale: { ...guess, source: 'calibrated', needs_calibration: false } }),
    );
    expect(picked).toMatchObject({ provisional: false, current: 0.5 });
    expect(printSizeChoices(makeSheet()).choices).toEqual([]);
  });
});
