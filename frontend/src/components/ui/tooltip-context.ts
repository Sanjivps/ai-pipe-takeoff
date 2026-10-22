import { createContext } from 'react';

/** True inside `<TooltipProvider>`; lets `<Tooltip>` work standalone (e.g. in tests). */
export const TooltipProviderContext = createContext(false);

/**
 * A menu or popover that closes hands focus back to its trigger, and a focused trigger would
 * open its tooltip ("More actions") on top of what the user just went back to. Menus and
 * popovers call `holdTooltipFor(trigger)` as they return focus; that trigger's tooltip stays
 * closed until the pointer leaves it or focus moves on.
 */
let held: { el: Element; until: number } | null = null;

export function holdTooltipFor(trigger: Element | null, ms = 300): void {
  held = trigger ? { el: trigger, until: Date.now() + ms } : null;
}

/** The trigger a closing menu or popover named (by `aria-labelledby` / `aria-controls`). */
export function triggerOf(content: EventTarget | null): Element | null {
  if (!(content instanceof Element)) return null;
  const labelledBy = content.getAttribute('aria-labelledby');
  if (labelledBy) return document.getElementById(labelledBy);
  return content.id ? document.querySelector(`[aria-controls="${CSS.escape(content.id)}"]`) : null;
}

/** True once, when `trigger` is the one a menu just returned focus to. */
export function takeTooltipHold(trigger: Element | null): boolean {
  const hit = held !== null && held.el === trigger && Date.now() < held.until;
  if (hit) held = null;
  return hit;
}
