/**
 * The review loop: which detections need a human look, and in what order to visit them.
 *
 * An item needs review until the estimator verifies it, when it is:
 *  - a pipe without a size, or
 *  - a pipe or fitting with an unclassified (UNKNOWN) system, or
 *  - a fitting without a size (its takeoff line cannot be bought; a riser mark with no size
 *    gives vertical pipe with no size), or
 *  - any detection with confidence below `LOW_CONFIDENCE`, or
 *  - a detected pipe whose size was inferred rather than read from a label (from a sibling
 *    branch, the fixture schedule, the hot / cold partner, the fixture's typical connection or
 *    the main it branches from), or
 *  - a detected pipe whose drawn size differs from the fixture connection schedule
 *    (backend `schedule_check`; the reason is in its notes) while it is unedited or still
 *    drawn at that size: changing the size resolves it, an edit of only the system does not.
 *    The check lowers the pipe's confidence to flag it, so such a pipe is never flagged as
 *    "unclear on the drawing" for that low confidence, or
 *  - a fixture of type "other", or
 *  - a symbol-detector suggestion (source `detector`) not yet accepted: it is not counted in
 *    the takeoff until the estimator verifies (or edits) it; deleting it dismisses it.
 * Verifying clears every reason except the ones that make the item incomplete
 * (`blockingReasons`): a pipe with no size, a pipe or fitting with no system. Those keep it in
 * the review loop until fixed, because the takeoff and its exports still flag them, and the
 * viewer refuses to verify such an item. Edited items still need review while the problem
 * remains (e.g. the system was fixed but the size is still missing).
 */
import type { FittingOut, FixtureOut, PipeOut, SheetDetail } from '@/api/types';
import { UNKNOWN_SYSTEM } from '@/lib/systems';

import { anyItemAnchor, itemKey, type AnyItem, type ItemKey } from './items';

export const LOW_CONFIDENCE = 0.6;

export type ReviewReason =
  | 'no-size'
  | 'inferred-size'
  | 'schedule-mismatch'
  | 'unknown-system'
  | 'low-confidence'
  | 'unknown-type'
  | 'suggestion';

export const REVIEW_REASON_LABEL: Record<ReviewReason, string> = {
  'no-size': 'No size',
  'inferred-size': 'Size inferred, not labeled',
  'schedule-mismatch': 'Size differs from the fixture schedule',
  'unknown-system': 'System not identified',
  'low-confidence': 'Unclear on the drawing',
  'unknown-type': 'Type not identified',
  suggestion: 'Suggested from a matching symbol. Not counted until you accept it',
};

/**
 * The fixture-schedule check's note on a pipe (backend `schedule_check.py`):
 * 'Fixture schedule (P2.0): WC Domestic Cold Water 1"; drawn 3/4". Check the branch size.'
 * Older notes read 'Fixture schedule: WCO SAN 4"; …' or 'Schedule P0.1: …'. The fixture tag is
 * the first word, the size the last word before the semicolon (the system name may have
 * spaces).
 */
const SCHEDULE_NOTE =
  /(?:Fixture schedule(?: \(([^)]*)\))?|Schedule ([^:;]+)): (\S+) .+? (\S+)( minimum)?; drawn (.+?)\. Check the branch size\.?/;

export interface ScheduleMismatch {
  /** Size in the fixture connection schedule, as printed: '4"'. */
  schedule: string;
  /** Size drawn on the plan: '3"'. */
  drawn: string;
  /** Fixture tag in the schedule: 'WCO'. */
  tag: string;
  /** Sheet the schedule is on, when the note names it: 'P2.0'. */
  sheet: string | null;
  /** The schedule's sizes are minimums ('PIPE SIZES SHOWN ARE MINIMUM'): only a smaller branch differs. */
  minimum: boolean;
}

/** Schedule and drawn size when the schedule check flagged this pipe, else null. */
export function scheduleMismatch(pipe: Pick<PipeOut, 'source' | 'notes'>): ScheduleMismatch | null {
  if (pipe.source === 'manual') return null;
  const m = SCHEDULE_NOTE.exec(pipe.notes ?? '');
  if (!m) return null;
  return {
    sheet: (m[1] ?? m[2])?.trim() || null,
    tag: m[3]!.trim(),
    schedule: m[4]!.trim(),
    drawn: m[6]!.trim(),
    minimum: Boolean(m[5]),
  };
}

