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
    if (l < 0.35) return 'dark gray';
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
 * A distinct name per listed style: `describeLineStyle`, and where two styles still read the
 * same, what tells them apart: the weight ("thinner" / "thicker"), else the shade ("darker" /
 * "lighter"), else the dash pattern or CAD layer, else "style 2 of 3". The panel asks the
 * estimator to reclassify a style by its name, so two rows never share one.
 */
export function lineStyleNames(styles: readonly StyleStatOut[]): Map<string, string> {
  const out = new Map<string, string>();
  const groups = new Map<string, StyleStatOut[]>();
  for (const s of styles) {
    const name = describeLineStyle(s);
    out.set(s.style, name);
    groups.set(name, [...(groups.get(name) ?? []), s]);
  }
  for (const [name, group] of groups) {
    if (group.length < 2) continue;
    const base = name.replace(/ line$/, '');
    const notes = distinguish(group);
    group.forEach((s, i) => {
      const note = notes?.get(s.style) ?? `style ${i + 1} of ${group.length}`;
      out.set(s.style, `${base} line · ${note}`);
    });
  }
  return out;
}

/** Relative words for 2 (or more) values: thinner / thicker, thinnest … thickest. */
function ranked(
  group: readonly StyleStatOut[],
  value: (s: StyleStatOut) => number,
  [less, more, least, most]: readonly [string, string, string, string],
): Map<string, string> | null {
  const values = group.map(value);
  if (new Set(values).size !== group.length) return null;
  const order = [...group].sort((a, b) => value(a) - value(b));
  const words = new Map<string, string>();
  order.forEach((s, i) => {
    const word =
      order.length === 2
        ? i === 0
          ? less
          : more
        : i === 0
          ? least
          : i === order.length - 1
            ? most
            : order.length === 3
              ? `middle ${less === 'thinner' ? 'weight' : 'shade'}`
              : `${i + 1} of ${order.length} by ${less === 'thinner' ? 'weight' : 'shade'}`;
    words.set(s.style, word);
  });
  return words;
}

function lightness(hex: string): number {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return 0;
  const n = parseInt(m[1]!, 16);
  const r = (n >> 16) / 255;
  const g = ((n >> 8) & 0xff) / 255;
  const b = (n & 0xff) / 255;
  return (Math.max(r, g, b) + Math.min(r, g, b)) / 2;
}

function distinguish(group: readonly StyleStatOut[]): Map<string, string> | null {
  const byWeight = ranked(group, (s) => s.width, ['thinner', 'thicker', 'thinnest', 'thickest']);
  if (byWeight) return byWeight;
  const byShade = ranked(group, (s) => -lightness(s.color), [
    'lighter',
    'darker',
    'lightest',
    'darkest',
  ]);
  if (byShade) return byShade;
  const layers = group.map((s) => s.layer?.trim() ?? '');
  if (layers.every(Boolean) && new Set(layers).size === group.length)
    return new Map(group.map((s, i) => [s.style, `layer ${layers[i]}`]));
  return null;
}

/** Pipe pens and the styles the estimator changed: always in the collapsed line-style list. */
export function isKeyLineStyle(s: StyleStatOut): boolean {
  return s.classification != null || Boolean(s.overridden);
}

/**
 * Styles worth listing: no fills, pens read as pipe and styles the estimator changed first
 * (most segments first), then the rest by segment count.
 */
export function orderLineStyles(stats: readonly StyleStatOut[]): StyleStatOut[] {
  const isPipe = isKeyLineStyle;
  return stats
    .filter((s) => !s.style.startsWith('fill|'))
    .sort((a, b) => Number(isPipe(b)) - Number(isPipe(a)) || b.n_segments - a.n_segments);
}
