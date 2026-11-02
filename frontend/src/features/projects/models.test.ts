import { describe, expect, it } from 'vitest';

import type { ProjectStats, ScaleOut, SheetOut } from '@/api/types';
import { makeDocument, makeProject, makeSheet } from '@/test/fixtures';

import {
  DEFAULT_PROJECT_SORT,
  filterProjects,
  nextSort,
  reviewProgress,
  sortProjects,
  stepName,
  failedSheetsText,
} from './projectsModel';
import {
  architecturalScale,
  fileNamesOf,
  groupSheets,
  hasCounts,
  matchesFilters,
  moveToGroupPatch,
  needsAnalysisAfterMove,
  needsReview,
  scaleChip,
  sharedSheetNumbers,
  sheetGroupKey,
  sheetLabel,
  sheetStatus,
  showImageOnlyBadge,
  viewScaleWarning,
} from './sheetModel';

const scale = (overrides: Partial<ScaleOut> = {}): Pick<SheetOut, 'scale'> => ({
  scale: {
    pts_per_ft: 18,
    text: '1/4" = 1\'-0"',
    source: 'text',
    nts: false,
    confidence: 0.9,
    warning: null,
    ...overrides,
  },
});

describe('sheetGroupKey', () => {
  it('puts plumbing and MEP sheets under plumbing', () => {
    expect(sheetGroupKey(makeSheet({ discipline: 'plumbing' }))).toBe('plumbing');
    expect(sheetGroupKey(makeSheet({ discipline: 'mep', sheet_type: 'riser' }))).toBe('plumbing');
  });

  it('puts mechanical sheets under mechanical', () => {
    expect(sheetGroupKey(makeSheet({ discipline: 'mechanical' }))).toBe('mechanical');
  });

  it('sends non-drawing sheet types to other, whatever the discipline', () => {
    for (const type of ['specs', 'schedule', 'legend', 'cover']) {
      expect(sheetGroupKey(makeSheet({ discipline: 'plumbing', sheet_type: type }))).toBe('other');
    }
  });

  it('keeps a sheet that could not be read out of other sheets, whatever was read of it', () => {
    expect(
      sheetGroupKey(makeSheet({ discipline: 'unknown', status: 'error', is_raster: true })),
    ).toBe('plumbing');
    expect(sheetGroupKey(makeSheet({ discipline: 'mechanical', status: 'error' }))).toBe(
      'mechanical',
    );
    expect(failedSheetsText({ sheets_failed: 2 })).toBe('2 sheets couldn’t be read');
    expect(failedSheetsText({ sheets_failed: 0 })).toBeNull();
    expect(failedSheetsText({})).toBeNull();
  });

  it('sends other trades and unclassified pages to other', () => {
    expect(sheetGroupKey(makeSheet({ discipline: 'architectural' }))).toBe('other');
    expect(sheetGroupKey(makeSheet({ discipline: 'unknown' }))).toBe('other');
  });

  it('keeps image-only piping plans in their discipline but not skipped vector sheets', () => {
    expect(
      sheetGroupKey(makeSheet({ discipline: 'plumbing', status: 'skipped', is_raster: true })),
    ).toBe('plumbing');
    expect(
      sheetGroupKey(makeSheet({ discipline: 'plumbing', status: 'skipped', is_raster: false })),
    ).toBe('other');
  });
});

