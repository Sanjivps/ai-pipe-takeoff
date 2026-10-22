import { useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from 'react';

import { prefersReducedMotion } from '@/lib/motion';

export interface IndicatorState {
  /** Inline style for the absolutely positioned indicator, or null before it is measured. */
  style: CSSProperties | null;
  /** True once measured: hide per-item fallbacks (e.g. the active tab's own underline). */
  ready: boolean;
}

/**
 * Measures the active item inside `listRef` (matched by `activeSelector`) so a single
 * indicator (tab underline, segmented thumb) can slide between items. Re-measures on every
 * render, on resize and once fonts load. The first placement doesn't animate.
 */
export function useIndicator(
  listRef: RefObject<HTMLElement | null>,
  activeSelector: string,
  axis: 'x' | 'both' = 'x',
): IndicatorState {
  const [state, setState] = useState<IndicatorState>({ style: null, ready: false });
  const placed = useRef(false);
  // The last measurement handed to React. Measuring runs after every render; asking React to
  // store the same position again can keep a list re-rendering in a loop while other layout
  // effects on the page settle, so only a real change is sent.
  const last = useRef('');

  useLayoutEffect(() => {
    const list = listRef.current;
    if (!list) return;

    const measure = () => {
      const active = list.querySelector<HTMLElement>(activeSelector);
      if (!active || active.offsetWidth === 0) {
        last.current = '';
        setState((prev) => (prev.style ? { style: null, ready: false } : prev));
        return;
      }
      const animate = placed.current && !prefersReducedMotion();
      const style: CSSProperties = {
        width: active.offsetWidth,
        transform:
          axis === 'both'
            ? `translate(${active.offsetLeft}px, ${active.offsetTop}px)`
            : `translateX(${active.offsetLeft}px)`,
        ...(axis === 'both' ? { height: active.offsetHeight } : null),
        transitionProperty: animate ? 'transform, width, height' : 'none',
      };
      placed.current = true;
      const key = `${String(style.width)}|${String(style.transform)}|${String(style.height)}`;
      if (key === last.current) return;
      last.current = key;
      setState((prev) =>
        prev.ready &&
        prev.style?.width === style.width &&
        prev.style?.transform === style.transform &&
        prev.style?.height === style.height
          ? prev
          : { style, ready: true },
      );
    };

    measure();
    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null;
    observer?.observe(list);
    const fonts = typeof document !== 'undefined' ? document.fonts : undefined;
    let cancelled = false;
    void fonts?.ready.then(() => {
      if (!cancelled) measure();
    });
    return () => {
      cancelled = true;
      observer?.disconnect();
    };
  });

  return state;
}
