/**
 * Pure helpers for the Sheets tab: which group a sheet belongs to, what needs review,
 * filtering, and the text for scale and status chips.
 */
import { isSheetBusy } from '@/api/hooks';
import type { DocumentOut, SheetOut, SheetUpdate, TakeoffLine } from '@/api/types';
import { scaleIsProvisional } from '@/features/viewer/lib/measure';
import { sheetLabel } from '@/lib/sheetLabel';

/** `P1.0A`, or `Sheet 3 (unnumbered)` when the title block couldn't be read (`lib/sheetLabel`). */
export { sheetLabel };

/**
 * The sheet as a noun inside a sentence: "sheet P1.0A", or "Sheet 3 (unnumbered)" (whose label
 * already says "Sheet"). `capital` starts it with a capital letter, for titles and names.
 */
export function sheetName(
  sheet: Pick<SheetOut, 'sheet_number' | 'page_index'>,
  { capital = false }: { capital?: boolean } = {},
): string {
  if (!sheet.sheet_number?.trim()) return sheetLabel(sheet);
  return `${capital ? 'Sheet' : 'sheet'} ${sheetLabel(sheet)}`;
}

// ------------------------------------------------------------------ groups

export type SheetGroupKey = 'plumbing' | 'mechanical' | 'other';
export type DisciplineFilter = 'all' | 'plumbing' | 'mechanical';

export const SHEET_GROUPS: ReadonlyArray<{
  key: SheetGroupKey;
  title: string;
  description?: string;
}> = [
  { key: 'plumbing', title: 'Plumbing' },
  { key: 'mechanical', title: 'Mechanical' },
  {
    key: 'other',
    title: 'Other sheets',
    description:
      'Not analyzed automatically: specifications, schedules, legends, cover sheets, riser diagrams and other trades.',
  },
];

/**
 * Vertical pipe between floors (the takeoff's riser lines) per takeoff group, split by the
 * plan sheets its riser marks are on (`by_sheet`). Pipe that matches no sheet of `sheets`
 * (a label the takeoff spells differently) goes to the first group that has sheets in the
 * takeoff, so the groups always add up to the takeoff's vertical pipe.
 */
export function verticalByGroup(
  lines: readonly TakeoffLine[] | undefined,
  sheets: readonly SheetOut[],
): Partial<Record<SheetGroupKey, number>> {
  const out: Partial<Record<SheetGroupKey, number>> = {};
  if (!lines) return out;
  const groupOf = new Map<string, SheetGroupKey>();
  for (const s of sheets) if (s.included) groupOf.set(sheetLabel(s), sheetGroupKey(s));
  let unmatched = 0;
  for (const line of lines) {
    if (line.category !== 'pipe' || line.item_type !== 'riser') continue;
    let matched = 0;
    for (const [label, ft] of Object.entries(line.by_sheet ?? {})) {
      const key = groupOf.get(label);
      if (!key || !Number.isFinite(ft)) continue;
      out[key] = (out[key] ?? 0) + ft;
      matched += ft;
    }
    unmatched += Math.max(0, (line.quantity || 0) - matched);
  }
  const first = [...groupOf.values()].find((k) => k !== 'other');
  if (unmatched > 0 && first) out[first] = (out[first] ?? 0) + unmatched;
  return out;
}

/** Sheet types that carry no measurable piping. */
const NON_TAKEOFF_TYPES = new Set(['specs', 'schedule', 'legend', 'cover']);

/** Disciplines whose sheets are listed under each takeoff group. */
const GROUP_DISCIPLINES: Record<Exclude<SheetGroupKey, 'other'>, ReadonlySet<string>> = {
  // Combined MEP sheets mostly carry plumbing piping; they are reviewed with plumbing.
  plumbing: new Set(['plumbing', 'mep']),
  mechanical: new Set(['mechanical']),
};

/**
 * Group of a sheet. Plumbing and mechanical drawings go to their discipline; documents
 * without piping (specs, schedules, legends, cover) and other / unknown disciplines go
 * to "Other sheets".
 *
 * Image-only plumbing or mechanical plans stay in their discipline (with an "Image-only"
 * badge): automatic detection can't run on them, but they are still taken off by hand.
 * Sheets the classifier skipped as "not a piping plan" go to "Other sheets".
 */