describe('groupSheets / filters', () => {
  const sheets = [
    makeSheet({ id: 'p1', discipline: 'plumbing' }),
    makeSheet({ id: 'p2', discipline: 'plumbing', reviewed: true }),
    makeSheet({ id: 'm1', discipline: 'mechanical', status: 'analyzing' }),
    makeSheet({ id: 'o1', discipline: 'plumbing', sheet_type: 'legend' }),
    makeSheet({ id: 'p3', discipline: 'plumbing', included: false }),
  ];

  it('groups in server order', () => {
    const groups = groupSheets(sheets);
    expect(groups.plumbing.map((s) => s.id)).toEqual(['p1', 'p2', 'p3']);
    expect(groups.mechanical.map((s) => s.id)).toEqual(['m1']);
    expect(groups.other.map((s) => s.id)).toEqual(['o1']);
  });

  it('flags every included, unreviewed, settled sheet as needing review (Other sheets too)', () => {
    // o1 is listed under Other sheets but counts in the takeoff, like the header's figure.
    expect(sheets.filter(needsReview).map((s) => s.id)).toEqual(['p1', 'o1']);
    expect(needsReview(makeSheet({ sheet_type: 'legend', included: false }))).toBe(false);
  });

  it('filters by discipline and review state', () => {
    const ids = (f: Parameters<typeof matchesFilters>[1]) =>
      sheets.filter((s) => matchesFilters(s, f)).map((s) => s.id);
    expect(ids({ discipline: 'all', needsReviewOnly: false })).toHaveLength(5);
    expect(ids({ discipline: 'mechanical', needsReviewOnly: false })).toEqual(['m1']);
    expect(ids({ discipline: 'plumbing', needsReviewOnly: true })).toEqual(['p1']);
    expect(ids({ discipline: 'mechanical', needsReviewOnly: true })).toEqual([]);
  });
});

describe('moving sheets into a takeoff group', () => {
  it('sets the discipline and turns non-drawing types into plans', () => {
    expect(moveToGroupPatch({ sheet_type: 'riser' }, 'plumbing')).toEqual({
      discipline: 'plumbing',
    });
    expect(moveToGroupPatch({ sheet_type: 'other' }, 'mechanical')).toEqual({
      discipline: 'mechanical',
      sheet_type: 'plan',
    });
    expect(moveToGroupPatch({ sheet_type: 'legend' }, 'plumbing').sheet_type).toBe('plan');
  });

  it('lands the moved sheet in that group', () => {
    const raster = makeSheet({
      discipline: 'unknown',
      sheet_type: 'other',
      status: 'skipped',
      is_raster: true,
    });
    expect(sheetGroupKey({ ...raster, ...moveToGroupPatch(raster, 'plumbing') } as SheetOut)).toBe(
      'plumbing',
    );
  });

  it('re-analyzes only skipped vector sheets', () => {
    expect(needsAnalysisAfterMove({ status: 'skipped', is_raster: false })).toBe(true);
    expect(needsAnalysisAfterMove({ status: 'skipped', is_raster: true })).toBe(false);
    expect(needsAnalysisAfterMove({ status: 'ready', is_raster: false })).toBe(false);
  });
});

