/**
 * Where each riser label goes next to its marker (see RiserLabelLayer): right of the marker
 * first, then left, then stepped below or above, never over another label or riser marker.
 * A label that fits nowhere is shortened to its tag and arrow, and hidden only when even
 * that collides. Offsets are screen px; `mk` converts them to sheet units.
 */
const CHAR_W = 6.2;
export const LABEL_H = 14;
/** Half the size of a riser marker's keep-out square, in screen px. */
const MARKER_HALF = 7;

/** Label offsets from the marker (screen px), tried in order. */
function candidates(w: number): ReadonlyArray<readonly [number, number]> {
  return [
    [8, -7], // right
    [-8 - w, -7], // left
    [8, 9], // right, below
    [8, -23], // right, above
    [-8 - w, 9], // left, below
    [-8 - w, -23], // left, above
  ];
}

interface Box {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

const overlaps = (a: Box, b: Box): boolean =>
  a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;

export interface RiserLabelPlacement {
  id: string;
  text: string;
  ok: boolean;
  /** Offset of the label's box from the marker, in screen px; null when it is hidden. */
  dx: number;
  dy: number;
  w: number;
  hidden: boolean;
}

/**
 * Place every riser label (screen-px offsets) so no two labels, and no label and another
 * riser marker, overlap at marker scale `mk` (sheet units per screen px).
 */
export function placeRiserLabels(
  risers: readonly { id: string; x: number; y: number; text: string; short: string; ok: boolean }[],
  mk: number,
): RiserLabelPlacement[] {
  const markers: Box[] = risers.map((r) => ({
    x0: r.x - MARKER_HALF * mk,
    y0: r.y - MARKER_HALF * mk,
    x1: r.x + MARKER_HALF * mk,
    y1: r.y + MARKER_HALF * mk,
  }));
  const placed: Box[] = [];
  const order = risers
    .map((r, i) => ({ r, i }))
    .sort((a, b) => a.r.y - b.r.y || a.r.x - b.r.x);
  const out: RiserLabelPlacement[] = [];
  const free = (box: Box) =>
    !placed.some((p) => overlaps(p, box)) && !markers.some((m) => overlaps(m, box));

  for (const { r, i } of order) {
    let result: RiserLabelPlacement | null = null;
    for (const text of r.short === r.text ? [r.text] : [r.text, r.short]) {
      const w = text.length * CHAR_W + 8;
      for (const [dx, dy] of candidates(w)) {
        const x0 = r.x + dx * mk;
        const y0 = r.y + dy * mk;
        const box = { x0, y0, x1: x0 + w * mk, y1: y0 + LABEL_H * mk };
        if (free(box)) {
          placed.push(box);
          result = { id: r.id, text, ok: r.ok, dx, dy, w, hidden: false };
          break;
        }
      }
      if (result) break;
    }
    out[i] = result ?? { id: r.id, text: r.text, ok: r.ok, dx: 8, dy: -7, w: 0, hidden: true };
  }
  return out;
}

/** "WR-1 ↑ 14'-0"" → "WR-1 ↑": the tag and arrow without the length. */
export function shortLabel(text: string): string {
  const parts = text.split(' ');
  return parts.length > 1 ? parts.slice(0, -1).join(' ') : text;
}
