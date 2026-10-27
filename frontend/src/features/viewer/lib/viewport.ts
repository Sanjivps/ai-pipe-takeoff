/**
 * Viewport math for the sheet canvas.
 *
 * The canvas is an `<svg>` whose user space is display-space PDF points. A `Viewport` maps
 * sheet points to screen pixels (relative to the canvas element's top-left corner):
 *
 *     screen = sheet * scale + (tx, ty)          sheet = (screen - (tx, ty)) / scale
 *
 * The SVG `viewBox` is derived from it (`viewBoxFor`), so overlays stay in sheet points and
 * `vector-effect: non-scaling-stroke` keeps strokes a constant width on screen.
 * Everything here is pure; `ViewportController` (canvas/viewportController.ts) applies it.
 */
import type { BBox, Point } from '@/api/types';
import { clamp } from '@/lib/geometry';

export interface Viewport {
  /** Screen pixels per sheet point. */
  scale: number;
  tx: number;
  ty: number;
}

export interface Size {
  width: number;
  height: number;
}

export interface ScaleLimits {
  min: number;
  max: number;
}

/**
 * Absolute zoom limits (px per pt). 1 = 100%: one point per CSS pixel. The top, 1600%, is
 * about where the finest close-up (1200 dpi, `closeUp.ts`) still has a pixel per screen pixel.
 */
export const ABS_MIN_SCALE = 0.02;
export const ABS_MAX_SCALE = 16;

/** Multiplicative zoom step for buttons and +/- keys. */
export const ZOOM_STEP = 1.25;

export const IDENTITY: Viewport = { scale: 1, tx: 0, ty: 0 };

export function sheetToScreen(v: Viewport, p: Point): Point {
  return [p[0] * v.scale + v.tx, p[1] * v.scale + v.ty];
}

export function screenToSheet(v: Viewport, p: Point): Point {
  return [(p[0] - v.tx) / v.scale, (p[1] - v.ty) / v.scale];
}

/** Convert a distance in screen pixels to sheet points at the current zoom. */
export function screenDistToSheet(v: Viewport, px: number): number {
  return px / v.scale;
}

/** The `viewBox` (x, y, w, h) that shows exactly what `v` maps onto a container of `size`. */
export function viewBoxFor(v: Viewport, size: Size): [number, number, number, number] {
  const w = Math.max(size.width, 1);
  const h = Math.max(size.height, 1);
  return [-v.tx / v.scale, -v.ty / v.scale, w / v.scale, h / v.scale];
}

/** Zoom limits relative to the fit-to-screen scale: from 1/4 of fit up to a hard max. */
export function scaleLimits(fitScale: number): ScaleLimits {
  const min = clamp(fitScale / 4, ABS_MIN_SCALE, ABS_MAX_SCALE);
  return { min, max: Math.max(ABS_MAX_SCALE, min) };
}

/**
 * Viewport that fits `rect` (sheet points) into `container`, centered, with `padding` px on
 * every side. Degenerate input yields a sane viewport instead of NaN/Infinity.
 */
export function fitRect(
  rect: BBox,
  container: Size,
  padding = 24,
  maxScale = ABS_MAX_SCALE,
): Viewport {
  const rw = Math.max(rect[2] - rect[0], 1e-6);
  const rh = Math.max(rect[3] - rect[1], 1e-6);
  const cw = Math.max(container.width - padding * 2, 1);
  const ch = Math.max(container.height - padding * 2, 1);
  const scale = clamp(Math.min(cw / rw, ch / rh), ABS_MIN_SCALE, maxScale);
  const cx = (rect[0] + rect[2]) / 2;
  const cy = (rect[1] + rect[3]) / 2;
  return {
    scale,
    tx: container.width / 2 - cx * scale,
    ty: container.height / 2 - cy * scale,
  };
}

/** Fit the whole sheet. */
export function fitSheet(sheet: Size, container: Size, padding = 24): Viewport {
  return fitRect([0, 0, sheet.width, sheet.height], container, padding);
}

/**
 * Zoom by `factor` keeping the sheet point under `anchor` (screen px) fixed — "zoom toward the
 * cursor". The resulting scale is clamped to `limits`.
 */
