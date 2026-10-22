import { describe, expect, it } from 'vitest';

import { makeFitting, makeFixture, makePipe } from '@/test/fixtures';

import {
  buildReviewQueue,
  DISPLAY_STATUS_ORDER,
  displayStatus,
  isSuggestion,
  parseSizeInches,
  reviewReasonLabels,
  reviewReasons,
  stepReviewQueue,
} from './review';

describe('reviewReasons', () => {
  it('flags pipes without size, unknown system, or low confidence', () => {
    expect(reviewReasons({ kind: 'pipe', item: makePipe() })).toEqual([]);
    expect(reviewReasons({ kind: 'pipe', item: makePipe({ size_in: null }) })).toEqual(['no-size']);
    const inferred = makePipe({ size_in: 2, notes: 'size from an identical labeled branch' });
    expect(reviewReasons({ kind: 'pipe', item: inferred })).toEqual(['inferred-size']);
    // Once the estimator touched it, the inferred size is theirs.
    expect(reviewReasons({ kind: 'pipe', item: { ...inferred, status: 'edited' } })).toEqual([]);
    expect(reviewReasons({ kind: 'pipe', item: makePipe({ system: 'UNKNOWN' }) })).toEqual([
      'unknown-system',
    ]);
    expect(reviewReasons({ kind: 'pipe', item: makePipe({ confidence: 0.4 }) })).toEqual([
      'low-confidence',
    ]);
  });

  it('names a fixture-schedule size mismatch as the reason, with both sizes', () => {
    const item = makePipe({
      system: 'SAN',
      size_in: 3,
      confidence: 0.55, // lowered by the schedule check to flag the pipe
      notes: 'Fixture schedule: WCO SAN 4"; drawn 3". Check the branch size.',
    });
    expect(reviewReasons({ kind: 'pipe', item })).toEqual(['schedule-mismatch']);
    expect(reviewReasonLabels({ kind: 'pipe', item })).toEqual([
      'Size differs from the fixture schedule: 4" scheduled, 3" drawn',
    ]);
    const onSheet = makePipe({
      size_in: 1.5,
      notes: 'size from the main; Schedule P0.1: L-1 W 1-1/2"; drawn 2". Check the branch size.',
    });
    expect(reviewReasonLabels({ kind: 'pipe', item: onSheet })).toContain(
      'Size differs from the fixture schedule: 1-1/2" scheduled, 2" drawn',
    );
    // Current wording: the schedule's sheet in brackets, the system by its name.
    const named = makePipe({
      size_in: 0.75,
      notes:
        'Fixture schedule (P2.0): WC Domestic Cold Water 1"; drawn 3/4". Check the branch size.',
    });
    expect(reviewReasonLabels({ kind: 'pipe', item: named })).toContain(
      'Size differs from the fixture schedule: 1" scheduled, 3/4" drawn',
    );
  });

  it('resolves a schedule mismatch once the size is changed, never as “unclear”', () => {
    const item = makePipe({
      system: 'SAN',
      size_in: 3,
      confidence: 0.55, // lowered by the schedule check to flag the pipe
      notes: 'Fixture schedule (P2.0): WC Sanitary / Waste 4"; drawn 3". Check the branch size.',
    });
    expect(reviewReasons({ kind: 'pipe', item })).toEqual(['schedule-mismatch']);
    // The size was changed from the drawn 3": nothing left to review, shown as edited.
    const resized = { ...item, size_in: 4, status: 'edited' as const };
    expect(reviewReasons({ kind: 'pipe', item: resized })).toEqual([]);
    expect(displayStatus({ kind: 'pipe', item: resized })).toBe('edited');
    // Only the system was edited, the size is still the drawn 3": the same specific reason.
    const systemOnly = { ...item, system: 'VENT', status: 'edited' as const };
    expect(reviewReasons({ kind: 'pipe', item: systemOnly })).toEqual(['schedule-mismatch']);
    expect(reviewReasons({ kind: 'pipe', item: systemOnly })).not.toContain('low-confidence');
    // Fractions and mixed numbers in the drawn size.
    const branch = makePipe({
      size_in: 1.5,
      confidence: 0.55,
      status: 'edited',
      notes:
        'Fixture schedule (P2.0): LAV Domestic Cold Water 1/2"; drawn 1-1/2". Check the branch size.',
    });
    expect(reviewReasons({ kind: 'pipe', item: branch })).toEqual(['schedule-mismatch']);
    expect(reviewReasons({ kind: 'pipe', item: { ...branch, size_in: 0.5 } })).toEqual([]);
  });

  it('reads inches from size labels', () => {
    expect(parseSizeInches('3"')).toBe(3);
    expect(parseSizeInches('3/4"')).toBe(0.75);
    expect(parseSizeInches('1-1/2"')).toBe(1.5);
    expect(parseSizeInches('1 1/4"')).toBe(1.25);
    expect(parseSizeInches('2.5"')).toBe(2.5);
    expect(parseSizeInches('large')).toBeNull();
  });

  it('never flags verified items', () => {
    const item = makePipe({ size_in: null, system: 'UNKNOWN', status: 'verified' });
    expect(reviewReasons({ kind: 'pipe', item })).toEqual([]);
  });

  it('does not flag manual items for confidence', () => {
    const item = makePipe({ source: 'manual', confidence: 0.1 });
    expect(reviewReasons({ kind: 'pipe', item })).toEqual([]);
  });

  it('flags unknown fitting systems and "other" fixtures', () => {
    expect(reviewReasons({ kind: 'fitting', item: makeFitting({ system: 'UNKNOWN' }) })).toEqual([
      'unknown-system',
    ]);
    expect(reviewReasons({ kind: 'fixture', item: makeFixture({ type: 'other' }) })).toEqual([
      'unknown-type',
    ]);
  });

  it('flags symbol-detector suggestions until they are accepted', () => {
    const drain = makeFixture({ type: 'floor_drain', source: 'detector', confidence: 0.44 });
    expect(isSuggestion(drain)).toBe(true);
    expect(reviewReasons({ kind: 'fixture', item: drain })).toEqual([
      'suggestion',
      'low-confidence',
    ]);
    const valve = makeFitting({ type: 'ball_valve', source: 'detector', confidence: 0.9 });
    expect(reviewReasons({ kind: 'fitting', item: valve })).toEqual(['suggestion']);
    // Accepted: verified clears everything; edited keeps only the remaining problems.
    expect(reviewReasons({ kind: 'fixture', item: { ...drain, status: 'verified' } })).toEqual([]);
    expect(isSuggestion({ ...valve, status: 'edited' })).toBe(false);
    expect(reviewReasons({ kind: 'fitting', item: { ...valve, status: 'edited' } })).toEqual([]);
  });
});

