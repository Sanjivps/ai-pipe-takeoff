/**
 * Plain-language names for the line styles (pens) found on a drawing, and the order the
 * "Line styles" panel lists them in.
 */
import type { StyleStatOut } from '@/api/types';

/** Weight word for a pen width in points. */
export function weightName(widthPt: number): string {
  if (!Number.isFinite(widthPt) || widthPt <= 0) return 'Thin';
  if (widthPt < 0.35) return 'Fine';
  if (widthPt < 0.65) return 'Thin';
  if (widthPt < 1.1) return 'Medium';
  return 'Heavy';
}

/** Rough color word for a `#rrggbb` pen color (null for black/unknown). */
export function colorName(hex: string): string | null {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return null;
  const n = parseInt(m[1]!, 16);
  const r = (n >> 16) / 255;
  const g = ((n >> 8) & 0xff) / 255;
  const b = (n & 0xff) / 255;
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const l = (max + min) / 2;
  const d = max - min;
  if (d < 0.12) {
    if (l < 0.2) return null; // black: the default, not worth naming
    return l > 0.8 ? 'light gray' : 'gray';
  }
  let h: number;
  if (max === r) h = ((g - b) / d) % 6;
  else if (max === g) h = (b - r) / d + 2;
  else h = (r - g) / d + 4;
  h = (h * 60 + 360) % 360;
  if (h < 15 || h >= 340) return 'red';
  if (h < 45) return l < 0.35 ? 'brown' : 'orange';
  if (h < 70) return l < 0.35 ? 'olive' : 'yellow';
  if (h < 160) return 'green';
  if (h < 200) return 'teal';
  if (h < 255) return 'blue';
  if (h < 290) return 'purple';
  return 'magenta';
}

/** "Medium dashed blue line" style description of a pen. */
export function describeLineStyle(style: Pick<StyleStatOut, 'width' | 'dashes' | 'color'>): string {
  const dashed = style.dashes.trim() !== '';
  const color = colorName(style.color);
  return `${weightName(style.width)} ${dashed ? 'dashed' : 'solid'}${color ? ` ${color}` : ''} line`;
}

/**
 * Styles worth listing: no fills, pens read as pipe first (most segments first), then the
 * rest by segment count.
 */
export function orderLineStyles(stats: readonly StyleStatOut[]): StyleStatOut[] {
  const isPipe = (s: StyleStatOut) => s.classification != null;
  return stats
    .filter((s) => !s.style.startsWith('fill|'))
    .sort((a, b) => Number(isPipe(b)) - Number(isPipe(a)) || b.n_segments - a.n_segments);
}
