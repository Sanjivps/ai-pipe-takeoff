import { describe, expect, it } from 'vitest';

import type { ApprovalInfo, ProjectStats } from '@/api/types';

import {
  approvalReviewOpen,
  listStatus,
  matchesProjectFilter,
  pipeBreakdown,
  planPipeNote,
} from './projectsModel';

const stats = (over: Partial<ProjectStats> = {}): ProjectStats => ({
  documents: 1,
  sheets: 6,
  sheets_analyzed: 4,
  sheets_reviewed: 0,
  sheets_included: 4,
  sheets_included_reviewed: 0,
  pipes: 10,
  fittings: 5,
  fixtures: 2,
  total_pipe_ft: 500,
  existing_pipe_ft: 0,
  reference_pipe_ft: 0,
  ...over,
});
const approval = (stale: boolean): ApprovalInfo => ({
  approved: true,
  stale,
  approved_by: 'Erin',
  approved_at: '2026-10-21T15:00:00Z',
  note: null,
  takeoff_hash: 'h',
});

describe('projects list status', () => {
  it('says what stage each project is at', () => {
    // No drawings yet keeps the neutral not-started status.
    expect(listStatus({ stats: stats({ documents: 0, sheets: 0 }), approval: null })).toEqual({
      status: 'not_started',
      label: 'No drawings yet',
    });
    // Uploaded, sheets not split out yet: being read.
    expect(listStatus({ stats: stats({ sheets: 0 }), approval: null }).status).toBe('analyzing');
    // A server that reports analysis jobs: analyzing while one runs, failed when none does.
    expect(
      listStatus({ stats: stats({ sheets: 0, analyzing: true }), approval: null }).status,
    ).toBe('analyzing');
    expect(listStatus({ stats: stats({ sheets: 0, analyzing: false }), approval: null })).toEqual({
      status: 'failed',
      label: 'Analysis failed',
    });
    // Stopped on purpose: a neutral "Analysis stopped", unless another set failed too.
    expect(
      listStatus({
        stats: stats({ sheets: 0, analyzing: false, documents_stopped: 1, documents_failed: 0 }),
        approval: null,
      }),
    ).toEqual({ status: 'stopped', label: 'Analysis stopped' });
    expect(
      listStatus({
        stats: stats({ sheets: 0, analyzing: false, documents_stopped: 1, documents_failed: 1 }),
        approval: null,
      }).status,
    ).toBe('failed');
    // Re-analysis of a project with sheets shows too.
    expect(listStatus({ stats: stats({ analyzing: true }), approval: null }).label).toBe(
      'Analyzing',
    );
    // Analyzed, nothing reviewed yet: waiting for review, not "Not started".
    expect(listStatus({ stats: stats(), approval: null })).toEqual({
      status: 'to_review',
      label: 'To review',
    });
    // Sheets, none in the takeoff yet: still to review, never a bare "Not started".
    expect(
      listStatus({
        stats: stats({ sheets_included: 0, sheets_included_reviewed: 0 }),
        approval: null,
      }),
    ).toEqual({ status: 'to_review', label: 'To review' });
    // Ordinary progress has its own neutral status; warning is only for a changed approval.
    expect(listStatus({ stats: stats({ sheets_included_reviewed: 2 }), approval: null })).toEqual({
      status: 'in_review',
      label: 'In review',
    });
    expect(
      listStatus({ stats: stats({ sheets_included_reviewed: 4 }), approval: null }).status,
    ).toBe('ready');
    expect(
      listStatus({ stats: stats({ sheets_included_reviewed: 4 }), approval: approval(false) }),
    ).toEqual({ status: 'approved', label: 'Approved' });
    // Approved with sheets still not reviewed: amber, in its own words.
    expect(listStatus({ stats: stats(), approval: approval(false) })).toEqual({
      status: 'needs_review',
      label: 'Approved, review open',
    });
    expect(listStatus({ stats: stats(), approval: approval(true) }).status).toBe('changed');
  });

  it('keeps an approval with flagged items open amber, by the live count, as the Takeoff tab does', () => {
    // Every sheet reviewed, 40 counted items still flagged: review open.
    const allReviewed = { sheets_included: 4, sheets_included_reviewed: 4 };
    const open = {
      stats: stats({ ...allReviewed, items_to_review: 40 }),
      approval: approval(false),
    };
    expect(listStatus(open)).toEqual({ status: 'needs_review', label: 'Approved, review open' });
    expect(approvalReviewOpen(open)).toBe(true);
    // The items confirmed since: approved, green, although the approval recorded 40 open.
    const done = {
      stats: stats({ ...allReviewed, items_to_review: 0 }),
      approval: { ...approval(false), open_items: 40 },
    };
    expect(listStatus(done)).toEqual({ status: 'approved', label: 'Approved' });
    expect(approvalReviewOpen(done)).toBe(false);
    // An older server without the live count: the open items recorded at approval.
    const legacy = {
      stats: stats(allReviewed),
      approval: { ...approval(false), open_items: 3 },
    };
    expect(listStatus(legacy).label).toBe('Approved, review open');
    // Changed since approval, or not approved: never "review open".
    expect(approvalReviewOpen({ ...open, approval: approval(true) })).toBe(false);
    expect(approvalReviewOpen({ ...open, approval: null })).toBe(false);
    // Still approved for the list's filter.
    expect(matchesProjectFilter(open, 'approved')).toBe(true);
  });

  it("gives the project header the list row's badge, before any drawing is added too", () => {
    expect(
      listStatus({ stats: stats({ documents: 0, sheets: 0 }), approval: null }, false),
    ).toEqual({
      status: 'not_started',
      label: 'No drawings yet',
    });
    expect(listStatus({ stats: stats({ sheets: 0 }), approval: null }, true).status).toBe(
      'analyzing',
    );
    expect(
      listStatus({ stats: stats({ sheets: 0, analyzing: false }), approval: null }, false).status,
    ).toBe('failed');
  });

  it('filters approved projects apart from the open ones', () => {
    const approved = { stats: stats({ sheets_included_reviewed: 4 }), approval: approval(false) };
    const reviewOpen = { stats: stats(), approval: approval(false) };
    const changed = { stats: stats(), approval: approval(true) };
    const open = { stats: stats(), approval: null };
    const all = [approved, reviewOpen, changed, open];
    expect(all.map((p) => matchesProjectFilter(p, 'approved'))).toEqual([true, true, false, false]);
    expect(all.map((p) => matchesProjectFilter(p, 'active'))).toEqual([false, false, true, true]);
    expect([approved, changed, open].every((p) => matchesProjectFilter(p, 'all'))).toBe(true);
  });

  it('spells out pipe that is not counted, in the same words as the project header', () => {
    expect(planPipeNote({ existing_pipe_ft: 412.4, reference_pipe_ft: 154 })).toBe(
      '+412 LF existing · +154 LF reference',
    );
    expect(planPipeNote({ existing_pipe_ft: 0.2 })).toBeUndefined();
    // The list's breakdown adds plan and vertical pipe when the server reports vertical pipe.
    expect(pipeBreakdown(stats({ existing_pipe_ft: 412.4 }))).toBe('+412 LF existing');
    expect(
      pipeBreakdown(
        stats({ measured_pipe_ft: 1169, vertical_pipe_ft: 112, reference_pipe_ft: 154 }),
      ),
    ).toBe('1,057 LF on the plans + 112 LF vertical · +154 LF reference');
    expect(pipeBreakdown(stats())).toBeUndefined();
  });
});
