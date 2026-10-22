import { useRef } from 'react';

/**
 * When one dialog hands over to another (palette → Keyboard shortcuts), the second one opened
 * from inside the first, so its own opener disappears. The first dialog leaves its opener here
 * for the second to return to.
 */
let handoff: HTMLElement | null = null;

/**
 * Return keyboard focus to whatever opened a controlled dialog (DESIGN_SYSTEM.md, Dialogs).
 *
 * Radix restores focus through its `DialogTrigger`, but every dialog in the app is controlled
 * (`open` / `onOpenChange`), so without this focus fell back to `<body>` after Escape or Cancel.
 * Call `capture` from `onOpenAutoFocus` (focus is still on the opener then) and pass `restore`
 * as `onCloseAutoFocus`.
 */
export function useReturnFocus() {
  const ref = useRef<HTMLElement | null>(null);

  const capture = () => {
    let el = document.activeElement as HTMLElement | null;
    // Opened from a dropdown menu item: the item is about to unmount, so return to the menu's
    // trigger button instead.
    const menu = el?.closest<HTMLElement>('[role=menu][aria-labelledby]');
    const triggerId = menu?.getAttribute('aria-labelledby');
    if (triggerId) el = document.getElementById(triggerId) ?? el;
    ref.current = el && el !== document.body ? el : null;
  };

  const restore = (event: Event) => {
    let el = ref.current;
    ref.current = null;
    if (!el?.isConnected) el = handoff?.isConnected ? handoff : null;
    // Another dialog took over (palette → New project): leave focus with it, and let it
    // return to this dialog's opener when it closes.
    if (document.querySelector('[role=dialog][data-state=open]')) {
      handoff = el;
      return;
    }
    handoff = null;
    // The opener is gone (e.g. a command navigated away): let Radix do its default.
    if (!el) return;
    event.preventDefault();
    el.focus({ preventScroll: true });
  };

  return { capture, restore };
}