describe('labels and chips', () => {
  it('names a sheet without a number by its place in the set, never “Page N”', () => {
    expect(sheetLabel({ sheet_number: 'P1.0A', page_index: 0 })).toBe('P1.0A');
    expect(sheetLabel({ sheet_number: null, page_index: 2 })).toBe('Sheet 3 (unnumbered)');
    expect(sheetLabel({ sheet_number: '  ', page_index: 0 })).toBe('Sheet 1 (unnumbered)');
  });

  it('converts clean points-per-foot values to architectural scales', () => {
    expect(architecturalScale(18)).toBe('1/4" = 1\'-0"');
    expect(architecturalScale(9)).toBe('1/8" = 1\'-0"');
    expect(architecturalScale(13.5)).toBe('3/16" = 1\'-0"');
    expect(architecturalScale(72)).toBe('1" = 1\'-0"');
    expect(architecturalScale(17.3)).toBeNull();
    expect(architecturalScale(0)).toBeNull();
  });

  it('describes the scale of a sheet', () => {
    expect(scaleChip(scale())).toMatchObject({ label: '1/4" = 1\'-0"', tone: 'ok' });
    expect(scaleChip(scale({ nts: true, pts_per_ft: null }))).toMatchObject({
      label: 'NTS',
      tone: 'muted',
    });
    expect(scaleChip(scale({ pts_per_ft: null, text: null }))).toMatchObject({
      label: 'No scale',
      tone: 'warning',
    });
    // Not read yet while the sheet waits for or is in analysis: pending, not a warning.
    for (const status of ['pending', 'analyzing'] as const)
      expect(scaleChip({ ...scale({ pts_per_ft: null, text: null }), status })).toMatchObject({
        label: 'Scale pending',
        tone: 'muted',
      });
    expect(scaleChip({ ...scale({ pts_per_ft: null, text: null }), status: 'ready' }).label).toBe(
      'No scale',
    );
    // A scale already known stays shown during a re-analysis.
    expect(scaleChip({ ...scale(), status: 'analyzing' }).label).toBe('1/4" = 1\'-0"');
    expect(scaleChip(scale({ text: null, source: 'calibrated', pts_per_ft: 17.3 }))).toMatchObject({
      label: 'Calibrated',
      tone: 'ok',
    });
    expect(scaleChip(scale({ text: null, pts_per_ft: 9, source: 'calibrated' })).label).toBe(
      '1/8" = 1\'-0"',
    );
    expect(scaleChip(scale({ source: 'default' })).tone).toBe('warning');
    const halfSize = scaleChip(scale({ warning: 'Printed half size: check the scale' }));
    expect(halfSize).toMatchObject({ tone: 'warning', hint: 'Printed half size: check the scale' });
    // Half-size set: the printed text says 1/4" but the scale in use (measured) is 1/8".
    expect(
      scaleChip(scale({ text: '1/4" = 1\'-0"', pts_per_ft: 9, source: 'measured' })),
    ).toMatchObject({ label: '1/8" = 1\'-0" (measured)', tone: 'ok' });
    expect(scaleChip(scale({ text: '1/4" = 1\'-0"', pts_per_ft: 9 })).label).toBe('1/8" = 1\'-0"');
    // Half-size scan with nothing to measure: estimated from the lettering, not "measured".
    const inferred = scaleChip(scale({ text: '1/4" = 1\'-0"', pts_per_ft: 9, source: 'inferred' }));
    expect(inferred.label).toBe('1/8" = 1\'-0" (estimated)');
    expect(scaleChip(scale({ pts_per_ft: 9, source: 'inferred' })).hint).toMatch(
      /lettering size.*Calibrate to confirm/,
    );
    // The print size is not known: provisional until the estimator confirms it.
    const provisional = scaleChip(
      scale({ pts_per_ft: 9, source: 'inferred', needs_calibration: true, printed_pts_per_ft: 18 }),
    );
    expect(provisional).toMatchObject({ label: '1/8" = 1\'-0" (provisional)', tone: 'warning' });
    // ... once picked (calibrated) it is a plain scale again
    expect(
      scaleChip(scale({ pts_per_ft: 9, source: 'calibrated', printed_pts_per_ft: 18 })),
    ).toMatchObject({ label: '1/8" = 1\'-0"', tone: 'ok' });
  });

  it('flags a view whose numeric scale carries a warning and is not calibrated', () => {
    const view = (over: Partial<ScaleOut>, title: string | null = 'Enlarged plan') => ({
      id: 1,
      bbox: [0, 0, 10, 10] as [number, number, number, number],
      title,
      number: null,
      kind: 'plan' as const,
      scale: { ...scale().scale, ...over },
    });
    const warned = view({ pts_per_ft: 9, warning: 'Looks like a half-size print' });
    // The sheet's own scale is fine; one of its views needs checking.
    const chip = scaleChip({ ...scale(), views: [view({}), warned] as SheetOut['views'] });
    expect(chip).toMatchObject({
      label: '1/4" = 1\'-0"',
      tone: 'warning',
      hint: 'Enlarged plan: Looks like a half-size print',
    });
    expect(viewScaleWarning({ views: [warned] as SheetOut['views'] })).toBe(
      'Enlarged plan: Looks like a half-size print',
    );
    // Calibrated, not to scale, or without a numeric scale: nothing to flag.
    for (const over of [
      { warning: 'x', source: 'calibrated' as const },
      { warning: 'x', nts: true },
      { warning: 'x', pts_per_ft: null },
    ]) {
      const views = [view(over)] as SheetOut['views'];
      expect(viewScaleWarning({ views })).toBeNull();
      expect(scaleChip({ ...scale(), views }).tone).toBe('ok');
    }
  });

  it('labels sheet status, with image-only pages called out', () => {
    expect(sheetStatus({ status: 'pending', is_raster: false }).label).toBe('Waiting to start');
    expect(sheetStatus({ status: 'analyzing', is_raster: false }).kind).toBe('analyzing');
    expect(sheetStatus({ status: 'ready', is_raster: false }).label).toBe('Ready');
    expect(sheetStatus({ status: 'error', is_raster: false })).toMatchObject({
      tone: 'danger',
      label: 'Analysis failed',
    });
    expect(sheetStatus({ status: 'skipped', is_raster: true }).label).toBe('Scanned');
    expect(sheetStatus({ status: 'skipped', is_raster: false }).label).toBe('Not analyzed');
    // A riser diagram isn't analyzed on purpose: no "Not analyzed" badge (its type says it).
    expect(sheetStatus({ status: 'skipped', is_raster: false, sheet_type: 'riser' }).kind).toBe(
      'riser-diagram',
    );
    expect(showImageOnlyBadge({ status: 'skipped', is_raster: true })).toBe(false);
    expect(showImageOnlyBadge({ status: 'ready', is_raster: true })).toBe(true);
  });

  it('shows counts for analyzed sheets or sheets with hand-drawn items', () => {
    const empty = { pipes: 0, fittings: 0, fixtures: 0, pipe_ft: 0, existing_pipe_ft: 0 };
    expect(hasCounts({ status: 'ready', counts: empty })).toBe(true);
    expect(hasCounts({ status: 'skipped', counts: empty })).toBe(false);
    expect(hasCounts({ status: 'skipped', counts: { ...empty, pipes: 2 } })).toBe(true);
  });
});