export function sheetGroupKey(
  sheet: Pick<SheetOut, 'discipline' | 'sheet_type' | 'status' | 'is_raster'>,
): SheetGroupKey {
  if (NON_TAKEOFF_TYPES.has(sheet.sheet_type)) return 'other';
  if (sheet.status === 'skipped' && !sheet.is_raster) return 'other';
  if (GROUP_DISCIPLINES.plumbing.has(sheet.discipline)) return 'plumbing';
  if (GROUP_DISCIPLINES.mechanical.has(sheet.discipline)) return 'mechanical';
  // A sheet that couldn't be read (its title block neither) is a failure to deal with, not a
  // sheet without piping: it waits under Plumbing, the first takeoff group, with its badge.
  if (sheet.status === 'error') return 'plumbing';
  return 'other';
}

/** Sheets split into the three groups, keeping the server order (document, page). */
export function groupSheets(sheets: readonly SheetOut[]): Record<SheetGroupKey, SheetOut[]> {
  const groups: Record<SheetGroupKey, SheetOut[]> = { plumbing: [], mechanical: [], other: [] };
  for (const sheet of sheets) groups[sheetGroupKey(sheet)].push(sheet);
  return groups;
}

/** Sheet types that are taken off (anything else is listed under "Other sheets"). */
const TAKEOFF_TYPES = new Set(['plan', 'enlarged_plan', 'riser', 'detail']);

/**
 * The PATCH that lists a sheet under Plumbing or Mechanical: sets the discipline and, when
 * the type isn't a drawing that is taken off, makes it a plan.
 */
export function moveToGroupPatch(
  sheet: Pick<SheetOut, 'sheet_type'>,
  group: Exclude<SheetGroupKey, 'other'>,
): SheetUpdate {
  const patch: SheetUpdate = { discipline: group };
  if (!TAKEOFF_TYPES.has(sheet.sheet_type)) patch.sheet_type = 'plan';
  return patch;
}

/**
 * Whether a sheet moved into a takeoff group must be re-analyzed to get there: vector
 * sheets the classifier skipped have no detection yet (and stay under "Other sheets" while
 * skipped). Image-only sheets are taken off by hand, so they move as they are.
 */
export function needsAnalysisAfterMove(sheet: Pick<SheetOut, 'status' | 'is_raster'>): boolean {
  return sheet.status === 'skipped' && !sheet.is_raster;
}

/**
 * A sheet needs the estimator's review when it counts toward the takeoff and has not been
 * marked reviewed yet (and is not still being analyzed). Every sheet in the takeoff counts,
 * also one listed under Other sheets (a riser diagram, a scan taken off by hand): the same
 * count as the project header's "Sheets reviewed" and the takeoff's "not marked reviewed".
 */
export function needsReview(sheet: SheetOut): boolean {
  return sheet.included && !sheet.reviewed && !isSheetBusy(sheet);
}

export interface SheetFilters {
  discipline: DisciplineFilter;
  needsReviewOnly: boolean;
}

export function matchesFilters(sheet: SheetOut, filters: SheetFilters): boolean {
  if (filters.discipline !== 'all' && sheetGroupKey(sheet) !== filters.discipline) return false;
  if (filters.needsReviewOnly && !needsReview(sheet)) return false;
  return true;
}

// ------------------------------------------------------------------ labels

type LabelledSheet = Pick<
  SheetOut,
  'id' | 'document_id' | 'page_index' | 'sheet_number' | 'included'
>;

/** File names by document id. */
export type FileNames = ReadonlyMap<string, string>;

export function fileNamesOf(documents: readonly Pick<DocumentOut, 'id' | 'filename'>[] = []) {
  return new Map(documents.map((d) => [d.id, d.filename]));
}

export interface SharedNumber {
  /** What tells this sheet apart from the others: `Set rev A.pdf`, `Set.pdf (file 2)`, `sheet 4 of Set.pdf`. */
  source: string;
  /**
   * What the takeoff appends to the sheet number (`backend/app/takeoff/compute.py`
   * `sheet_labels`): ` (Set rev A.pdf)`, ` (file 2)` or ` #2`.
   */
  suffix: string;
  /** The sheet is included and so is another sheet with its number: it counts twice. */
  countedTwice: boolean;
}

/**
 * Sheets whose number (label) is shared with another of `sheets`: the same set uploaded
 * twice, or a revision next to the original. Each gets what tells it apart, the way the
 * takeoff labels it: the file name when every copy is in a different file with a different
 * name, else the file's position (`file 2`), else the page. Sheets are in server order
 * (upload order, then page), which numbers the copies.
 */
