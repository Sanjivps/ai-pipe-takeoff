/**
 * Sheet-level figures and notices for the sheet panel: the counted footage per system (the
 * takeoff's rule: reference-only and riser/detail pipe is shown, not counted) and the
 * sheet's warnings in plain words.
 */
import type { PipeOut, SheetDetail, ViewOut } from '@/api/types';
import type { ReferenceRule } from '@/lib/referenceViews';
import { UNKNOWN_SYSTEM } from '@/lib/systems';

import { plainWarning } from './text';

/** View kinds whose auto-detected pipe repeats the plans (backend `REPEAT_VIEW_KINDS`). */
const REPEAT_VIEW_KINDS: ReadonlySet<ViewOut['kind']> = new Set(['riser', 'detail']);

export interface SystemRow {
  code: string;
  pipes: number;
  fittings: number;
  /** New pipe the takeoff counts on this sheet. */
  feet: number;
  /** Existing pipe: the takeoff leaves it out unless it is included. */
  existingFeet: number;
  /** Pipe shown for reference (counted on another sheet) or on a riser diagram or detail. */
  referenceFeet: number;
}

/**
 * Is this pipe left out of this sheet's takeoff because it repeats elsewhere? The same rule
 * as the takeoff (backend `uncounted_pipe_view_ids`): auto pipe in a reference-only view
 * that repeats everything, or in a riser diagram or detail view. Pipe drawn by hand counts.
 */
export function pipeIsUncounted(
  pipe: Pick<PipeOut, 'source' | 'view_id'>,
  views: readonly ViewOut[],
  rule: ReferenceRule | undefined,
): boolean {
  if (pipe.source === 'manual' || pipe.view_id == null) return false;
  if (rule?.all.has(pipe.view_id)) return true;
  const view = views.find((v) => v.id === pipe.view_id);
  return view ? REPEAT_VIEW_KINDS.has(view.kind) : false;
}

export function systemRows(detail: SheetDetail, rule?: ReferenceRule): SystemRow[] {
  const rows = new Map<string, SystemRow>();
  const row = (code: string) => {
    const key = (code || UNKNOWN_SYSTEM).toUpperCase();
    let r = rows.get(key);
    if (!r) {
      r = { code: key, pipes: 0, fittings: 0, feet: 0, existingFeet: 0, referenceFeet: 0 };
      rows.set(key, r);
    }
    return r;
  };
  const views = detail.sheet.views;
  for (const p of detail.pipes) {
    const r = row(p.system);
    r.pipes += 1;
    const len = p.length_ft ?? 0;
    if (pipeIsUncounted(p, views, rule)) r.referenceFeet += len;
    else if (p.existing) r.existingFeet += len;
    else r.feet += len;
  }
  for (const f of detail.fittings) row(f.system).fittings += 1;
  return [...rows.values()];
}

/**
 * Image-only sheets already explain themselves in the banner above the drawing: the
 * orchestrator's image-only notice and raster_extract's "could not be traced" notes.
 */
const isRasterNotice = (warning: string) =>
  /vector pdf|image-only|detected from a scanned image|scanned sheet to trace it automatically|scanned sheet could not be traced/i.test(
    warning,
  );

/** The orchestrator's note on a sheet it ruled out (`skipped_warning`). */
const isSkippedNotice = (warning: string) => /^Not analyzed automatically\b/i.test(warning);

/**
 * The analysis's "too little linework" note, expected on riser diagrams and details, and its
 * note on a riser diagram it left to the plans (the Scale section says how they count).
 */
const isLineworkNotice = (warning: string) =>
  /too little drawn linework|this is a riser diagram\./i.test(warning);

/** The analysis's notes that it failed or stopped on this sheet (backend `jobs`, orchestrator). */
const isFailureNotice = (warning: string) =>
  /analysis failed|was not analyzed|did not finish|couldn.t be analyzed/i.test(warning);

/** Shown when a failed sheet carries no failure note of its own. */
export const SHEET_FAILED_CHECK =
  'Automatic analysis failed on this sheet. Take it off by hand, or re-analyze it from More actions.';

