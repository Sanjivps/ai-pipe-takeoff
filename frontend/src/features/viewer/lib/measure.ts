/**
 * Scale lookup and length display for the canvas tools.
 *
 * A sheet can hold several views with their own scale (a 1/4" plan next to an NTS riser).
 * Lengths drawn on the canvas use the scale of the smallest view containing the point, then
 * the sheet scale. NTS views never produce a length.
 */
import type { BBox, Point, ScaleOut, SheetOut, ViewOut } from '@/api/types';
import { bboxArea, bboxContainsPoint, distance, polylineLength } from '@/lib/geometry';
import { formatFeetInches } from '@/lib/format';

export interface EffectiveScale {
  /** Points per foot, or null when the location has no usable scale. */
  ptsPerFt: number | null;
  /** Where the scale came from. */
  from: 'view' | 'sheet' | 'none';
  /** The location is inside a "not to scale" view. */
  nts: boolean;
  view: ViewOut | null;
}

const usable = (s: ScaleOut | null | undefined): number | null =>
  s && !s.nts && s.pts_per_ft != null && Number.isFinite(s.pts_per_ft) && s.pts_per_ft > 0
    ? s.pts_per_ft
    : null;

/** Smallest view whose bbox contains `p` (views can nest: a detail inside a plan border). */
export function viewAt(views: readonly ViewOut[], p: Point): ViewOut | null {
  let best: ViewOut | null = null;
  let bestArea = Infinity;
  for (const view of views) {
    if (!bboxContainsPoint(view.bbox, p)) continue;
    const area = bboxArea(view.bbox);
    if (area < bestArea) {
      best = view;
      bestArea = area;
    }
  }
  return best;
}

/** Scale that applies at `p` on `sheet`. */
export function scaleAt(sheet: Pick<SheetOut, 'scale' | 'views'>, p: Point): EffectiveScale {
  const view = viewAt(sheet.views, p);
  if (view) {
    if (view.scale.nts) return { ptsPerFt: null, from: 'view', nts: true, view };
    const v = usable(view.scale);
    if (v != null) return { ptsPerFt: v, from: 'view', nts: false, view };
  }
  const s = usable(sheet.scale);
  if (s != null) return { ptsPerFt: s, from: 'sheet', nts: false, view };
  return { ptsPerFt: null, from: 'none', nts: Boolean(sheet.scale.nts), view };
}

/** Length in feet of a polyline drawn on the sheet, or null without a scale. */
export function lengthFtAt(
  sheet: Pick<SheetOut, 'scale' | 'views'>,
  points: readonly Point[],
): number | null {
  const first = points[0];
  if (!first || points.length < 2) return null;
  const { ptsPerFt } = scaleAt(sheet, first);
  return ptsPerFt ? polylineLength(points) / ptsPerFt : null;
}

/** Points per foot from a two-point calibration, or null for unusable input. */
export function calibrationPtsPerFt(p1: Point, p2: Point, distanceFt: number): number | null {
  const d = distance(p1, p2);
  if (!(distanceFt > 0) || !Number.isFinite(distanceFt) || !(d > 0)) return null;
  return d / distanceFt;
}

export interface ScalePreset {
  label: string;
  /** Paper inches per foot. */
  inchesPerFt: number;
  ptsPerFt: number;
}

const preset = (label: string, inchesPerFt: number): ScalePreset => ({
  label,
  inchesPerFt,
  ptsPerFt: inchesPerFt * 72,
});

/** Common architectural scales, smallest first. Labels match the server's preset parser. */
export const SCALE_PRESETS: readonly ScalePreset[] = [
  preset('1/16" = 1\'-0"', 1 / 16),
  preset('3/32" = 1\'-0"', 3 / 32),
  preset('1/8" = 1\'-0"', 1 / 8),
  preset('3/16" = 1\'-0"', 3 / 16),
  preset('1/4" = 1\'-0"', 1 / 4),
  preset('3/8" = 1\'-0"', 3 / 8),
  preset('1/2" = 1\'-0"', 1 / 2),
  preset('3/4" = 1\'-0"', 3 / 4),
  preset('1" = 1\'-0"', 1),
];

