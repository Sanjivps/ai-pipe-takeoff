/**
 * Where keyboard focus goes when the control that had it is about to disappear (a verified
 * item's button, a deleted item's inspector, the closed tips card): a known point in the
 * viewer instead of <body>, so the next Tab and a screen reader keep their place.
 */

/**
 * Focus the drawing (SheetCanvas, `data-viewer-drawing`; a Tab stop where arrow keys pan and
 * Enter / N / Del act on the selection) without scrolling. True when it was there to focus.
 */
export function focusDrawing(): boolean {
  const el = document.querySelector<HTMLElement>('[data-viewer-drawing]');
  if (!el) return false;
  el.focus({ preventScroll: true });
  return document.activeElement === el;
}

/** Focus has fallen back to the page itself (the focused element was removed). */
export const focusLost = (): boolean =>
  document.activeElement == null || document.activeElement === document.body;