/**
 * The pipe's detection notes without the schedule check's sentence (that one is the review
 * reason, in words), e.g. 'size from an identical labeled branch'; null when nothing is left.
 */
export function notesWithoutSchedule(notes: string | null | undefined): string | null {
  if (!notes) return null;
  const rest = notes
    .replace(SCHEDULE_NOTE, '')
    .split(';')
    .map((part) => part.trim())
    .filter(Boolean)
    .join('; ');
  return rest || null;
}

/** Inches in a size label: '3"', '3/4"', '1-1/2"', '1 1/2"', '2.5"'; null when unreadable. */
export function parseSizeInches(text: string): number | null {
  const m = /^\s*(?:(\d+(?:\.\d+)?)(?:[\s-]+(\d+)\/(\d+))?|(\d+)\/(\d+))\s*(?:"|in\b|″)?\s*$/.exec(
    text,
  );
  if (!m) return null;
  if (m[4] && m[5]) return Number(m[5]) ? Number(m[4]) / Number(m[5]) : null;
  const whole = Number(m[1]);
  const frac = m[2] && m[3] && Number(m[3]) ? Number(m[2]) / Number(m[3]) : 0;
  return whole + frac;
}

/** The pipe is still at the size the drawing shows (the size the schedule check disputed). */
function sizeMatchesDrawn(sizeIn: number | null, drawn: string): boolean {
  const inches = parseSizeInches(drawn);
  return sizeIn != null && inches != null && Math.abs(sizeIn - inches) < 1e-6;
}

/** 'WCO, P2.0': the fixture tag and the schedule's sheet, for the schedule reason. */
const scheduleSource = (m: ScheduleMismatch) => (m.sheet ? `${m.tag}, ${m.sheet}` : m.tag);

/** '4"', or 'at least 4"' when the schedule lists minimum sizes. */
const scheduledSize = (m: ScheduleMismatch) => (m.minimum ? `at least ${m.schedule}` : m.schedule);

/**
 * What to show for each reason: 'Size differs from the fixture schedule (WCO, P2.0): 4"
 * scheduled, 3" drawn' carries the fixture and the sizes; the others are
 * `REVIEW_REASON_LABEL`.
 */
export function reviewReasonLabels(entry: AnyItem): string[] {
  return reviewReasons(entry).map((r) => {
    if (r === 'schedule-mismatch' && entry.kind === 'pipe') {
      const m = scheduleMismatch(entry.item);
      if (m)
        return `${REVIEW_REASON_LABEL[r]} (${scheduleSource(m)}): ${scheduledSize(m)} scheduled, ${m.drawn} drawn`;
    }
    return REVIEW_REASON_LABEL[r];
  });
}

/**
 * What the schedule check found, once it is no longer a reason for review (the size was
 * changed, or the item verified): '4" scheduled for WCO on P2.0, 3" drawn'. Null otherwise.
 */
export function resolvedScheduleFinding(entry: AnyItem): string | null {
  if (entry.kind !== 'pipe') return null;
  const m = scheduleMismatch(entry.item);
  if (!m || reviewReasons(entry).includes('schedule-mismatch')) return null;
  return `${scheduledSize(m)} scheduled for ${m.tag}${m.sheet ? ` on ${m.sheet}` : ''}, ${m.drawn} drawn`;
}

/** A symbol-detector suggestion the estimator has not accepted (verified or edited) yet. */
export const isSuggestion = (item: { source: string; status: string }): boolean =>
  item.source === 'detector' && item.status === 'auto';

const isUnknownSystem = (s: string | null | undefined) => !s || s.toUpperCase() === UNKNOWN_SYSTEM;

/**
 * Detection notes of an inferred size (backend `pipe_network`, same pattern as `_INFERRED_SIZE`
 * in `app/takeoff/compute.py`): "size from an identical labeled branch", "size from the fixture
 * connection schedule (LV)", "size of the matching hot/cold connection at the same fixture",
 * "typical WC connection size (not labeled)", "size assumed (not labeled): no larger than the
 * pipe it branches from".
 */
const INFERRED_SIZE = /\bsize (?:from|of the matching|assumed)\b|\bconnection size \(not labeled\)/i;

/** The size of a detected pipe was inferred (from a sibling branch, a schedule, ...). */
export const hasInferredSize = (pipe: Pick<PipeOut, 'source' | 'size_in' | 'notes'>): boolean =>
  pipe.source === 'auto' && pipe.size_in != null && INFERRED_SIZE.test(pipe.notes ?? '');

