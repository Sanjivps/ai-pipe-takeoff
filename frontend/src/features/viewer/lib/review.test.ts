import { describe, expect, it } from 'vitest';

import { makeFitting, makeFixture, makePipe } from '@/test/fixtures';

import {
  awaitingVerification,
  blockedVerifyMessage,
  blockingReasons,
  buildReviewQueue,
  DISPLAY_STATUS_ORDER,
  displayStatus,
  displayStatusLabel,
  isSuggestion,
  needsReview,
  notesWithoutSchedule,
  parseSizeInches,
  resolvedScheduleFinding,
  reviewReasonLabels,
  reviewReasons,
  scheduleMismatch,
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

  it('flags every size the pipe network inferred, not only "size from" ones', () => {
    // backend pipe_network's notes (app/takeoff/compute.py _INFERRED_SIZE reads the same)
    for (const notes of [
      'size from an identical labeled branch',
      'size from the fixture connection schedule (LV)',
      'size of the matching hot/cold connection at the same fixture',
      'typical WC connection size (not labeled)',
      'size assumed (not labeled): no larger than the pipe it branches from; system from the pipe it branches from',
    ]) {
      const item = makePipe({ size_in: 0.5, notes });
      expect(reviewReasons({ kind: 'pipe', item })).toEqual(['inferred-size']);
    }
    // a label's leader note or the line weight are not an inferred size
    for (const notes of [
      "the label's leader points at a junction of several pipes: check which one it names",
      'existing: drawn in the existing-work line weight',
      'system from the pipe it branches from',
    ])
      expect(reviewReasons({ kind: 'pipe', item: makePipe({ notes }) })).toEqual([]);
  });

  it('flags a fitting without a size, but lets a verify accept it', () => {
    const unsized = makeFitting({ type: 'tee', size_in: null, size2_in: null });
    expect(reviewReasons({ kind: 'fitting', item: unsized })).toEqual(['no-size']);
    expect(blockingReasons({ kind: 'fitting', item: unsized })).toEqual([]);
    expect(reviewReasons({ kind: 'fitting', item: { ...unsized, status: 'verified' } })).toEqual(
      [],
    );
    // a reducer read with only its second size has a size
    const reducer = makeFitting({ type: 'reducer', size_in: null, size2_in: 1 });
    expect(reviewReasons({ kind: 'fitting', item: reducer })).toEqual([]);
    // a riser mark with no size gives vertical pipe with no size
    const riser = makeFitting({ type: 'riser', size_in: null });
    expect(reviewReasons({ kind: 'fitting', item: riser })).toEqual(['no-size']);
  });

  it('names a fixture-schedule size mismatch as the reason, with the fixture and both sizes', () => {
    const item = makePipe({
      system: 'SAN',
      size_in: 3,
      confidence: 0.55, // lowered by the schedule check to flag the pipe
      notes: 'Fixture schedule: WCO SAN 4"; drawn 3". Check the branch size.',
    });
    expect(reviewReasons({ kind: 'pipe', item })).toEqual(['schedule-mismatch']);
    expect(reviewReasonLabels({ kind: 'pipe', item })).toEqual([
      'Size differs from the fixture schedule (WCO): 4" scheduled, 3" drawn',
    ]);
    const onSheet = makePipe({
      size_in: 1.5,
      notes: 'size from the main; Schedule P0.1: L-1 W 1-1/2"; drawn 2". Check the branch size.',
    });
    expect(reviewReasonLabels({ kind: 'pipe', item: onSheet })).toContain(
      'Size differs from the fixture schedule (L-1, P0.1): 1-1/2" scheduled, 2" drawn',
    );
    // Current wording: the schedule's sheet in brackets, the system by its name.
    const named = makePipe({
      size_in: 0.75,
      notes:
        'Fixture schedule (P2.0): WC Domestic Cold Water 1"; drawn 3/4". Check the branch size.',
    });
    expect(reviewReasonLabels({ kind: 'pipe', item: named })).toContain(
      'Size differs from the fixture schedule (WC, P2.0): 1" scheduled, 3/4" drawn',
    );
    expect(scheduleMismatch(named)).toEqual({
      tag: 'WC',
      sheet: 'P2.0',
      schedule: '1"',
      drawn: '3/4"',
      minimum: false,
    });
    expect(scheduleMismatch(item)).toMatchObject({ tag: 'WCO', sheet: null });
    // A schedule of minimum sizes: 'at least 4"', not 'minimum scheduled'.
    const least = makePipe({
      size_in: 3,
      confidence: 0.55,
      notes: 'Fixture schedule: WCO Sanitary / Waste 4" minimum; drawn 3". Check the branch size.',
    });
    expect(scheduleMismatch(least)).toMatchObject({ schedule: '4"', drawn: '3"', minimum: true });
    expect(reviewReasonLabels({ kind: 'pipe', item: least })).toEqual([
      'Size differs from the fixture schedule (WCO): at least 4" scheduled, 3" drawn',
    ]);
  });

  it('keeps the detection notes apart from the schedule check’s sentence', () => {
    expect(
      notesWithoutSchedule(
        'size from the main; Schedule P0.1: L-1 W 1-1/2"; drawn 2". Check the branch size.',
      ),
    ).toBe('size from the main');
    expect(
      notesWithoutSchedule('Fixture schedule: WCO SAN 4"; drawn 3". Check the branch size.'),
    ).toBeNull();
    expect(notesWithoutSchedule('size from an identical labeled branch')).toBe(
      'size from an identical labeled branch',
    );
    expect(notesWithoutSchedule(null)).toBeNull();
  });

  it('keeps what the schedule said once the mismatch is resolved, and only then', () => {
    const item = makePipe({
      size_in: 3,
      confidence: 0.55,
      notes: 'Fixture schedule (P2.0): WCO Sanitary / Waste 4"; drawn 3". Check the branch size.',
    });
    expect(resolvedScheduleFinding({ kind: 'pipe', item })).toBeNull();
    const resized = { ...item, size_in: 4, status: 'edited' as const };
    expect(resolvedScheduleFinding({ kind: 'pipe', item: resized })).toBe(
      '4" scheduled for WCO on P2.0, 3" drawn',
    );
    const verified = { ...item, status: 'verified' as const };
    expect(resolvedScheduleFinding({ kind: 'pipe', item: verified })).toBe(
      '4" scheduled for WCO on P2.0, 3" drawn',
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

  it('verifying clears every reason except a missing size or system', () => {
    // Verified while incomplete (older data): still in the queue, for what is missing only.
    const item = makePipe({
      size_in: null,
      system: 'UNKNOWN',
      status: 'verified',
      confidence: 0.3,
    });
    expect(reviewReasons({ kind: 'pipe', item })).toEqual(['unknown-system', 'no-size']);
    expect(blockingReasons({ kind: 'pipe', item })).toEqual(['unknown-system', 'no-size']);
    const noSize = makePipe({ id: 'b', size_in: null, status: 'verified' });
    expect(reviewReasons({ kind: 'pipe', item: noSize })).toEqual(['no-size']);
    expect(needsReview({ kind: 'pipe', item: noSize })).toBe(true);
    expect(buildReviewQueue({ pipes: [noSize], fittings: [], fixtures: [] }, 1000)).toEqual([
      'pipe:b',
    ]);
    // A verified pipe or fitting with no system stays flagged; a fixture has no system.
    expect(
      reviewReasons({
        kind: 'fitting',
        item: makeFitting({ system: 'UNKNOWN', status: 'verified' }),
      }),
    ).toEqual(['unknown-system']);
    // The rest is cleared by a verify: inferred size, low confidence, suggestion, type.
    const inferred = makePipe({ notes: 'size from an identical labeled branch', confidence: 0.3 });
    expect(reviewReasons({ kind: 'pipe', item: { ...inferred, status: 'verified' } })).toEqual([]);
    expect(
      reviewReasons({ kind: 'fixture', item: makeFixture({ type: 'other', status: 'verified' }) }),
    ).toEqual([]);
  });

  it('says what to set before verifying', () => {
    const pipe = (over: Parameters<typeof makePipe>[0]) => ({
      kind: 'pipe' as const,
      item: makePipe(over),
    });
    expect(blockedVerifyMessage([pipe({ size_in: null })], 0)).toBe(
      'Set a size before you verify this pipe.',
    );
    expect(blockedVerifyMessage([pipe({ system: 'UNKNOWN' })], 0)).toBe(
      'Set a system before you verify this pipe.',
    );
    expect(blockedVerifyMessage([pipe({ system: 'UNKNOWN', size_in: null })], 0)).toBe(
      'Set a system and a size before you verify this pipe.',
    );
    expect(
      blockedVerifyMessage([{ kind: 'fitting', item: makeFitting({ system: 'UNKNOWN' }) }], 0),
    ).toBe('Set a system before you verify this fitting.');
    expect(blockedVerifyMessage([pipe({ size_in: null }), pipe({ size_in: null })], 5)).toBe(
      '2 pipes need a size first. Verified the other 5.',
    );
    expect(blockedVerifyMessage([pipe({ size_in: null })], 3)).toBe(
      '1 pipe needs a size first. Verified the other 3.',
    );
    expect(
      blockedVerifyMessage(
        [pipe({ size_in: null }), { kind: 'fitting', item: makeFitting({ system: 'UNKNOWN' }) }],
        0,
      ),
    ).toBe('2 items need a system or size first.');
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
  it('puts needs review first, then verified, then edited, then detected', () => {
    const pipe = (over: Parameters<typeof makePipe>[0]) => ({
      kind: 'pipe' as const,
      item: makePipe(over),
    });
    // Verified but incomplete: back in the loop ("Needs review" wins).
    expect(displayStatus(pipe({ size_in: null, status: 'verified' }))).toBe('needs_review');
    expect(displayStatus(pipe({ size_in: 2, status: 'verified', confidence: 0.2 }))).toBe(
      'verified',
    );
    expect(displayStatus(pipe({ size_in: null, status: 'edited' }))).toBe('needs_review');
    expect(displayStatus(pipe({ size_in: null }))).toBe('needs_review');
    expect(displayStatus(pipe({ size_in: 2, status: 'edited' }))).toBe('edited');
    expect(displayStatus(pipe({ size_in: 2 }))).toBe('detected');
    // Sorting by status brings what needs review first, verified last.
    const order = Object.entries(DISPLAY_STATUS_ORDER).sort((a, b) => a[1] - b[1]);
    expect(order.map(([k]) => k)).toEqual([
      'needs_review',
      'detected',
      'not_counted',
      'edited',
      'added',
      'verified',
    ]);
  });

  it('calls a flagged item the takeoff leaves out "Reference only" or "Not counted"', () => {
    // A sizeless pipe drawn for reference (counted on P1.1): never "Needs review".
    const ref = { kind: 'pipe' as const, item: makePipe({ size_in: null, confidence: 0.61 }) };
    expect(displayStatus(ref, false)).toBe('not_counted');
    expect(displayStatusLabel(displayStatus(ref, false), true)).toBe('Reference only');
    expect(displayStatusLabel(displayStatus(ref, false), false)).toBe('Not counted');
    expect(displayStatus(ref)).toBe('needs_review');
    // Not flagged: its usual status, counted or not.
    const ok = { kind: 'pipe' as const, item: makePipe({ size_in: 2 }) };
    expect(displayStatus(ok, false)).toBe('detected');
    expect(displayStatusLabel('detected', false)).toBe('Unverified');
  });

  it('shows items added by hand as added: reviewed, nothing to verify, unless one needs a look', () => {
    const drawn = { kind: 'pipe' as const, item: makePipe({ source: 'manual', status: 'edited' }) };
    expect(displayStatus(drawn)).toBe('added');
    expect(awaitingVerification(drawn)).toBe(false);
    // Drawn without a size: it still needs review and a verify.
    const noSize = { kind: 'pipe' as const, item: { ...drawn.item, size_in: null } };
    expect(displayStatus(noSize)).toBe('needs_review');
    expect(awaitingVerification(noSize)).toBe(true);
    const verified = {
      kind: 'pipe' as const,
      item: { ...drawn.item, status: 'verified' as const },
    };
    expect(displayStatus(verified)).toBe('verified');
    // A detected item waits for its verify, flagged or not.
    expect(awaitingVerification({ kind: 'pipe', item: makePipe() })).toBe(true);
    expect(awaitingVerification({ kind: 'pipe', item: makePipe({ status: 'verified' }) })).toBe(
      false,
    );
    // Verified while incomplete: it waits for its fix and a verify again.
    expect(
      awaitingVerification({
        kind: 'pipe',
        item: makePipe({ status: 'verified', size_in: null }),
      }),
    ).toBe(true);
  });
});
