import { describe, expect, it } from 'vitest';

import type { ViewOut } from '@/api/types';
import { referenceRule } from '@/lib/referenceViews';
import { makeFitting, makeFixture, makePipe, makeSheetDetail } from '@/test/fixtures';

import { buildReviewQueue } from './review';
import { countsInTakeoff, notCountedReason, takeoffScope } from './takeoffScope';

const view = (id: number, extra: Partial<ViewOut> = {}): ViewOut => ({
  id,
  bbox: [0, 0, 100, 100],
  title: null,
  number: null,
  kind: 'plan',
  scale: {
    pts_per_ft: 18,
    text: '1/4" = 1\'-0"',
    source: 'text',
    nts: false,
    confidence: 0.9,
    warning: null,
  },
  ...extra,
});

describe('countsInTakeoff', () => {
  const views = [
    view(1),
    view(2, { kind: 'riser' }),
    view(3, {
      reference: {
        kind: 'duplicate',
        sheet: null,
        view: 1,
        items: 'fixtures',
        tags: ['WC'],
        note: '',
      },
    }),
  ];
  const scope = takeoffScope(
    views,
    referenceRule({ sheet_number: 'P1.0', views }, ['P1.0']),
    false,
  );
  const flagged = { system: 'UNKNOWN' };

  it('keeps riser-view and excluded existing items out of the review queue', () => {
    const counted = makePipe({ ...flagged, view_id: 1 });
    const detail = makeSheetDetail({
      pipes: [
        counted,
        makePipe({ ...flagged, view_id: 2 }), // riser diagram: repeats the plans
        makePipe({ ...flagged, view_id: 1, existing: true }), // existing work is left out
        makePipe({ ...flagged, view_id: 1, length_ft: null }), // not measured
      ],
      fittings: [
        makeFitting({ ...flagged, view_id: 2 }),
        makeFitting({ ...flagged, type: 'riser' }), // its vertical pipe is derived
        makeFitting({ ...flagged, source: 'detector', view_id: 2 }), // a suggestion on the riser
      ],
      fixtures: [
        makeFixture({ type: 'other', tag: 'WC', view_id: 3 }), // repeats on the other plan
      ],
    });
    const queue = buildReviewQueue(detail, 1000, (e) => countsInTakeoff(e, scope));
    expect(queue).toEqual([`pipe:${counted.id}`]);
  });

  it('counts hand-placed items, suggestions and, when the project includes it, existing work', () => {
    expect(
      countsInTakeoff({ kind: 'pipe', item: makePipe({ view_id: 2, source: 'manual' }) }, scope),
    ).toBe(true);
    const existing = { kind: 'pipe', item: makePipe({ existing: true }) } as const;
    expect(countsInTakeoff(existing, scope)).toBe(false);
    expect(countsInTakeoff(existing, { ...scope, includeExisting: true })).toBe(true);
    // a suggestion waits for accept or dismiss, like the takeoff's review count
    const suggestion = makeFixture({ type: 'floor_drain', source: 'detector', tag: null });
    expect(countsInTakeoff({ kind: 'fixture', item: suggestion }, scope)).toBe(true);
    expect(
      countsInTakeoff({ kind: 'fixture', item: makeFixture({ tag: 'LAV', view_id: 3 }) }, scope),
    ).toBe(true);
  });
});

describe('riser-diagram items the takeoff counts', () => {
  it('puts the drop marks and riser-only fittings of a single-storey job in the queue', () => {
    const views = [view(1), view(2, { kind: 'riser' })];
    const drop = makeFitting({ type: 'riser', view_id: 2, confidence: 0.5 });
    const riserOnly = makeFitting({ type: 'tee', view_id: 2, system: 'UNKNOWN' });
    const repeat = makeFitting({ type: 'tee', view_id: 2, system: 'UNKNOWN' }); // shown on a plan
    const scope = takeoffScope(views, undefined, false, [drop.id, riserOnly.id]);
    const detail = makeSheetDetail({ fittings: [drop, riserOnly, repeat] });
    const queue = buildReviewQueue(detail, 1000, (e) => countsInTakeoff(e, scope));
    expect([...queue].sort()).toEqual([`fitting:${drop.id}`, `fitting:${riserOnly.id}`].sort());
    expect(notCountedReason({ kind: 'fitting', item: riserOnly }, scope)).toBeNull();
    expect(notCountedReason({ kind: 'fitting', item: repeat }, scope)).toMatch(/riser diagram/);
    // without the server's list (an older server) the diagram repeats the plans, as before
    expect(countsInTakeoff({ kind: 'fitting', item: riserOnly }, takeoffScope(views, undefined, false))).toBe(
      false,
    );
  });
});

describe('notCountedReason', () => {
  it('says why a non-reference item is left out', () => {
    const scope = takeoffScope([], undefined, false);
    expect(notCountedReason({ kind: 'pipe', item: makePipe({ existing: true }) }, scope)).toMatch(
      /Existing work/,
    );
    expect(notCountedReason({ kind: 'pipe', item: makePipe({ length_ft: null }) }, scope)).toMatch(
      /no measured length/,
    );
    expect(notCountedReason({ kind: 'pipe', item: makePipe() }, scope)).toBeNull();
  });
});
