/**
 * Motion tokens and helpers (docs/design/DESIGN_SYSTEM.md, Motion).
 *
 * Most motion is CSS: Radix `data-state` enter/exit classes from tailwindcss-animate, and
 * `transition-colors duration-fast`. These helpers cover the few cases CSS can't: animating an
 * element that is not remounted (page content after a route change), FLIP for list reorders,
 * count-ups on totals, and spinners that only appear after a delay.
 *
 * Rules:
 * - 120 / 180 / 240 ms, never longer than 320 ms (progress loops excepted).
 * - Enter with `easing.out`; exit with `easing.in` at ~70% of the enter duration.
 * - Never animate pan, zoom, tool switching, selection or stepping the review queue.
 * - Reduced motion: fades only, no movement or scale. Every helper here checks it.
 */
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type RefObject,
} from 'react';

/** Durations in ms. Mirrors the `--duration-*` CSS variables in index.css. */
export const duration = {
  instant: 0,
  fast: 120,
  base: 180,
  slow: 240,
  exitFast: 90,
  exitBase: 120,
  exitSlow: 160,
  /** Upper bound for anything in the product UI. */
  max: 320,
} as const;

/** Easing curves. Mirrors `--ease-*`. */
export const easing = {
  /** Things appearing or expanding. */
  out: 'cubic-bezier(0.2, 0, 0, 1)',
  /** Things leaving. */
  in: 'cubic-bezier(0.4, 0, 1, 1)',
  /** State changes in place (color, width). */
  standard: 'cubic-bezier(0.4, 0, 0.2, 1)',
} as const;

const REDUCED_QUERY = '(prefers-reduced-motion: reduce)';

/** True when the OS asks for reduced motion. Safe outside the browser. */
export function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(REDUCED_QUERY).matches
    : false;
}

/**
 * Whether the Web Animations API can run on `el`. False in jsdom (tests), so animated
 * helpers fall back to the end state immediately and tests never wait on motion.
 */
export function canAnimate(el?: Element | null): el is Element {
  return Boolean(el) && typeof (el as Element).animate === 'function';
}

function subscribeReducedMotion(onChange: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return () => {};
  const mql = window.matchMedia(REDUCED_QUERY);
  mql.addEventListener?.('change', onChange);
  return () => mql.removeEventListener?.('change', onChange);
}

/** `prefers-reduced-motion`, live. */
export function useReducedMotion(): boolean {
  return useSyncExternalStore(subscribeReducedMotion, prefersReducedMotion, () => false);
}

export interface EnterOptions {
  /** Rise distance in px (0 = fade only). Default 4. */
  y?: number;
  duration?: number;
  delay?: number;
}

/**
 * Fade (and rise a few px) an element that is already on screen, e.g. page content after a
 * route change. Movement is dropped under reduced motion. Returns the Animation, if any.
 */
export function animateEnter(
  el: Element | null,
  { y = 4, duration: ms = duration.base, delay = 0 }: EnterOptions = {},
): Animation | null {
  if (!canAnimate(el)) return null;
  const move = y !== 0 && !prefersReducedMotion();
  return el.animate(
    move
      ? [
          { opacity: 0, transform: `translateY(${y}px)` },
          { opacity: 1, transform: 'translateY(0)' },
        ]
      : [{ opacity: 0 }, { opacity: 1 }],
    { duration: ms, delay, easing: easing.out, fill: 'backwards' },
  );
}

/**
 * FLIP list animation: children of `ref` with a `data-flip-key` attribute glide to their new
 * position when the list reorders or an item above them leaves (180 ms), and new children
 * fade in. Call with a value that changes when the list changes (e.g. the joined keys).
 *
 *   const listRef = useRef<HTMLOListElement>(null);
 *   useFlip(listRef, items.map((i) => i.id).join());
 *   <ol ref={listRef}>{items.map((i) => <li key={i.id} data-flip-key={i.id}>…</li>)}</ol>
 */