/** The analysis's per-sheet tally of pipe with no size or no system (`pipe_network.py`). */
const PIPE_GAP_NOTICE = /^\d+ pipes? ha(?:s|ve) no (?:size|system)\b/i;

/**
 * Pipe on the sheet with no size or no system, among the pipe the takeoff counts here
 * (`countsForReview`), as of now: the analysis's own tally also counts reference-only and
 * riser repeats, and goes stale once the estimator fixes them.
 */
export interface PipeGaps {
  noSize: number;
  noSystem: number;
}

const pipeGapLines = ({ noSize, noSystem }: PipeGaps): string[] => [
  ...(noSize > 0
    ? [
        noSize === 1
          ? '1 pipe has no size. Review it and set the size.'
          : `${noSize} pipes have no size. Review them and set the size.`,
      ]
    : []),
  ...(noSystem > 0
    ? [
        noSystem === 1
          ? '1 pipe has no system. Review it and set the system.'
          : `${noSystem} pipes have no system. Review them and set the system.`,
      ]
    : []),
];

/**
 * The sheet's warnings in plain words, with the notices shown elsewhere left out. With
 * `gaps`, the analysis's "N pipes have no size / system" lines give way to the live count of
 * the pipe this sheet's takeoff counts (none: no line).
 */
export function sheetChecks(sheet: SheetDetail['sheet'], gaps?: PipeGaps): string[] {
  const notToScaleSheet = sheet.sheet_type === 'riser' || sheet.sheet_type === 'detail';
  const failed: string[] = [];
  const out: string[] = [];
  for (const w of sheet.warnings) {
    // A failed analysis is listed first and never filtered: it explains an empty sheet.
    if (isFailureNotice(w)) {
      const text = plainWarning(w);
      if (!failed.includes(text)) failed.push(text);
      continue;
    }
    // The scale warning is in the Scale section; scanned-sheet notices in the banner.
    if (w === sheet.scale.warning || (sheet.is_raster && isRasterNotice(w))) continue;
    // A scanned sheet left out of the takeoff says so in its banner (SheetBanners).
    if (sheet.is_raster && !sheet.included && isSkippedNotice(w)) continue;
    // Expected on riser diagrams and details; the Scale section explains how they count.
    if (notToScaleSheet && isLineworkNotice(w)) continue;
    // A half-size or scale note repeats the scale warning shown in the Scale section.
    if (sheet.scale.warning && /half-size|\bscale\b/i.test(w)) continue;
    if (gaps && PIPE_GAP_NOTICE.test(w)) continue;
    const text = plainWarning(w);
    if (!out.includes(text)) out.push(text);
  }
  if (sheet.status === 'error' && failed.length === 0) failed.push(SHEET_FAILED_CHECK);
  if (gaps) out.unshift(...pipeGapLines(gaps));
  // Things to act on first; notes about reference-only areas (nothing to fix) last.
  const info = (t: string) => /for reference|drawn enlarged|counted on/i.test(t);
  return [...failed, ...out.filter((t) => !info(t)), ...out.filter(info)];
}

/**
 * Why an empty sheet stays empty, instead of "Draw it with Draw pipe": a riser diagram or a
 * detail repeats what the plans count (drawing it would count it twice), and a sheet left
 * out of the takeoff was not traced. Null for a sheet where drawing is the next step.
 */
export function emptySheetNote(sheet: {
  included: boolean;
  sheet_type: string;
}): { title: string; detail: string } | null {
  if (!sheet.included)
    return { title: 'Not in the takeoff.', detail: 'Nothing was traced on this sheet.' };
  if (sheet.sheet_type === 'riser')
    return {
      title: 'Vertical pipe from this diagram is counted on the plans.',
      detail: 'Nothing to draw here.',
    };
  if (sheet.sheet_type === 'detail')
    return {
      title: 'Details repeat what is counted on the plans.',
      detail: 'Nothing to draw here.',
    };
  return null;
}
