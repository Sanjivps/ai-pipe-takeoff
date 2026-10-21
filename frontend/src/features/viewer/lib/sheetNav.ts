/**
 * The order the viewer pages through a project's sheets with Previous / Next and `[` / `]`:
 * the order of the sheet list (Plumbing, then Mechanical, then Other sheets). Sheets under
 * "Other sheets" (cover, specs, legends, unclassified) are skipped while reviewing a takeoff
 * sheet, so paging stays on the drawings that are taken off.
 */
import type { SheetOut } from '@/api/types';
import { groupSheets, sheetGroupKey } from '@/features/projects/sheetModel';

export function sheetSequence(sheets: readonly SheetOut[], currentId: string): SheetOut[] {
  const groups = groupSheets(sheets);
  const current = sheets.find((s) => s.id === currentId);
  const takeoff = [...groups.plumbing, ...groups.mechanical];
  if (current && sheetGroupKey(current) === 'other') return [...takeoff, ...groups.other];
  return takeoff.length > 0 ? takeoff : [...groups.other];
}

/** The neighbours of `currentId` in `sheetSequence`. */
export function adjacentSheets(
  sheets: readonly SheetOut[],
  currentId: string,
): { prev: SheetOut | undefined; next: SheetOut | undefined } {
  const seq = sheetSequence(sheets, currentId);
  const i = seq.findIndex((s) => s.id === currentId);
  if (i < 0) return { prev: undefined, next: undefined };
  return { prev: seq[i - 1], next: seq[i + 1] };
}
