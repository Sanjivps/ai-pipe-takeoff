/**
 * Sharp close-ups. The sheet image is rendered once (150 dpi, `SheetOut.image_dpi`); zoomed in
 * past that density the viewer asks the server for the visible part of the sheet at a higher
 * resolution (`GET /api/sheets/{id}/image/region`) and draws it over the sheet image.
 */
import type { BBox } from '@/api/types';

/** Resolutions asked for (dpi). Each turns the 18 pt grid into whole pixels. */
export const CLOSE_UP_DPIS = [200, 300, 400, 600, 800, 1200] as const;
/** Close-up rectangles start on this grid (sheet points): whole pixels at every dpi above. */
export const CLOSE_UP_GRID_PT = 18;
/** The server's limit on one close-up (pixels). */
export const CLOSE_UP_MAX_PIXELS = 16_000_000;
/** Ask for a close-up only once the sheet image is this much coarser than the screen. */
const UNDERSAMPLED = 1.25;
/** Extra around the visible part, as a fraction of its size on each side (small pans). */
const MARGIN = 0.1;

export interface CloseUp {
  /** Rectangle asked for, sheet points (x, y on the grid; clipped to the sheet). */
  x: number;
  y: number;
  w: number;
  h: number;
  dpi: number;
}

export interface CloseUpSheet {
  width: number;
  height: number;
  image_dpi: number;
}

const floorTo = (v: number, step: number) => Math.floor(v / step) * step;
const ceilTo = (v: number, step: number) => Math.ceil(v / step) * step;

/**
 * The close-up for a view of `visible` (sheet rect) at `scale` CSS px per pt on a screen with
 * `dpr` device pixels per CSS px, or null while the sheet image is sharp enough.
 */
export function closeUpFor(
  visible: BBox,
  scale: number,
  dpr: number,
  sheet: CloseUpSheet,
  maxPixels = CLOSE_UP_MAX_PIXELS,
): CloseUp | null {
  const base = sheet.image_dpi > 0 ? sheet.image_dpi : 150;
  const needed = scale * Math.max(dpr, 1) * 72;
  if (!(needed > base * UNDERSAMPLED)) return null;
  const mx = (visible[2] - visible[0]) * MARGIN;
  const my = (visible[3] - visible[1]) * MARGIN;
  const x0 = Math.max(0, floorTo(visible[0] - mx, CLOSE_UP_GRID_PT));
  const y0 = Math.max(0, floorTo(visible[1] - my, CLOSE_UP_GRID_PT));
  const x1 = Math.min(sheet.width, ceilTo(visible[2] + mx, CLOSE_UP_GRID_PT));
  const y1 = Math.min(sheet.height, ceilTo(visible[3] + my, CLOSE_UP_GRID_PT));
  if (x1 - x0 < 1 || y1 - y0 < 1) return null;
  // The first resolution that covers the screen, or the finest one that fits the pixel limit.
  const fits = CLOSE_UP_DPIS.filter(
    (d) => d > base && (x1 - x0) * (y1 - y0) * (d / 72) ** 2 <= maxPixels,
  );
  if (fits.length === 0) return null;
  const dpi = fits.find((d) => d >= needed) ?? fits[fits.length - 1]!;
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0, dpi };
}

/** The sheet rectangle the server's image covers: the request widened to whole pixels. */
export function closeUpRect(c: CloseUp): { x: number; y: number; w: number; h: number } {
  const s = c.dpi / 72;
  const x0 = Math.floor(c.x * s + 0.001) / s;
  const y0 = Math.floor(c.y * s + 0.001) / s;
  const x1 = Math.ceil((c.x + c.w) * s - 0.001) / s;
  const y1 = Math.ceil((c.y + c.h) * s - 0.001) / s;
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

export function closeUpPath(sheetId: string, c: CloseUp): string {
  const n = (v: number) => String(Math.round(v * 100) / 100);
  return `/api/sheets/${encodeURIComponent(sheetId)}/image/region?x=${n(c.x)}&y=${n(c.y)}&w=${n(c.w)}&h=${n(c.h)}&dpi=${c.dpi}`;
}
