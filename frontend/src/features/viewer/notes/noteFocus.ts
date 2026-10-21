/**
 * The keyed-note markers located on the drawing from the Notes panel ("show on drawing"),
 * per sheet. A tiny external store so the canvas layer re-renders without the panel.
 */
import { useSyncExternalStore } from 'react';

import type { BBox } from '@/api/types';

export interface NoteFocus {
  sheetId: string;
  /** Boxes (sheet points) to mark: the marker shapes of the chosen note. */
  boxes: BBox[];
  /** What is shown, for the screen-reader status, e.g. "Keyed note 3". */
  label: string;
}

let current: NoteFocus | null = null;
const listeners = new Set<() => void>();

export function setNoteFocus(next: NoteFocus | null): void {
  current = next;
  for (const l of listeners) l();
}

export function getNoteFocus(): NoteFocus | null {
  return current;
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The located boxes for `sheetId` (empty when another sheet or nothing is located). */
export function useNoteFocus(sheetId: string): NoteFocus | null {
  const focus = useSyncExternalStore(subscribe, getNoteFocus, getNoteFocus);
  return focus && focus.sheetId === sheetId ? focus : null;
}

/** Union of boxes, padded by `pad` points. */
export function framingBox(boxes: readonly BBox[], pad = 0): BBox | null {
  if (boxes.length === 0) return null;
  let [x0, y0, x1, y1] = boxes[0]!;
  for (const [a, b, c, d] of boxes.slice(1)) {
    x0 = Math.min(x0, a);
    y0 = Math.min(y0, b);
    x1 = Math.max(x1, c);
    y1 = Math.max(y1, d);
  }
  return [x0 - pad, y0 - pad, x1 + pad, y1 + pad];
}
