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
