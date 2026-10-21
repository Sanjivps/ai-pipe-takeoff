/**
 * Item identity and small item helpers shared by the canvas, inspector, table and editor.
 *
 * Items of the three kinds live in separate collections with their own ids, so the viewer
 * addresses them with a single string key: `pipe:<id>`, `fitting:<id>`, `fixture:<id>`.
 */
import type {
  BBox,
  FittingOut,
  FixtureOut,
  ItemKind,
  PipeOut,
  Point,
  SheetDetail,
} from '@/api/types';
import { bboxOfPoints } from '@/lib/geometry';

export type { ItemKind };

export type ItemKey = `${ItemKind}:${string}`;

export type AnyItem =
  | { kind: 'pipe'; item: PipeOut }
  | { kind: 'fitting'; item: FittingOut }
  | { kind: 'fixture'; item: FixtureOut };

export const ITEM_KINDS: readonly ItemKind[] = ['pipe', 'fitting', 'fixture'];

export const KIND_LABEL: Record<ItemKind, { one: string; many: string }> = {
  pipe: { one: 'pipe', many: 'pipes' },
  fitting: { one: 'fitting', many: 'fittings' },
  fixture: { one: 'fixture', many: 'fixtures' },
};

export const itemKey = (kind: ItemKind, id: string): ItemKey => `${kind}:${id}`;

export function parseItemKey(key: string): { kind: ItemKind; id: string } | null {
  const i = key.indexOf(':');
  if (i <= 0) return null;
  const kind = key.slice(0, i);
  if (kind !== 'pipe' && kind !== 'fitting' && kind !== 'fixture') return null;
  const id = key.slice(i + 1);
  return id ? { kind, id } : null;
}

/** Group keys by kind (unknown keys are ignored). */
export function splitKeys(keys: Iterable<string>): Record<ItemKind, string[]> {
  const out: Record<ItemKind, string[]> = { pipe: [], fitting: [], fixture: [] };
  for (const key of keys) {
    const parsed = parseItemKey(key);
    if (parsed) out[parsed.kind].push(parsed.id);
  }
  return out;
}

/** Fast lookup of the sheet's items by key. Rebuild when the detail changes. */
export class ItemLookup {
  private readonly map = new Map<string, AnyItem>();

  constructor(detail: Pick<SheetDetail, 'pipes' | 'fittings' | 'fixtures'> | undefined) {
    if (!detail) return;
    for (const item of detail.pipes) this.map.set(itemKey('pipe', item.id), { kind: 'pipe', item });
    for (const item of detail.fittings)
      this.map.set(itemKey('fitting', item.id), { kind: 'fitting', item });
    for (const item of detail.fixtures)
      this.map.set(itemKey('fixture', item.id), { kind: 'fixture', item });
  }

  get(key: string | null | undefined): AnyItem | undefined {
    return key ? this.map.get(key) : undefined;
  }

  has(key: string): boolean {
    return this.map.has(key);
  }

  get size(): number {
    return this.map.size;
  }
}

/** Half-size (in points) of the box used to frame a point-like item. */
const POINT_ITEM_PAD = 6;

/** Bounding box of any item, in sheet points. */
export function anyItemBBox(entry: AnyItem): BBox {
  switch (entry.kind) {
    case 'pipe':
      return bboxOfPoints(entry.item.points) ?? [0, 0, 0, 0];
    case 'fitting':
      return [
        entry.item.x - POINT_ITEM_PAD,
        entry.item.y - POINT_ITEM_PAD,
        entry.item.x + POINT_ITEM_PAD,
        entry.item.y + POINT_ITEM_PAD,
      ];
    case 'fixture':
      return entry.item.bbox;
  }
}

/** A representative point of an item (pipe midpoint by length, fitting point, fixture center). */
export function anyItemAnchor(entry: AnyItem): Point {
  switch (entry.kind) {
    case 'pipe': {
      const pts = entry.item.points;
      if (pts.length === 0) return [0, 0];
      // Midpoint by length.
      let total = 0;
      for (let i = 1; i < pts.length; i += 1) {
        total += Math.hypot(pts[i]![0] - pts[i - 1]![0], pts[i]![1] - pts[i - 1]![1]);
      }
      let remaining = total / 2;
      for (let i = 1; i < pts.length; i += 1) {
        const a = pts[i - 1]!;
        const b = pts[i]!;
        const seg = Math.hypot(b[0] - a[0], b[1] - a[1]);
        if (remaining <= seg && seg > 0) {
          const f = remaining / seg;
          return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
        }
        remaining -= seg;
      }
      return [pts[0]![0], pts[0]![1]];
    }
    case 'fitting':
      return [entry.item.x, entry.item.y];
    case 'fixture': {
      const [x0, y0, x1, y1] = entry.item.bbox;
      return [(x0 + x1) / 2, (y0 + y1) / 2];
    }
  }
}

/** Points of a pipe as an SVG `points` attribute. */
export function svgPoints(points: readonly Point[]): string {
  let out = '';
  for (const [x, y] of points) out += `${round2(x)},${round2(y)} `;
  return out.trimEnd();
}

const round2 = (v: number): number => Math.round(v * 100) / 100;
