/** Pure helpers for takeoff approval and "show on drawing" (traceability). */
import type { ApprovalInfo, ItemRef } from '@/api/types';

import { isFlaggedItemsWarning, isUnreviewedSheetsWarning } from './takeoffModel';

/** The takeoff warnings an approver should see before signing off. */
export function openReviewWarnings(warnings: readonly string[]): string[] {
  return warnings.filter((w) => isFlaggedItemsWarning(w) || isUnreviewedSheetsWarning(w));
}

/**
 * The approval badge's words. `openWork` is the review work still open on the current takeoff
 * (`openReviewSummary`): an approval given with items or sheets still to review says so.
 */
export function approvalHeadline(
  approval: ApprovalInfo | null,
  openWork: string | null = null,
): string {
  if (!approval?.approved) return 'Not approved yet';
  if (approval.stale) return 'Changed since approval';
  return openWork ? 'Approved, review open' : 'Approved';
}

export interface SheetRefs {
  sheetId: string;
  label: string;
  ids: string[];
}

/** The line's items grouped by sheet, in natural sheet order. */
export function refsBySheet(refs: readonly ItemRef[] | undefined): SheetRefs[] {
  const by = new Map<string, SheetRefs>();
  for (const ref of refs ?? []) {
    let group = by.get(ref.sheet_id);
    if (!group) {
      group = { sheetId: ref.sheet_id, label: ref.sheet_label, ids: [] };
      by.set(ref.sheet_id, group);
    }
    group.ids.push(ref.id);
  }
  return [...by.values()].sort((a, b) =>
    a.label.localeCompare(b.label, 'en', { numeric: true, sensitivity: 'base' }),
  );
}