describe('projects list', () => {
  const projects = [
    makeProject({
      id: 'a',
      name: 'Redwood Elementary',
      client: 'Acme Mechanical',
      updated_at: '2026-10-20T10:00:00Z',
    }),
    makeProject({
      id: 'b',
      name: 'Café Renovation',
      client: null,
      updated_at: '2026-10-21T09:00:00',
    }),
    makeProject({
      id: 'c',
      name: 'Bldg 10 Tenant',
      client: 'Northwind',
      updated_at: '2026-10-19T09:00:00Z',
    }),
  ];

  it('searches name and client, every word, ignoring case and accents', () => {
    expect(filterProjects(projects, '').map((p) => p.id)).toEqual(['a', 'b', 'c']);
    expect(filterProjects(projects, 'acme').map((p) => p.id)).toEqual(['a']);
    expect(filterProjects(projects, 'cafe').map((p) => p.id)).toEqual(['b']);
    expect(filterProjects(projects, 'redwood acme').map((p) => p.id)).toEqual(['a']);
    expect(filterProjects(projects, 'redwood north')).toEqual([]);
  });

  it('sorts by each column with naive dates read as UTC', () => {
    const ids = (s: Parameters<typeof sortProjects>[1]) =>
      sortProjects(projects, s).map((p) => p.id);
    expect(ids(DEFAULT_PROJECT_SORT)).toEqual(['b', 'a', 'c']);
    expect(ids({ key: 'name', dir: 'asc' })).toEqual(['c', 'b', 'a']);
  });

  it('toggles sort direction on the same column', () => {
    expect(nextSort({ key: 'name', dir: 'asc' }, 'name')).toEqual({ key: 'name', dir: 'desc' });
    expect(nextSort({ key: 'name', dir: 'asc' }, 'pipe')).toEqual({ key: 'pipe', dir: 'desc' });
    expect(nextSort(DEFAULT_PROJECT_SORT, 'name')).toEqual({ key: 'name', dir: 'asc' });
  });

  it('measures review progress against the included sheets, like the Takeoff tab', () => {
    const stats = makeProject().stats;
    expect(
      reviewProgress({
        ...stats,
        sheets: 18,
        sheets_analyzed: 12,
        sheets_included: 12,
        sheets_included_reviewed: 3,
      }),
    ).toMatchObject({ reviewed: 3, base: 12, fraction: 0.25, complete: false });
    // Image-only set taken off by hand: nothing analyzed, every included sheet counts.
    expect(
      reviewProgress({
        ...stats,
        sheets: 18,
        sheets_analyzed: 0,
        sheets_included: 18,
        sheets_included_reviewed: 9,
      }),
    ).toMatchObject({ base: 18, fraction: 0.5 });
    expect(
      reviewProgress({ ...stats, sheets: 0, sheets_included: 0, sheets_included_reviewed: 0 }),
    ).toMatchObject({ base: 0, fraction: 0, complete: false });
  });

  it('never lets reviews on excluded sheets raise progress', () => {
    const stats = makeProject().stats;
    // Redwood: 5 plans analyzed, 11 included; cover, legend and scans ticked too.
    const p = reviewProgress({
      ...stats,
      sheets: 18,
      sheets_analyzed: 5,
      sheets_reviewed: 15,
      sheets_included: 11,
      sheets_included_reviewed: 8,
    });
    expect(p).toMatchObject({ reviewed: 8, base: 11, complete: false });
    expect(p.fraction).toBeCloseTo(8 / 11);
    expect(
      reviewProgress({ ...stats, sheets_included: 4, sheets_included_reviewed: 4 }).complete,
    ).toBe(true);
  });

  it('falls back to analyzed sheets when the server sends no included counts', () => {
    const { sheets_included: _a, sheets_included_reviewed: _b, ...old } = makeProject().stats;
    const p = reviewProgress({
      ...old,
      sheets: 18,
      sheets_analyzed: 5,
      sheets_reviewed: 11,
    } as ProjectStats);
    // Capped at the base: never "11 of 5".
    expect(p).toMatchObject({ reviewed: 5, base: 5 });
  });
});