export function sharedSheetNumbers(
  sheets: readonly LabelledSheet[],
  fileNames: FileNames,
): Map<string, SharedNumber> {
  const groups = new Map<string, LabelledSheet[]>();
  for (const sheet of sheets) {
    const label = sheetLabel(sheet);
    const group = groups.get(label);
    if (group) group.push(sheet);
    else groups.set(label, [sheet]);
  }
  const out = new Map<string, SharedNumber>();
  for (const group of groups.values()) {
    if (group.length < 2) continue;
    const names = group.map((s) => fileNames.get(s.document_id));
    const distinctNames = names.every(Boolean) && new Set(names).size === group.length;
    const distinctFiles = new Set(group.map((s) => s.document_id)).size === group.length;
    const included = group.filter((s) => s.included).length;
    group.forEach((sheet, i) => {
      const name = names[i];
      let source: string;
      let suffix: string;
      if (distinctNames && name) {
        source = name;
        suffix = ` (${name})`;
      } else if (distinctFiles) {
        source = name ? `${name} (file ${i + 1})` : `File ${i + 1}`;
        suffix = ` (file ${i + 1})`;
      } else {
        // Its position in the set, counted from 1 like an unnumbered sheet's label.
        source = `Sheet ${sheet.page_index + 1}${name ? ` of ${name}` : ''}`;
        suffix = ` #${i + 1}`;
      }
      out.set(sheet.id, { source, suffix, countedTwice: sheet.included && included > 1 });
    });
  }
  return out;
}

export type ChipTone = 'ok' | 'muted' | 'warning';

export interface ScaleChip {
  label: string;
  tone: ChipTone;
  /** Explanation for the tooltip. */
  hint: string;
}

const SCALE_SOURCE_HINT: Record<string, string> = {
  text: 'Read from the drawing.',
  measured: 'Measured from dimensions on the drawing.',
  inferred:
    'Estimated from the lettering size: it looks like a half-size print. Calibrate to confirm.',
  calibrated: 'Set by you.',
  llm: 'Read by AI assist. Check it against a known dimension.',
  default: 'Assumed, not read from the drawing. Check it before trusting lengths.',
};

/**
 * Architectural scale for a points-per-foot value when it is a clean fraction:
 * 18 pt/ft -> `1/4" = 1'-0"`, 72 -> `1" = 1'-0"`. Returns null otherwise.
 */
export function architecturalScale(ptsPerFt: number): string | null {
  if (!Number.isFinite(ptsPerFt) || ptsPerFt <= 0) return null;
  const inchesPerFoot = ptsPerFt / 72;
  const sixteenths = Math.round(inchesPerFoot * 16);
  if (sixteenths < 1 || Math.abs(sixteenths / 16 - inchesPerFoot) > 1e-3) return null;
  const whole = Math.floor(sixteenths / 16);
  let num = sixteenths % 16;
  let den = 16;
  while (num > 0 && num % 2 === 0) {
    num /= 2;
    den /= 2;
  }
  const inches = num === 0 ? `${whole}` : whole > 0 ? `${whole}-${num}/${den}` : `${num}/${den}`;
  return `${inches}" = 1'-0"`;
}

/**
 * The first drawing view whose scale needs checking: it has a numeric scale but carries a
 * warning (a half-size suspicion, measured differing from the printed scale) and nobody has
 * calibrated it. Views marked not to scale are fine. Returns the warning, prefixed with the
 * view's name when it has one, or null.
 */
export function viewScaleWarning(sheet: Pick<SheetOut, 'views'>): string | null {
  for (const view of sheet.views ?? []) {
    const s = view.scale;
    if (!s || s.nts || !s.warning || s.source === 'calibrated') continue;
    if (s.pts_per_ft == null || !(s.pts_per_ft > 0)) continue;
    const name = view.title?.trim() || view.number?.trim();
    return name ? `${name}: ${s.warning}` : s.warning;
  }
  return null;
}

/**
 * Scale chip for a sheet card: what the scale is and whether it can be trusted. While the
 * sheet waits for or is in analysis (`status`), a scale not read yet is pending, not missing.
 */