export function zoomAt(
  v: Viewport,
  factor: number,
  anchor: Point,
  limits: ScaleLimits = { min: ABS_MIN_SCALE, max: ABS_MAX_SCALE },
): Viewport {
  if (!Number.isFinite(factor) || factor <= 0) return v;
  const scale = clamp(v.scale * factor, limits.min, limits.max);
  if (scale === v.scale) return v;
  const [sx, sy] = screenToSheet(v, anchor);
  return { scale, tx: anchor[0] - sx * scale, ty: anchor[1] - sy * scale };
}

/** Set an absolute scale around `anchor`. */
export function zoomTo(v: Viewport, scale: number, anchor: Point, limits?: ScaleLimits): Viewport {
  return zoomAt(v, scale / v.scale, anchor, limits);
}

export function panBy(v: Viewport, dx: number, dy: number): Viewport {
  return { scale: v.scale, tx: v.tx + dx, ty: v.ty + dy };
}

/**
 * Keep at least `margin` px of the sheet on screen so it can't be panned out of reach.
 */
export function clampPan(v: Viewport, sheet: Size, container: Size, margin = 64): Viewport {
  const w = sheet.width * v.scale;
  const h = sheet.height * v.scale;
  const m = Math.min(margin, w / 2, h / 2);
  const tx = clamp(v.tx, m - w, container.width - m);
  const ty = clamp(v.ty, m - h, container.height - m);
  return tx === v.tx && ty === v.ty ? v : { scale: v.scale, tx, ty };
}

/**
 * Viewport centered on `rect`. Zooms out when the rect doesn't fit (with `padding` px), zooms
 * in up to `minScale` so small items get context-preserving magnification, and otherwise
 * keeps the current zoom so stepping between items doesn't make the drawing jump in size.
 * `maxScale` caps the zoom used to fit tiny items.
 */
export function frameRect(
  current: Viewport,
  rect: BBox,
  container: Size,
  {
    padding = 96,
    maxScale = 4,
    minScale = 0,
  }: { padding?: number; maxScale?: number; minScale?: number } = {},
): Viewport {
  const fit = fitRect(rect, container, padding, maxScale).scale;
  const scale = Math.min(fit, Math.max(current.scale, minScale));
  const cx = (rect[0] + rect[2]) / 2;
  const cy = (rect[1] + rect[3]) / 2;
  return { scale, tx: container.width / 2 - cx * scale, ty: container.height / 2 - cy * scale };
}

/** True when `rect` (sheet pts) is fully visible with `inset` px to spare. */
export function isRectVisible(v: Viewport, rect: BBox, container: Size, inset = 24): boolean {
  const [x0, y0] = sheetToScreen(v, [rect[0], rect[1]]);
  const [x1, y1] = sheetToScreen(v, [rect[2], rect[3]]);
  return (
    x0 >= inset && y0 >= inset && x1 <= container.width - inset && y1 <= container.height - inset
  );
}

/**
 * Zoom factor for a wheel event. Pixel-mode trackpad pinches produce small deltas and
 * line-mode mouse wheels larger ones; both map to a smooth exponential factor.
 */
export function wheelZoomFactor(deltaY: number, deltaMode = 0): number {
  const px = deltaMode === 1 ? deltaY * 16 : deltaMode === 2 ? deltaY * 400 : deltaY;
  const clamped = clamp(px, -120, 120);
  return Math.exp(-clamped * 0.0045);
}

/** Linear interpolation between viewports in log-scale space (natural-feeling zoom). */
export function lerpViewport(a: Viewport, b: Viewport, t: number, size: Size): Viewport {
  const k = clamp(t, 0, 1);
  const scale = Math.exp(Math.log(a.scale) + (Math.log(b.scale) - Math.log(a.scale)) * k);
  // Interpolate the sheet point at the container center so the motion stays centered.
  const center: Point = [size.width / 2, size.height / 2];
  const ca = screenToSheet(a, center);
  const cb = screenToSheet(b, center);
  const cx = ca[0] + (cb[0] - ca[0]) * k;
  const cy = ca[1] + (cb[1] - ca[1]) * k;
  return { scale, tx: center[0] - cx * scale, ty: center[1] - cy * scale };
}

/** Zoom level as a whole percentage (100% = one point per CSS pixel). */
export function zoomPercent(v: Viewport): number {
  return Math.round(v.scale * 100);
}

export function viewportsEqual(a: Viewport, b: Viewport, eps = 1e-6): boolean {
  return (
    Math.abs(a.scale - b.scale) < eps && Math.abs(a.tx - b.tx) < eps && Math.abs(a.ty - b.ty) < eps
  );
}