/**
 * What makes the item incomplete whatever its status: a pipe with no size, a pipe or fitting
 * with no system. The takeoff flags these on export, so "verified" never covers them.
 * (Backend `needs_review` checks them before the verified status too.)
 */
export function blockingReasons(entry: AnyItem): ReviewReason[] {
  const reasons: ReviewReason[] = [];
  if (entry.kind === 'fixture') return reasons;
  if (isUnknownSystem(entry.item.system)) reasons.push('unknown-system');
  if (entry.kind === 'pipe' && entry.item.size_in == null) reasons.push('no-size');
  return reasons;
}

/**
 * Why "Mark verified" left some items alone (they have a blocking reason), as a toast title:
 * 'Set a size before you verify this pipe.', or for several '2 pipes need a size first.
 * Verified the other 5.'
 */
export function blockedVerifyMessage(blocked: readonly AnyItem[], verified: number): string {
  const reasons = new Set(blocked.flatMap(blockingReasons));
  const what = reasons.size > 1 ? 'system and size' : reasons.has('no-size') ? 'size' : 'system';
  const kinds = new Set(blocked.map((e) => e.kind));
  const noun = kinds.size === 1 ? blocked[0]!.kind : 'item';
  if (blocked.length === 1 && verified === 0) {
    const only = blockingReasons(blocked[0]!);
    const one =
      only.length > 1 ? 'a system and a size' : only[0] === 'no-size' ? 'a size' : 'a system';
    return `Set ${one} before you verify this ${noun}.`;
  }
  const need = reasons.size > 1 ? 'a system or size' : `a ${what}`;
  const head = `${blocked.length} ${blocked.length === 1 ? noun : `${noun}s`} ${blocked.length === 1 ? 'needs' : 'need'} ${need} first.`;
  return verified > 0 ? `${head} Verified the other ${verified}.` : head;
}

export function reviewReasons(entry: AnyItem): ReviewReason[] {
  const { item } = entry;
  if (item.status === 'verified') return blockingReasons(entry);
  const reasons: ReviewReason[] = [];
  switch (entry.kind) {
    case 'pipe': {
      if (isUnknownSystem(entry.item.system)) reasons.push('unknown-system');
      if (entry.item.size_in == null) reasons.push('no-size');
      else if (item.status === 'auto' && hasInferredSize(entry.item)) reasons.push('inferred-size');
      const mm = scheduleMismatch(entry.item);
      if (mm && (item.status === 'auto' || sizeMatchesDrawn(entry.item.size_in, mm.drawn)))
        reasons.push('schedule-mismatch');
      break;
    }
    case 'fitting':
      if (isUnknownSystem(entry.item.system)) reasons.push('unknown-system');
      // Not blocking: a fitting drawn without a size can be accepted as drawn.
      if (entry.item.size_in == null && entry.item.size2_in == null) reasons.push('no-size');
      break;
    case 'fixture':
      if (entry.item.type === 'other') reasons.push('unknown-type');
      break;
  }
  if (isSuggestion(item)) reasons.unshift('suggestion');
  // The schedule check lowers the confidence to flag the pipe: the mismatch is the reason,
  // and once the size is changed nothing is unclear any more. (Same flagged set as the
  // backend's `needs_review`.)
  if (
    item.source !== 'manual' &&
    item.confidence < LOW_CONFIDENCE &&
    !(entry.kind === 'pipe' && scheduleMismatch(entry.item))
  )
    reasons.push('low-confidence');
  return reasons;
}

export const pipeNeedsReview = (item: PipeOut) => reviewReasons({ kind: 'pipe', item }).length > 0;
export const fittingNeedsReview = (item: FittingOut) =>
  reviewReasons({ kind: 'fitting', item }).length > 0;
export const fixtureNeedsReview = (item: FixtureOut) =>
  reviewReasons({ kind: 'fixture', item }).length > 0;

export function needsReview(entry: AnyItem): boolean {
  return reviewReasons(entry).length > 0;
}

/**
 * Still waiting for the estimator's "Mark verified". An item they added by hand counts as
 * reviewed already (backend `is_reviewed`), unless something about it still needs a look
 * (a pipe drawn without a size).
 */