describe('review queue', () => {
  const a = makePipe({
    id: 'a',
    size_in: null,
    points: [
      [500, 10],
      [600, 10],
    ],
  });
  const b = makePipe({
    id: 'b',
    size_in: null,
    points: [
      [10, 20],
      [100, 20],
    ],
  });
  const c = makeFixture({ id: 'c', type: 'other', bbox: [50, 700, 60, 710] });
  const ok = makePipe({
    id: 'ok',
    points: [
      [0, 0],
      [1, 1],
    ],
  });
  const queue = buildReviewQueue({ pipes: [a, b, ok], fittings: [], fixtures: [c] }, 800);

  it('orders flagged items in reading order and skips clean ones', () => {
    expect(queue).toEqual(['pipe:b', 'pipe:a', 'fixture:c']);
  });

  it('honours the include filter', () => {
    const onlyPipes = buildReviewQueue(
      { pipes: [a, b], fittings: [], fixtures: [c] },
      800,
      (e) => e.kind === 'pipe',
    );
    expect(onlyPipes).toEqual(['pipe:b', 'pipe:a']);
  });

  it('steps forward and backward with wrap-around', () => {
    expect(stepReviewQueue(queue, null, 1)?.key).toBe('pipe:b');
    expect(stepReviewQueue(queue, null, -1)?.key).toBe('fixture:c');
    expect(stepReviewQueue(queue, 'pipe:b', 1)?.key).toBe('pipe:a');
    expect(stepReviewQueue(queue, 'fixture:c', 1)?.key).toBe('pipe:b');
    expect(stepReviewQueue(queue, 'pipe:b', -1)?.key).toBe('fixture:c');
  });

  it('continues from the last position after the current item leaves the queue', () => {
    // 'pipe:a' was at index 1 and got verified: the queue is now [b, c].
    const after = ['pipe:b', 'fixture:c'] as const;
    expect(stepReviewQueue(after, 'pipe:a', 1, 1)?.key).toBe('fixture:c');
    expect(stepReviewQueue(after, 'pipe:a', -1, 1)?.key).toBe('pipe:b');
    // Was the last one: wraps to the start.
    expect(stepReviewQueue(['pipe:b'], 'fixture:c', 1, 1)?.key).toBe('pipe:b');
  });

  it('returns null for an empty queue', () => {
    expect(stepReviewQueue([], null, 1)).toBeNull();
  });
});

describe('displayStatus', () => {
  it('puts verified first, then needs review, then edited, then detected', () => {
    const pipe = (over: Parameters<typeof makePipe>[0]) => ({
      kind: 'pipe' as const,
      item: makePipe(over),
    });
    expect(displayStatus(pipe({ size_in: null, status: 'verified' }))).toBe('verified');
    expect(displayStatus(pipe({ size_in: null, status: 'edited' }))).toBe('needs_review');
    expect(displayStatus(pipe({ size_in: null }))).toBe('needs_review');
    expect(displayStatus(pipe({ size_in: 2, status: 'edited' }))).toBe('edited');
    expect(displayStatus(pipe({ size_in: 2 }))).toBe('detected');
    // Sorting by status brings what needs review first, verified last.
    const order = Object.entries(DISPLAY_STATUS_ORDER).sort((a, b) => a[1] - b[1]);
    expect(order.map(([k]) => k)).toEqual(['needs_review', 'detected', 'edited', 'verified']);
  });
});
