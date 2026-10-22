import { describe, expect, it } from 'vitest';

import type { ApprovalInfo, ProjectStats } from '@/api/types';

import { listStatus, matchesProjectFilter, pipeBreakdown, planPipeNote } from './projectsModel';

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
    expect(listStatus({ stats: stats({ documents: 0, sheets: 0 }), approval: null })).toEqual({
      status: 'not_started',
      label: 'No drawings yet',
    });
    // Uploaded, sheets not split out yet: being read.
    expect(listStatus({ stats: stats({ sheets: 0 }), approval: null }).status).toBe('analyzing');
    expect(listStatus({ stats: stats(), approval: null }).label).toBe('Not started');
    // Ordinary progress has its own neutral status; warning is only for a changed approval.
    expect(listStatus({ stats: stats({ sheets_included_reviewed: 2 }), approval: null })).toEqual({
      status: 'in_review',
      label: 'In review',
    });
    expect(
      listStatus({ stats: stats({ sheets_included_reviewed: 4 }), approval: null }).status,
    ).toBe('ready');
    expect(listStatus({ stats: stats(), approval: approval(false) }).status).toBe('approved');
    expect(listStatus({ stats: stats(), approval: approval(true) }).status).toBe('changed');
  });

  it('filters approved projects apart from the ones still in progress', () => {
    const approved = { stats: stats(), approval: approval(false) };
    const changed = { stats: stats(), approval: approval(true) };
    const open = { stats: stats(), approval: null };
    expect([approved, changed, open].map((p) => matchesProjectFilter(p, 'approved'))).toEqual([
      true,
      false,
      false,
    ]);
    expect([approved, changed, open].map((p) => matchesProjectFilter(p, 'active'))).toEqual([
      false,
      true,
      true,
    ]);
    expect([approved, changed, open].every((p) => matchesProjectFilter(p, 'all'))).toBe(true);
  });

  it('spells out pipe that is not counted, in the same words as the project header', () => {
    expect(planPipeNote({ existing_pipe_ft: 412.4, reference_pipe_ft: 154 })).toBe(
      '+412 LF existing · +154 LF reference',
    );
    expect(planPipeNote({ existing_pipe_ft: 0.2 })).toBeUndefined();
    // The list's breakdown is the same function.
    expect(pipeBreakdown).toBe(planPipeNote);
  });
});
