import { describe, expect, it } from 'vitest';

import type { ApprovalInfo } from '@/api/types';

import { approvalHeadline, openReviewWarnings, refsBySheet } from './traceModel';

const approval = (overrides: Partial<ApprovalInfo> = {}): ApprovalInfo => ({
  approved: true,
  stale: false,
  approved_by: 'Dana Estimator',
  approved_at: '2026-10-21T15:00:00Z',
  note: null,
  takeoff_hash: 'abc',
  ...overrides,
});

describe('refsBySheet', () => {
  it('groups a line’s items by sheet in natural sheet order', () => {
    expect(
      refsBySheet([
        { sheet_id: 's10', sheet_label: 'P1.10', kind: 'pipe', id: 'a' },
        { sheet_id: 's2', sheet_label: 'P1.2', kind: 'pipe', id: 'b' },
        { sheet_id: 's10', sheet_label: 'P1.10', kind: 'pipe', id: 'c' },
      ]),
    ).toEqual([
      { sheetId: 's2', label: 'P1.2', ids: ['b'] },
      { sheetId: 's10', label: 'P1.10', ids: ['a', 'c'] },
    ]);
    expect(refsBySheet([])).toEqual([]);
    expect(refsBySheet(undefined)).toEqual([]);
  });
});

describe('approval', () => {
  it('headlines the approval state', () => {
    expect(approvalHeadline(null)).toBe('Not approved yet');
    expect(approvalHeadline(approval())).toBe('Approved');
    expect(approvalHeadline(approval({ stale: true }))).toBe('Changed since approval');
    expect(approvalHeadline(approval(), '3 sheets not reviewed')).toBe('Approved, review open');
    expect(approvalHeadline(approval({ stale: true }), '3 sheets not reviewed')).toBe(
      'Changed since approval',
    );
    expect(approvalHeadline(null, '3 sheets not reviewed')).toBe('Not approved yet');
  });

  it('picks the open review work out of the takeoff warnings', () => {
    expect(
      openReviewWarnings([
        '3 items are still flagged for review (P1.0A: 3). Open the sheet and check them before you export.',
        '1 sheet in the takeoff is not marked reviewed yet (P1.0B).',
        'P1.0B has no scale. Set the sheet scale before measuring pipe.',
      ]),
    ).toHaveLength(2);
  });
});
