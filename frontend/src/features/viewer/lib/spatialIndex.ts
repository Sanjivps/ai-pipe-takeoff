/**
 * Uniform-grid spatial hash for axis-aligned boxes. Sheets carry thousands of pipe segments,
 * so hit testing, marquee selection and snapping query this instead of scanning everything.
 *
 * Insert is O(cells covered); a query returns each value at most once (deduplicated with a
 * per-query stamp, no Set allocation per lookup).
 */
import type { BBox } from '@/api/types';

/** Cap on the cells one entry may cover, so a huge box can't blow up memory. */
const MAX_CELLS_PER_ENTRY = 4096;

export class GridIndex<T> {
  private readonly cells = new Map<number, number[]>();
  private readonly values: T[] = [];
  private readonly boxes: BBox[] = [];
  private readonly stamps: number[] = [];
  /** Entries too large for the grid; always returned as candidates. */
  private readonly oversized: number[] = [];
  private stamp = 0;

  constructor(private readonly cellSize = 32) {
    if (!(cellSize > 0)) throw new Error('cellSize must be positive');
  }

  get size(): number {
    return this.values.length;
  }

  insert(box: BBox, value: T): void {
    if (!box.every(Number.isFinite)) return;
    const idx = this.values.length;
    this.values.push(value);
    this.boxes.push(box);
    this.stamps.push(0);
    const [cx0, cy0, cx1, cy1] = this.cellRange(box);
    if ((cx1 - cx0 + 1) * (cy1 - cy0 + 1) > MAX_CELLS_PER_ENTRY) {
      this.oversized.push(idx);
      return;
    }
    for (let cy = cy0; cy <= cy1; cy += 1) {
      for (let cx = cx0; cx <= cx1; cx += 1) {
        const k = cellKey(cx, cy);
        const bucket = this.cells.get(k);
        if (bucket) bucket.push(idx);
        else this.cells.set(k, [idx]);
      }
    }
  }

  /** Values whose boxes intersect `box` (touching counts). */
  query(box: BBox): T[] {
    const out: T[] = [];
    this.visit(box, (value) => {
      out.push(value);
    });
    return out;
  }

  /**
   * Call `fn` once for each value whose box intersects `box`. Return `false` from `fn` to stop.
   */
  visit(box: BBox, fn: (value: T, box: BBox) => boolean | void): void {
    if (!box.every((n) => !Number.isNaN(n))) return;
    this.stamp += 1;
    const stamp = this.stamp;
    const check = (idx: number): boolean => {
      if (this.stamps[idx] === stamp) return true;
      this.stamps[idx] = stamp;
      const b = this.boxes[idx]!;
      if (b[0] > box[2] || b[2] < box[0] || b[1] > box[3] || b[3] < box[1]) return true;
      return fn(this.values[idx]!, b) !== false;
    };
    for (const idx of this.oversized) if (!check(idx)) return;
    const [cx0, cy0, cx1, cy1] = this.cellRange(box);
    // A query box larger than the populated area: scan entries directly instead of empty cells.
    if ((cx1 - cx0 + 1) * (cy1 - cy0 + 1) > this.cells.size * 4) {
      for (let idx = 0; idx < this.values.length; idx += 1) if (!check(idx)) return;
      return;
    }
    for (let cy = cy0; cy <= cy1; cy += 1) {
      for (let cx = cx0; cx <= cx1; cx += 1) {
        const bucket = this.cells.get(cellKey(cx, cy));
        if (!bucket) continue;
        for (const idx of bucket) if (!check(idx)) return;
      }
    }
  }

  private cellRange(box: BBox): [number, number, number, number] {
    const s = this.cellSize;
    return [
      Math.floor(box[0] / s),
      Math.floor(box[1] / s),
      Math.floor(box[2] / s),
      Math.floor(box[3] / s),
    ];
  }
}

/** Pack two cell coordinates into one number key (cells within ±2^20 per axis). */
function cellKey(cx: number, cy: number): number {
  return (cx + 1_048_576) * 2_097_152 + (cy + 1_048_576);
}
