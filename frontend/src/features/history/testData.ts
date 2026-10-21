/** Test factories for history entries. Imported only by tests. */
import type { AuditEventOut } from './types';

let seq = 1000;

/** A history entry (default: a pipe size change on P1.0A by Dana Estimator). */
export function makeEvent(overrides: Partial<AuditEventOut> = {}): AuditEventOut {
  seq -= 1;
  return {
    id: seq,
    project_id: 'p1',
    sheet_id: 's1',
    sheet_label: 'P1.0A',
    entity_type: 'pipe',
    entity_id: 'pipe-1',
    action: 'update',
    summary: 'Changed 2" Vent pipe to 3"',
    before: { size_in: 2, status: 'auto' },
    after: { size_in: 3, status: 'edited' },
    item_ids: [],
    item_count: 0,
    actor_id: 'u1',
    actor_name: 'Dana Estimator',
    created_at: '2026-10-21T15:00:00Z',
    ...overrides,
  };
}
