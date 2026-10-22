/**
 * Keyboard shortcuts of the sheet viewer (see `tools.ts` for the documented list) plus
 * hold-Space-to-pan.
 */
import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';

import { useSheets } from '@/api/hooks';
import { isEditableTarget, useHotkeys } from '@/lib/useHotkeys';

import { adjacentSheets } from '../lib/sheetNav';
import { ZOOM_STEP } from '../lib/viewport';
import { TOOLS } from '../tools';
import type { ViewerServices } from './context';
import { useViewer } from './store';

export interface HotkeyNav {
  sheetHref: (sheetId: string) => string;
}

export function useViewerHotkeys(services: ViewerServices, nav: HotkeyNav): void {
  const { store, controller, actions, editor, projectId, sheetId, readOnly = false } = services;
  const navigate = useNavigate();
  const { data: sheets } = useSheets(projectId);
  const modal = useViewer((s) => Boolean(s.calibration || s.exampleBox || s.helpOpen));

  const goSheet = (offset: -1 | 1) => {
    if (!sheets) return;
    const { prev, next } = adjacentSheets(sheets, sheetId);
    const target = offset < 0 ? prev : next;
    if (target) navigate(nav.sheetHref(target.id));
  };

  const toolKeys = Object.fromEntries(TOOLS.map((t) => [t.key, () => actions.setTool(t.id)]));

  // Enter belongs to a focused button/link (keyboard users), not to "verify".
  useHotkeys(
    {
      enter: (e) => {
        if (inMenu(e.target) || isActivatable(e.target)) return;
        e.preventDefault();
        if (!actions.finishDraft()) actions.verifySelection();
      },
    },
    { enabled: !modal, preventDefault: false, repeat: false },
  );

  // A closed Select trigger focused by the mouse (the size just picked in the inspector) would
  // also open its list on the Enter that verifies. Cancel its default in the capture phase:
  // Radix skips opening on a prevented event and the Enter hotkey above still verifies.
  // A keyboard-focused (:focus-visible) trigger keeps Enter for opening the list.
  useEffect(() => {
    if (modal) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Enter' || e.repeat || !(e.target instanceof Element)) return;
      if (isEditableTarget(e.target)) return;
      const trigger = e.target.closest('[role=combobox]');
      if (
        trigger &&
        trigger.getAttribute('aria-expanded') !== 'true' &&
        !safeMatches(trigger, ':focus-visible')
      )
        e.preventDefault();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [modal]);

  useHotkeys(
    guardAll({
      ...toolKeys,
      n: () => actions.stepReview(1),
      'shift+n': () => actions.stepReview(-1),
      escape: () => actions.cancel(),
      'delete, backspace': () => {
        if (!actions.removeLastPoint()) actions.deleteSelection();
      },
      'mod+z': () => {
        if (!readOnly) void editor.undo();
      },
      'shift+mod+z, mod+y': () => {
        if (!readOnly) void editor.redo();
      },
      'mod+a': () => actions.selectAll(),
      '0, shift+1': () => controller.fit(),
      'plus, =': () => controller.zoomBy(ZOOM_STEP),
      minus: () => controller.zoomBy(1 / ZOOM_STEP),
      z: () => actions.zoomToSelection(),
      t: () => store.set((s) => ({ tableOpen: !s.tableOpen })),
      '[': () => goSheet(-1),
      ']': () => goSheet(1),
      '?': () => store.set({ helpOpen: true }),
    }),
    { enabled: !modal, repeat: false },
  );

  // Hold Space to pan with any tool.
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (e.code !== 'Space' && e.key !== ' ') return;
      if (isEditableTarget(e.target)) return;
      // A keyboard-focused control keeps Space for activation; after a mouse click it pans.
      const el = e.target instanceof HTMLElement ? e.target : null;
      if (
        el?.closest('button,[role=button],[role=radio],[role=tab],a') &&
        safeMatches(el, ':focus-visible')
      )
        return;
      e.preventDefault();
      if (!e.repeat && !store.get().tempPan) store.set({ tempPan: true });
    };
    const up = (e: KeyboardEvent) => {
      if (e.code === 'Space' || e.key === ' ') store.set({ tempPan: false });
    };
    const blur = () => store.set({ tempPan: false });
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    window.addEventListener('blur', blur);
    return () => {
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
      window.removeEventListener('blur', blur);
    };
  }, [store]);
}

/** Inside an open menu, listbox or popover: keys belong to it (typeahead, navigation). */
function inMenu(target: EventTarget | null): boolean {
  return (
    target instanceof Element &&
    target.closest(
      '[role=menu],[role=listbox],[role=dialog],[data-radix-popper-content-wrapper]',
    ) !== null
  );
}

function isActivatable(target: EventTarget | null): boolean {
  return (
    target instanceof Element &&
    target.closest(
      'button,a[href],tr[tabindex],[role=button],[role=radio],[role=tab],[role=option]',
    ) !== null &&
    safeMatches(target, ':focus-visible')
  );
}

/** Skip every viewer shortcut while focus is in a menu or popover. */
function guardAll(bindings: Record<string, (e: KeyboardEvent) => void>) {
  return Object.fromEntries(
    Object.entries(bindings).map(([combo, handler]) => [
      combo,
      (e: KeyboardEvent) => {
        if (!inMenu(e.target)) handler(e);
      },
    ]),
  );
}

function safeMatches(el: Element, selector: string): boolean {
  try {
    return el.matches(selector);
  } catch {
    return false;
  }
}