describe('sharedSheetNumbers', () => {
  const names = fileNamesOf([
    makeDocument({ id: 'a', filename: 'Set rev A.pdf' }),
    makeDocument({ id: 'b', filename: 'Set rev B.pdf' }),
    makeDocument({ id: 'c', filename: 'Set rev A.pdf' }),
  ]);

  it('names the file of each sheet whose number appears in another file', () => {
    const shared = sharedSheetNumbers(
      [
        makeSheet({ id: '1', document_id: 'a', sheet_number: 'P1.0A' }),
        makeSheet({ id: '2', document_id: 'a', sheet_number: 'P1.0B' }),
        makeSheet({ id: '3', document_id: 'b', sheet_number: ' P1.0A ' }),
      ],
      names,
    );
    expect([...shared.keys()]).toEqual(['1', '3']);
    expect(shared.get('1')).toEqual({
      source: 'Set rev A.pdf',
      suffix: ' (Set rev A.pdf)',
      countedTwice: true,
    });
    expect(shared.get('3')?.source).toBe('Set rev B.pdf');
  });

  it('numbers the files when their names match, and the pages within one file', () => {
    const sameName = sharedSheetNumbers(
      [
        makeSheet({ id: '1', document_id: 'a', sheet_number: 'P1' }),
        makeSheet({ id: '2', document_id: 'c', sheet_number: 'P1', included: false }),
      ],
      names,
    );
    expect(sameName.get('1')).toEqual({
      source: 'Set rev A.pdf (file 1)',
      suffix: ' (file 1)',
      countedTwice: false,
    });
    expect(sameName.get('2')?.suffix).toBe(' (file 2)');

    const sameFile = sharedSheetNumbers(
      [
        makeSheet({ id: '1', document_id: 'a', sheet_number: 'P1', page_index: 0 }),
        makeSheet({ id: '2', document_id: 'a', sheet_number: 'P1', page_index: 4 }),
      ],
      names,
    );
    expect(sameFile.get('2')).toMatchObject({ source: 'Sheet 5 of Set rev A.pdf', suffix: ' #2' });
  });

  it('leaves unique numbers alone', () => {
    expect(
      sharedSheetNumbers(
        [makeSheet({ id: '1', sheet_number: 'P1' }), makeSheet({ id: '2', sheet_number: null })],
        names,
      ).size,
    ).toBe(0);
  });
});

describe('stepName', () => {
  it('keeps the step and drops its running count', () => {
    expect(stepName('Reading the text, 3 of 7 sheets done')).toBe('Reading the text');
    expect(stepName('Detecting pipes on P1.0A (7 of 18)')).toBe('Detecting pipes on P1.0A');
    expect(stepName('Opening the drawing set…')).toBe('Opening the drawing set');
    expect(stepName(null)).toBeNull();
    expect(stepName('')).toBeNull();
  });
});
