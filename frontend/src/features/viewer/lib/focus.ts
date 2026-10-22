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

/** The inspector panel (Inspector, `data-viewer-inspector`). */
export const inspectorPanel = (): HTMLElement | null =>
  document.querySelector<HTMLElement>('[data-viewer-inspector]');

/** `target` is inside the inspector panel. */
export const insideInspector = (target: EventTarget | null): boolean =>
  target instanceof Node && (inspectorPanel()?.contains(target) ?? false);

/**
 * Focus a field of the inspector: `size` (the Size list), `system` (the system chips: the
 * checked chip, else the first), or `first`, the first field of whatever it shows (system
 * chips, a type list, a tag), falling back to its heading. True when something took focus.
 */
export function focusInspectorField(field: 'size' | 'system' | 'first'): boolean {
  const panel = inspectorPanel();
  if (!panel) return false;
  const selectors = {
    size: '[data-inspector-field="size"] [role=combobox]',
    system: '[role=radiogroup] [role=radio][tabindex="0"]',
    first:
      '[role=radiogroup] [role=radio][tabindex="0"], [role=combobox]:not([disabled]), input:not([type=hidden]):not([disabled])',
  } as const;
  const el =
    panel.querySelector<HTMLElement>(selectors[field]) ??
    (field === 'first'
      ? panel.querySelector<HTMLElement>('[data-inspector-heading], [data-sheet-heading]')
      : null);
  if (!el) return false;
  el.focus({ preventScroll: false });
  return document.activeElement === el;
}