export function useFlip(ref: RefObject<HTMLElement | null>, signature: unknown): void {
  const rects = useRef(new Map<string, DOMRect>());
  const first = useRef(true);
  useLayoutEffect(() => {
    const root = ref.current;
    if (!root) return;
    const nodes = Array.from(root.querySelectorAll<HTMLElement>(':scope > [data-flip-key]'));
    const next = new Map<string, DOMRect>();
    const reduced = prefersReducedMotion();
    for (const node of nodes) {
      const key = node.dataset.flipKey ?? '';
      const rect = node.getBoundingClientRect();
      next.set(key, rect);
      if (first.current || !canAnimate(node)) continue;
      const prev = rects.current.get(key);
      if (!prev) {
        node.animate(
          reduced
            ? [{ opacity: 0 }, { opacity: 1 }]
            : [
                { opacity: 0, transform: 'translateY(6px) scale(0.98)' },
                { opacity: 1, transform: 'none' },
              ],
          { duration: duration.base, easing: easing.out },
        );
        continue;
      }
      const dx = prev.left - rect.left;
      const dy = prev.top - rect.top;
      if (!reduced && (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5)) {
        node.animate(
          [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'translate(0, 0)' }],
          { duration: duration.base, easing: easing.standard },
        );
      }
    }
    rects.current = next;
    first.current = false;
  }, [ref, signature]);
}

/**
 * `true` only after `flag` has been true for `delay` ms, so fast responses never flash a
 * spinner (250 ms by default; use 0 for operations known to be slow).
 */
export function useDelayedFlag(flag: boolean, delay = 250): boolean {
  const [shown, setShown] = useState(flag && delay <= 0);
  useEffect(() => {
    if (!flag) {
      setShown(false);
      return;
    }
    if (delay <= 0) {
      setShown(true);
      return;
    }
    const timer = window.setTimeout(() => setShown(true), delay);
    return () => window.clearTimeout(timer);
  }, [flag, delay]);
  return flag && shown;
}

/**
 * Tween a number from its previous value to `value` (count-up for totals after an edit).
 * The first value shows immediately, nothing animates under reduced motion, and the tween
 * is capped at 320 ms so a recalculated total settles quickly.
 */
export function useCountUp(value: number, ms: number = duration.max): number {
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  useEffect(() => {
    const start = from.current;
    from.current = value;
    if (start === value) return;
    if (
      prefersReducedMotion() ||
      typeof window === 'undefined' ||
      typeof window.requestAnimationFrame !== 'function' ||
      !Number.isFinite(start) ||
      !Number.isFinite(value)
    ) {
      setShown(value);
      return;
    }
    let raf = 0;
    const t0 = performance.now();
    const total = Math.min(ms, duration.max);
    const tick = (now: number) => {
      const t = Math.min(1, (now - t0) / total);
      // ease-out cubic
      const eased = 1 - Math.pow(1 - t, 3);
      setShown(t >= 1 ? value : start + (value - start) * eased);
      if (t < 1) raf = window.requestAnimationFrame(tick);
    };
    raf = window.requestAnimationFrame(tick);
    return () => {
      window.cancelAnimationFrame(raf);
      setShown(value);
    };
  }, [value, ms]);
  return shown;
}

/** Values `useChangeKey` can compare. Anything else (JSX, objects, arrays) never changes the key. */
export type ChangeKeyValue = string | number | boolean | bigint | null | undefined;

function isChangeKeyValue(value: unknown): value is ChangeKeyValue {
  return value === null || (typeof value !== 'object' && typeof value !== 'function');
}

/**
 * A key that changes whenever `value` changes after the first render. Put it on an element's
 * `key` together with the `flash-change` class to briefly highlight a figure that changed.
 *
 * Key on primitives only (a number or a formatted string). A JSX element, object or array is
 * a new reference on every render, so comparing it would bump the key on every render: the
 * keyed element would remount each time and, because the bump itself re-renders, loop. Such
 * values are ignored here (the key stays put), and the type only accepts primitives; pass the
 * underlying number or string instead.
 */
export function useChangeKey(value: ChangeKeyValue): number {
  const [key, setKey] = useState(0);
  const comparable = isChangeKeyValue(value) ? value : undefined;
  const prev = useRef<ChangeKeyValue>(comparable);
  useEffect(() => {
    if (Object.is(prev.current, comparable)) return;
    prev.current = comparable;
    setKey((k) => k + 1);
  }, [comparable]);
  return key;
}