export function awaitingVerification(entry: AnyItem): boolean {
  // Verified while incomplete (older data): it is back in the loop until fixed.
  if (entry.item.status === 'verified') return blockingReasons(entry).length > 0;
  return entry.item.source !== 'manual' || needsReview(entry);
}

export type DisplayStatus =
  | 'verified'
  | 'needs_review'
  | 'not_counted'
  | 'added'
  | 'edited'
  | 'detected';

/**
 * The one status shown for an item, wherever it is shown (table, inspector): needs review
 * wins (a verified item is only flagged while incomplete, `blockingReasons`), then verified,
 * then added by hand (counts as reviewed), then edited, then detected.
 *
 * `counts` is whether the takeoff counts the item (`countsInTakeoff`, the model's
 * `countsForReview`). A flagged item it leaves out (a reference-only or riser repeat,
 * excluded existing work) is not one of the sheet's items to review: it reads
 * `not_counted` ("Reference only" / "Not counted"), never "Needs review".
 */
export function displayStatus(entry: AnyItem, counts = true): DisplayStatus {
  if (needsReview(entry)) return counts ? 'needs_review' : 'not_counted';
  if (entry.item.status === 'verified') return 'verified';
  if (entry.item.source === 'manual') return 'added';
  return entry.item.status === 'edited' ? 'edited' : 'detected';
}

/** Sort order for `displayStatus`: what needs attention first. */
export const DISPLAY_STATUS_ORDER: Record<DisplayStatus, number> = {
  needs_review: 0,
  detected: 1,
  not_counted: 2,
  edited: 3,
  added: 4,
  verified: 5,
};

/**
 * "Reference only" when the item is drawn for reference (counted on another sheet), else
 * "Not counted" (a riser or detail repeat, existing work the project leaves out).
 */
export const notCountedLabel = (reference: boolean): string =>
  reference ? 'Reference only' : 'Not counted';

/** `displayStatus` in words, as the table and the hover card show it. */
export function displayStatusLabel(status: DisplayStatus, reference: boolean): string {
  switch (status) {
    case 'verified':
      return 'Verified';
    case 'needs_review':
      return 'Needs review';
    case 'not_counted':
      return notCountedLabel(reference);
    case 'added':
      return 'Added';
    case 'edited':
      return 'Edited';
    case 'detected':
      return 'Unverified';
  }
}

/**
 * Flagged items in reading order: horizontal bands top to bottom, left to right within a
 * band, so stepping through them sweeps the sheet instead of jumping around.
 */
export function buildReviewQueue(
  detail: Pick<SheetDetail, 'pipes' | 'fittings' | 'fixtures'>,
  sheetHeight: number,
  include: (entry: AnyItem) => boolean = () => true,
): ItemKey[] {
  const band = Math.max(sheetHeight / 8, 1);
  const flagged: { key: ItemKey; row: number; x: number; y: number }[] = [];
  const add = (entry: AnyItem) => {
    if (!needsReview(entry) || !include(entry)) return;
    const [x, y] = anyItemAnchor(entry);
    flagged.push({ key: itemKey(entry.kind, entry.item.id), row: Math.floor(y / band), x, y });
  };
  for (const item of detail.pipes) add({ kind: 'pipe', item });
  for (const item of detail.fittings) add({ kind: 'fitting', item });
  for (const item of detail.fixtures) add({ kind: 'fixture', item });
  flagged.sort((a, b) => a.row - b.row || a.x - b.x || a.y - b.y);
  return flagged.map((f) => f.key);
}

/**
 * Next (or previous) flagged item. When `current` is in the queue, step from it; otherwise
 * continue from `lastIndex` (the position the previous item had before it was verified and
 * left the queue), so verifying an item and pressing N moves on rather than restarting.
 */
export function stepReviewQueue(
  queue: readonly ItemKey[],
  current: ItemKey | null,
  direction: 1 | -1,
  lastIndex = -1,
): { key: ItemKey; index: number } | null {
  if (queue.length === 0) return null;
  const at = current ? queue.indexOf(current) : -1;
  let index: number;
  if (at >= 0) {
    index = (at + direction + queue.length) % queue.length;
  } else if (lastIndex >= 0) {
    // The item at lastIndex was removed: the one that slid into its place is "next".
    index =
      direction === 1 ? lastIndex % queue.length : (lastIndex - 1 + queue.length) % queue.length;
  } else {
    index = direction === 1 ? 0 : queue.length - 1;
  }
  return { key: queue[index]!, index };
}
