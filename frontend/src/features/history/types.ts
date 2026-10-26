/**
 * Change history and takeoff approval (mirror of `backend/app/schemas_audit.py`).
 * `ApprovalInfo` and `ItemRef` live in `@/api/types` because `ProjectOut` / `Takeoff` use them.
 */
import type { ApprovalInfo, IsoDateTime } from '@/api/types';

export type AuditEntityType =
  | 'pipe'
  | 'fitting'
  | 'fixture'
  | 'sheet'
  | 'scale'
  | 'project'
  | 'settings'
  | 'document'
  | 'approval'
  /** A manual takeoff uploaded on the Compare tab. */
  | 'benchmark'
  /** A user account (install-wide; listed for admins on the Users page). Also `project`
   * with no `project_id`: a deleted project (install-wide). */
  | 'user';

export type AuditAction =
  | 'create'
  | 'update'
  | 'delete'
  /** Undo of a delete: the same items back (same ids, source and confidence). */
  | 'restore'
  | 'verify'
  | 'bulk'
  | 'find_similar'
  | 'scale'
  | 'reanalyze'
  | 'analyze'
  | 'upload'
  | 'approve'
  | 'unapprove'
  | 'deactivate'
  | 'reactivate'
  /** Sign-in activity (install-wide, `entity_type` `user`). */
  | 'sign_in'
  | 'sign_out'
  | 'sign_in_failed'
  /** The failed sign-in that locked the account. */
  | 'lock';

/** One entry of the change history, newest first in every list. */
export interface AuditEventOut {
  /** Increasing id; page backwards with `before=<last id>`. */
  id: number;
  /** Null for account administration events (install-wide). */
  project_id: string | null;
  sheet_id: string | null;
  /** Sheet label when the event was recorded (the sheet may be gone since). */
  sheet_label: string | null;
  entity_type: AuditEntityType;
  entity_id: string | null;
  action: AuditAction;
  /** Plain sentence, e.g. `Changed 2" Vent pipe to 3"`. */
  summary: string;
  /** Changed fields before / after. Bulk edits: `before` is `{ itemId: { field: value } }`. */
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  /** Items a bulk edit / count-by-example touched (capped; `item_count` is the total). */
  item_ids: string[];
  item_count: number;
  actor_id: string | null;
  actor_name: string;
  created_at: IsoDateTime;
}

export interface HistoryPerson {
  actor_id: string | null;
  actor_name: string;
  events: number;
}

export interface ApproveRequest {
  note?: string | null;
}

export interface ApproveResult {
  approval: ApprovalInfo;
  /** What was still open when the takeoff was approved (unreviewed sheets, flagged items). */
  warnings: string[];
}

export interface HistoryFilters {
  sheetId?: string | null;
  entityId?: string | null;
  /** Comma list of entity types. */
  entityType?: string | null;
  /** Actor id or name. */
  actor?: string | null;
}
