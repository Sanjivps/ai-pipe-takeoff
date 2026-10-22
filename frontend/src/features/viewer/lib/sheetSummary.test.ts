import { describe, expect, it } from 'vitest';

import type { ViewOut } from '@/api/types';
import { makePipe, makeSheet, makeSheetDetail } from '@/test/fixtures';
import { referenceRule } from '@/lib/referenceViews';

import { emptySheetNote, SHEET_FAILED_CHECK, sheetChecks, systemRows } from './sheetSummary';

const view = (id: number, over: Partial<ViewOut> = {}): ViewOut => ({
  id,
  bbox: [0, 0, 100, 100],
  title: null,
  number: null,
  kind: 'plan',
  scale: makeSheet().scale,
  ...over,
});

describe('systemRows', () => {
  it('counts only the pipe the takeoff counts; reference and riser pipe is set apart', () => {
    const sheet = makeSheet({
      sheet_number: 'P1.0',
      views: [
        view(1, {
          reference: { kind: 'enlarged', sheet: 'P1.1', view: null, items: 'all', note: '' },
        }),
        view(2, { kind: 'riser' }),
        view(3),
      ],
    });
    const detail = makeSheetDetail({
      sheet,
      pipes: [
        makePipe({ id: 'a', system: 'SAN', length_ft: 10, view_id: 1 }),
        makePipe({ id: 'b', system: 'SAN', length_ft: 5, view_id: 2 }),
        makePipe({ id: 'c', system: 'SAN', length_ft: 7, view_id: 3 }),
        makePipe({ id: 'd', system: 'SAN', length_ft: 3, view_id: 3, existing: true }),
        // Drawn by hand inside a reference view: it counts.
        makePipe({ id: 'e', system: 'SAN', length_ft: 2, view_id: 1, source: 'manual' }),
      ],
      fittings: [],
      fixtures: [],
    });
    const [san] = systemRows(detail, referenceRule(sheet, ['P1.0', 'P1.1']));
    expect(san).toMatchObject({ feet: 9, existingFeet: 3, referenceFeet: 15 });
    // P1.1 left out of the takeoff: the enlarged area counts here (the riser view still doesn't).
    const [own] = systemRows(detail, referenceRule(sheet, ['P1.0']));
    expect(own).toMatchObject({ feet: 19, referenceFeet: 5 });
  });
});

describe('sheetChecks', () => {
  it('rewrites analysis warnings and drops notices shown elsewhere', () => {
    const sheet = makeSheet({
      sheet_type: 'riser',
      warnings: [
        'This sheet has too little drawn linework to analyze automatically. Take it off with the manual tools.',
        'Not analyzed automatically: this is a riser diagram. Vertical pipe is counted from the plans’ riser notes and floor elevations.',
        '1 VENT label sits on a line style that was not recognized as pipe (0.50 pt solid #7a7a7a). If it is piping, set it in the Layers panel.',
      ],
    });
    expect(sheetChecks(sheet)).toEqual([
      '1 VENT label sits on a line style that was not recognized as pipe (a thin solid gray line). If it is piping, set its line style in Line styles.',
    ]);
  });

  it('leaves the scanned-sheet notices to the banner, once', () => {
    const empty =
      'Too little linework was found on this scanned sheet to trace it automatically. Take it off with the manual tools.';
    const failed =
      'This scanned sheet could not be traced automatically. Calibrate the scale and take it off with the manual tools.';
    const imageOnly =
      'This is an image-only (scanned) sheet, so it can’t be analyzed automatically. Calibrate the scale and take it off with the manual tools.';
    const skipped =
      'Not analyzed automatically: this looks like a cover sheet. If it has piping to take off, list it under Plumbing or Mechanical on the Sheets tab.';
    const scan = makeSheet({
      is_raster: true,
      has_vector: false,
      warnings: [empty, failed, imageOnly],
    });
    expect(sheetChecks(scan)).toEqual([]);
    // Left out of the takeoff: the banner says so, the check would repeat it.
    expect(sheetChecks({ ...scan, included: false, warnings: [skipped, empty] })).toEqual([]);
    // A vector sheet keeps its notes: there is no banner to carry them.
    expect(sheetChecks(makeSheet({ included: false, warnings: [skipped] }))).toHaveLength(1);
  });

  it('lists notes about reference-only areas after the things to fix', () => {
    const sheet = makeSheet({
      warnings: ['This area is drawn enlarged on sheet P1.1.', '1 pipe run has no size.'],
    });
    expect(sheetChecks(sheet)).toEqual([
      '1 pipe run has no size.',
      'This area is drawn enlarged on sheet P1.1.',
    ]);
  });

  it('lists a failed analysis first, never filtered, in the viewer’s words', () => {
    const sheet = makeSheet({
      status: 'error',
      scale: { ...makeSheet().scale, warning: 'Check the scale.' },
      warnings: [
        '1 pipe run has no size.',
        'Automatic analysis failed on this sheet. You can still take it off manually or try Re-analyze.',
      ],
    });
    expect(sheetChecks(sheet)).toEqual([
      'Automatic analysis failed on this sheet. You can still take it off manually or re-analyze it from More actions.',
      '1 pipe run has no size.',
    ]);
  });

  it('says a failed sheet failed even when the analysis left no note', () => {
    expect(sheetChecks(makeSheet({ status: 'error', warnings: [] }))).toEqual([SHEET_FAILED_CHECK]);
  });
});

describe('sheetChecks with live pipe gaps', () => {
  it('replaces the analysis tally with the pipe this sheet counts, and drops it at zero', () => {
    const sheet = makeSheet({
      warnings: [
        '2 pipes have no size. Review them and set the size.',
        '1 pipe has no system. Review it and set the system.',
      ],
    });
    expect(sheetChecks(sheet, { noSize: 0, noSystem: 0 })).toEqual([]);
    expect(sheetChecks(sheet, { noSize: 1, noSystem: 0 })).toEqual([
      '1 pipe has no size. Review it and set the size.',
    ]);
    // Without live counts the analysis's lines stay.
    expect(sheetChecks(sheet)).toHaveLength(2);
  });
});

describe('emptySheetNote', () => {
  it('says why a riser diagram or a sheet out of the takeoff stays empty', () => {
    expect(emptySheetNote(makeSheet({ sheet_type: 'riser' }))?.detail).toBe(
      'Nothing to draw here.',
    );
    expect(emptySheetNote(makeSheet({ included: false }))?.title).toBe('Not in the takeoff.');
    expect(emptySheetNote(makeSheet())).toBeNull();
  });
});