export function scaleChip(
  sheet: Pick<SheetOut, 'scale'> & Partial<Pick<SheetOut, 'views' | 'status'>>,
): ScaleChip {
  const { scale } = sheet;
  const unread = !scale.nts && (scale.pts_per_ft == null || !(scale.pts_per_ft > 0));
  if (unread && (sheet.status === 'pending' || sheet.status === 'analyzing')) {
    return {
      label: 'Scale pending',
      tone: 'muted',
      hint: 'The scale is read from the drawing when the analysis finishes.',
    };
  }
  if (scale.nts) {
    return {
      label: 'NTS',
      tone: 'muted',
      hint: 'Not to scale: pipe lengths aren’t measured on this sheet.',
    };
  }
  if (scale.pts_per_ft == null || !(scale.pts_per_ft > 0)) {
    return {
      label: 'No scale',
      tone: 'warning',
      hint: scale.warning ?? 'Set the scale in the viewer so pipe lengths can be measured.',
    };
  }
  // The scale in use (pts_per_ft) wins over the printed text: they differ on half-size
  // sets, where the scale is measured from the dimensions (or estimated from the lettering).
  const base =
    architecturalScale(scale.pts_per_ft) ||
    scale.text?.trim() ||
    (scale.source === 'calibrated' ? 'Calibrated' : 'Custom scale');
  // The print size isn't known (sheet or a counted view): the lengths are provisional.
  const provisional =
    scaleIsProvisional(scale) ||
    (sheet.views ?? []).some((v) => !v.reference && scaleIsProvisional(v.scale));
  const label = provisional
    ? `${base} (provisional)`
    : scale.source === 'measured'
      ? `${base} (measured)`
      : scale.source === 'inferred'
        ? `${base} (estimated)`
        : base;
  // A view of the sheet can need checking even when the sheet's own scale looks fine
  // (a half-size enlarged plan next to a full-size main plan).
  const viewWarning = viewScaleWarning({ views: sheet.views ?? [] });
  const risky =
    provisional || Boolean(scale.warning) || scale.source === 'default' || viewWarning !== null;
  return {
    label,
    tone: risky ? 'warning' : 'ok',
    hint: scale.warning ?? viewWarning ?? SCALE_SOURCE_HINT[scale.source] ?? 'Scale set.',
  };
}

export type StatusKind =
  'queued' | 'analyzing' | 'ready' | 'image-only' | 'not-analyzed' | 'riser-diagram' | 'failed';

export interface StatusInfo {
  kind: StatusKind;
  label: string;
  tone: 'neutral' | 'accent' | 'success' | 'warning' | 'danger';
}

/**
 * Status badge for a sheet card. A skipped image-only page reads "Scanned" (that is why it
 * was skipped); see `showImageOnlyBadge` for image-only pages in other states. A riser
 * diagram isn't analyzed on purpose (vertical pipe is counted from the plans' riser marks),
 * so it gets no badge (`riser-diagram`): its type already says what it is.
 */
export function sheetStatus(
  sheet: Pick<SheetOut, 'status' | 'is_raster'> & Partial<Pick<SheetOut, 'sheet_type'>>,
): StatusInfo {
  switch (sheet.status) {
    case 'pending':
      return { kind: 'queued', label: 'Waiting to start', tone: 'neutral' };
    case 'analyzing':
      return { kind: 'analyzing', label: 'Analyzing', tone: 'accent' };
    case 'error':
      return { kind: 'failed', label: 'Analysis failed', tone: 'danger' };
    case 'skipped':
      return sheet.is_raster
        ? { kind: 'image-only', label: 'Scanned', tone: 'neutral' }
        : sheet.sheet_type === 'riser'
          ? { kind: 'riser-diagram', label: 'Riser diagram', tone: 'neutral' }
          : { kind: 'not-analyzed', label: 'Not analyzed', tone: 'neutral' };
    case 'ready':
    default:
      return { kind: 'ready', label: 'Ready', tone: 'success' };
  }
}

/** An extra "Image-only" badge for image pages whose status badge doesn't already say so. */
export function showImageOnlyBadge(sheet: Pick<SheetOut, 'status' | 'is_raster'>): boolean {
  return sheet.is_raster && sheet.status !== 'skipped';
}

/** Whether the card should show item counts (anything detected or drawn by hand). */
export function hasCounts(sheet: Pick<SheetOut, 'status' | 'counts'>): boolean {
  const { pipes, fittings, fixtures } = sheet.counts;
  return sheet.status === 'ready' || pipes + fittings + fixtures > 0;
}