/** The preset matching a pts/ft value (within 1%), if any. */
export function presetFor(ptsPerFt: number | null | undefined): ScalePreset | null {
  if (!ptsPerFt) return null;
  return SCALE_PRESETS.find((p) => Math.abs(p.ptsPerFt - ptsPerFt) / p.ptsPerFt < 0.01) ?? null;
}

/** Human description of a scale value: the preset label, or `1" = 6'-8"` style. */
export function describeScale(ptsPerFt: number | null | undefined): string | null {
  if (!ptsPerFt || !Number.isFinite(ptsPerFt) || ptsPerFt <= 0) return null;
  const p = presetFor(ptsPerFt);
  if (p) return p.label;
  // 1 paper inch = 72 pt = 72 / ptsPerFt feet.
  return `1" = ${formatFeetInches(72 / ptsPerFt)}`;
}

/** Length for display: feet-inches, or an em dash when unknown. */
export function formatLengthFtIn(feet: number | null | undefined): string {
  return formatFeetInches(feet ?? null);
}

/** Center and size helpers for framing a polyline's bbox. */
export function padBBox(b: BBox, minSize: number): BBox {
  const w = b[2] - b[0];
  const h = b[3] - b[1];
  const padX = Math.max(0, (minSize - w) / 2);
  const padY = Math.max(0, (minSize - h) / 2);
  return [b[0] - padX, b[1] - padY, b[2] + padX, b[3] + padY];
}

/** Short scale text for chips: `1/4" = 1'-0"`, `Not to scale`, or null when unknown. */
export function scaleShortText(sheet: Pick<SheetOut, 'scale'>): string | null {
  const s = sheet.scale;
  if (s.nts) return 'Not to scale';
  return describeScale(s.pts_per_ft) ?? s.text ?? null;
}

/**
 * Riser diagrams and detail sheets are drawn not to scale: their vertical pipe is counted
 * from the plans' riser notes and floor elevations, so a missing scale is expected there.
 */
export function isNotToScaleSheet(sheet: Pick<SheetOut, 'sheet_type' | 'scale'>): boolean {
  return (
    !sheet.scale.pts_per_ft &&
    (sheet.scale.nts || sheet.sheet_type === 'riser' || sheet.sheet_type === 'detail')
  );
}

/**
 * The scale is a provisional guess: the print size is not known (a reduced print with no
 * paper outline or dimensions), so lengths measured with it are provisional until the
 * estimator calibrates or picks the print size.
 */
export function scaleIsProvisional(s: ScaleOut | null | undefined): boolean {
  return Boolean(s?.needs_calibration) && s?.source !== 'calibrated' && !s?.nts;
}

/** The scale a pipe's stored length was measured with: its view's, else the sheet's. */
export function pipeScale(
  sheet: Pick<SheetOut, 'scale' | 'views'>,
  pipe: { view_id?: number | null },
): ScaleOut {
  const view = pipe.view_id != null ? sheet.views.find((v) => v.id === pipe.view_id) : undefined;
  if (view && (view.scale.nts || usable(view.scale) != null)) return view.scale;
  return sheet.scale;
}

/** The pipe's length is provisional: measured with a scale whose print size isn't confirmed. */
export function lengthIsProvisional(
  sheet: Pick<SheetOut, 'scale' | 'views'>,
  pipe: { view_id?: number | null; length_ft?: number | null },
): boolean {
  return pipe.length_ft != null && scaleIsProvisional(pipeScale(sheet, pipe));
}

/** A length for display, `≈ 12'-3"` when it is provisional. */
export function formatPipeLength(feet: number | null | undefined, provisional: boolean): string {
  const text = formatLengthFtIn(feet);
  return provisional && feet != null ? `≈ ${text}` : text;
}

/** Does any scale on the sheet (its own or a counted view's) still wait for the print size? */
export function sheetHasProvisionalScale(sheet: Pick<SheetOut, 'scale' | 'views'>): boolean {
  return (
    scaleIsProvisional(sheet.scale) ||
    sheet.views.some((v) => !v.reference && scaleIsProvisional(v.scale))
  );
}

export interface PrintSizeChoice {
  label: string;
  factor: number;
  /** The scale this print size gives the sheet's main view. */
  ptsPerFt: number;
}

/**
 * The print sizes the estimator can pick for the sheet, with the scale each gives: from the
 * first scale (sheet, then views) whose value depends on the print size, or [] when none does.
 * `current` is the factor in use when the estimator already picked one.
 */
