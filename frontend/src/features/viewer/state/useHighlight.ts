/**
 * Apply a "Show on drawing" request (`?highlight=` ids) to the open sheet: select and trace
 * the items, then bring them into view once the canvas is measured.
 */
import { useEffect, useRef } from 'react';

import { bboxesUnion } from '@/lib/geometry';

import { resolveHighlight, type HighlightRequest } from '../lib/highlight';
import { anyItemBBox, type AnyItem } from '../lib/items';
import type { ViewerModel, ViewerServices } from './context';

export function useApplyHighlight(
  request: HighlightRequest | null | undefined,
  services: ViewerServices,
  model: ViewerModel,
): void {
  const { store, controller } = services;
  const modelRef = useRef(model);
  modelRef.current = model;
  const signature = request
    ? `${request.source}|${request.ref ?? ''}|${request.label ?? ''}|${request.ids.join(',')}`
    : '';

  useEffect(() => {
    if (!request) return;
    const { lookup } = modelRef.current;
    const keys = resolveHighlight(request.ids, (k) => lookup.has(k));
    store.set({
      highlight: new Set(keys),
      highlightInfo: {
        requested: request.ids.length,
        label: request.label,
        source: request.source,
        ref: request.ref,
      },
      selection: new Set(keys),
      tool: 'select',
    });
    if (keys.length === 0) return;
    const box = bboxesUnion(
      keys
        .map((k) => lookup.get(k))
        .filter((e): e is AnyItem => Boolean(e))
        .map(anyItemBBox),
    );
    if (!box) return;
    let frame = 0;
    let tries = 0;
    const tick = () => {
      // Framing needs the measured canvas; give up waiting after about a second.
      if (!controller.ready && tries++ < 60) {
        frame = requestAnimationFrame(tick);
        return;
      }
      // No animation: the highlight bar appearing resizes the canvas, which would cancel it
      // (a resize keeps the centre and the zoom, so the jump survives it).
      controller.frame(box, { animate: false });
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
    // `signature` stands for the request's content.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature, store, controller]);
}
