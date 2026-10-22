import { useEffect, type RefObject } from 'react';

/**
 * Focus for content that replaces a dropzone (DESIGN_SYSTEM.md §8). Choosing a file swaps the
 * dropzone for a progress or result view, and the focused dropzone goes with it, which drops
 * keyboard focus to <body>. The upload handler calls `requestFocusWhenReady(key)`; the content
 * that takes the dropzone's place calls `useFocusWhenReady(key, ref)` on its heading (with
 * `tabIndex={-1}`), which takes focus once it is on screen, but only when focus was lost on
 * the way (it is on <body>, or on an element that has gone). A request is used once and
 * expires after two minutes, so the page never takes focus from where the user has moved it.
 */
const pending = new Map<string, number>();
const TTL_MS = 120_000;

export function requestFocusWhenReady(key: string): void {
  pending.set(key, Date.now() + TTL_MS);
}

/** Forget a request (the upload failed and the dropzone stays). */
export function cancelFocusWhenReady(key: string): void {
  pending.delete(key);
}

export function useFocusWhenReady(key: string, ref: RefObject<HTMLElement | null>): void {
  // No dependency list: checks after every render, so it fires on the render that shows `ref`.
  useEffect(() => {
    const until = pending.get(key);
    const el = ref.current;
    if (until === undefined || !el) return;
    pending.delete(key);
    if (Date.now() > until) return;
    const active = document.activeElement;
    const lost = !active || active === document.body || !active.isConnected;
    if (lost) el.focus({ preventScroll: false });
  });
}