export function printSizeChoices(sheet: Pick<SheetOut, 'scale' | 'views'>): {
  choices: PrintSizeChoice[];
  current: number | null;
  provisional: boolean;
} {
  const scales = [sheet.scale, ...sheet.views.filter((v) => !v.reference).map((v) => v.scale)];
  const s = scales.find(
    (x) =>
      !x.nts &&
      x.printed_pts_per_ft != null &&
      x.printed_pts_per_ft > 0 &&
      (x.print_sizes?.length ?? 0) > 0,
  );
  if (!s || s.printed_pts_per_ft == null) return { choices: [], current: null, provisional: false };
  const printed = s.printed_pts_per_ft;
  const choices = (s.print_sizes ?? [])
    .filter((o) => Number.isFinite(o.factor) && o.factor > 0)
    .map((o) => ({ label: o.label, factor: o.factor, ptsPerFt: printed * o.factor }));
  const provisional = scaleIsProvisional(s);
  const used = usable(s);
  const current =
    !provisional && used != null
      ? (choices.find((c) => Math.abs(c.ptsPerFt - used) / used <= 0.005)?.factor ?? null)
      : null;
  return { choices, current, provisional };
}

/** A view's scale has a warning the estimator hasn't settled by calibrating it. */
export function viewScaleNeedsAttention(view: Pick<ViewOut, 'scale'>): boolean {
  return Boolean(view.scale.warning) && view.scale.source !== 'calibrated' && !view.scale.nts;
}

/**
 * True when the scale needs the estimator's attention: the sheet scale has a warning or is
 * missing (except on riser and detail sheets, which are not to scale), or any view's scale
 * has a warning that hasn't been calibrated away.
 */
export function scaleNeedsAttention(
  sheet: Pick<SheetOut, 'scale'> & Partial<Pick<SheetOut, 'views' | 'sheet_type'>>,
): boolean {
  const s = sheet.scale;
  const missing = !s.nts && !s.pts_per_ft;
  const expectedMissing =
    missing && (sheet.sheet_type === 'riser' || sheet.sheet_type === 'detail');
  const sheetWarn = Boolean(s.warning) || (missing && !expectedMissing);
  return sheetWarn || (sheet.views ?? []).some(viewScaleNeedsAttention);
}

/**
 * Whether the scale matters on this sheet: it is in the takeoff, or something was (or will
 * be) measured on it. Same rule as the Sheets tab (`hasCounts` in projects/sheetModel), so a
 * legend or cover sheet left out of the takeoff never warns about a missing scale.
 */
export function scaleMatters(sheet: Pick<SheetOut, 'included' | 'status' | 'counts'>): boolean {
  if (sheet.included) return true;
  const { pipes, fittings, fixtures } = sheet.counts;
  return sheet.status === 'ready' || pipes + fittings + fixtures > 0;
}

/** Plain-language source of a scale ("Read from the drawing", "Set by you"…). */
export const SCALE_SOURCE_LABEL: Record<ScaleOut['source'], string> = {
  text: 'Read from the drawing',
  measured: 'Measured from dimensions on the drawing',
  inferred: 'Estimated from the lettering size',
  calibrated: 'Set by you',
  llm: 'Read from the title block with AI assist',
  default: 'Project default',
  none: 'Not set',
};

/** (short side, long side) in inches of prints that are usually half-size reductions. */
const HALF_SIZE_SHEETS: readonly (readonly [number, number])[] = [
  [11, 17],
  [12, 18],
  [15, 21],
];

/**
 * `"11×17"` (etc.) when a page of `width`×`height` points matches a common half-size print,
 * else null. Mirrors the server's `half_size_format` (±1.5% plus a 0.05″ slack).
 */
export function halfSizeFormat(width: number, height: number): string | null {
  if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) {
    return null;
  }
  const [a, b] = [width / 72, height / 72].sort((x, y) => x - y) as [number, number];
  for (const [s, l] of HALF_SIZE_SHEETS) {
    if (Math.abs(a - s) <= 0.015 * s + 0.05 && Math.abs(b - l) <= 0.015 * l + 0.05) {
      return `${s}×${l}`;
    }
  }
  return null;
}
