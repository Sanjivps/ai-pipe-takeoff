import { useEffect, useRef } from 'react';

/**
 * When one dialog hands over to another (palette → Keyboard shortcuts), the second one opened
 * from inside the first, so its own opener disappears. The first dialog leaves its opener here
 * for the second to return to.
 */
let handoff: HTMLElement | null = null;

/**
 * The last element focused outside any dialog. Radix skips `onOpenAutoFocus` when a field
 * inside the dialog takes focus itself (`autoFocus`, the palette's search box), so `capture`
 * never runs for those; this is what they return to instead.
 */
let lastOutside: HTMLElement | null = null;
let tracking = false;

/** A dropdown menu item is about to unmount: its menu's trigger button stands in for it. */
function opener(el: HTMLElement): HTMLElement {
  const menu = el.closest<HTMLElement>('[role=menu][aria-labelledby]');
  const triggerId = menu?.getAttribute('aria-labelledby');
  return (triggerId && document.getElementById(triggerId)) || el;
}

function trackFocus() {
  if (tracking || typeof document === 'undefined') return;
  tracking = true;
  document.addEventListener(
    'focusin',
    (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement) || target === document.body) return;
      if (target.closest('[role=dialog], [role=alertdialog]')) return;
      lastOutside = opener(target);
    },
    true,
  );
}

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
  const captured = useRef(false);

  useEffect(trackFocus, []);

  const capture = () => {
    trackFocus();
    const el = document.activeElement as HTMLElement | null;
    captured.current = true;
    ref.current = el && el !== document.body ? opener(el) : null;
  };

  const restore = (event: Event) => {
    let el = captured.current ? ref.current : lastOutside;
    ref.current = null;
    captured.current = false;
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

  /** Forget the opener without moving focus (the dialog's command opened another page). */
  const discard = () => {
    ref.current = null;
    captured.current = false;
    handoff = null;
  };

  return { capture, restore, discard };
}
