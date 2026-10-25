/**
 * Keyboard shortcuts of the sheet viewer (see `tools.ts` for the documented list) plus
 * hold-Space-to-pan.
 *
 * Who owns Enter (and Space) on a focused control is decided by how the control got focus,
 * not by `:focus-visible` at keydown time (Chrome turns it on during that very keydown):
 * a button, chip, tab or row the mouse focused leaves Enter to "verify" (and Space to pan);
 * one reached with Tab or the arrow keys keeps them for itself (`pointerFocused`).
 */
import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';

import { useSheets } from '@/api/hooks';
import { isEditableTarget, useHotkeys } from '@/lib/useHotkeys';

import { focusDrawing, focusInspectorField, insideInspector } from '../lib/focus';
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
    if (target) void navigate(nav.sheetHref(target.id));
  };

  const toolKeys = Object.fromEntries(TOOLS.map((t) => [t.key, () => actions.setTool(t.id)]));

  useInputModality();

  /**
   * N / Shift+N from a header or toolbar control: the loop moves, and the drawing takes focus
   * so the documented Enter verifies instead of following the link or pressing the button.
   * Inspector controls keep it (they act on the selection anyway).
   */
  const step = (e: KeyboardEvent, direction: 1 | -1) => {
    const before = store.get().reviewKey;
    if (!actions.stepReview(direction)) return;
    const moved = store.get().reviewKey !== before;
    if (moved && isActivatable(e.target) && !insideInspector(e.target)) focusDrawing();
  };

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

  // A closed Select trigger (the size just picked in the inspector):
  //  - turns printable keys into typeahead that changes the value ('n' -> 'Not set',
  //    't' -> 'Tee'), on an item the person may already have left. In the viewer letters and
  //    digits are shortcuts, so cancel the default: Radix's composeEventHandlers then skips
  //    its handler and useHotkeys (bubble phase) still runs the shortcut. Space and the
  //    arrow keys still open the list.
  //  - focused by the mouse would also open its list on the Enter that verifies. Cancel that
  //    too: Radix skips opening on a prevented event and the Enter hotkey above verifies. A
  //    keyboard-focused trigger keeps Enter for opening the list.
  useEffect(() => {
    if (modal) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing || !(e.target instanceof Element)) return;
      if (isEditableTarget(e.target)) return;
      const trigger = e.target.closest('[role=combobox]');
      if (!trigger || trigger.getAttribute('aria-expanded') === 'true') return;
      const printable =
        e.key.length === 1 && e.key !== ' ' && !e.ctrlKey && !e.metaKey && !e.altKey;
      if (printable) {
        e.preventDefault();
        return;
      }
      if (e.key === 'Enter' && !e.repeat && pointerFocused.has(trigger)) e.preventDefault();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [modal]);

  useHotkeys(
    guardAll({
      ...toolKeys,
      n: (e) => step(e, 1),
      'shift+n': (e) => step(e, -1),
      // Edit the selection: to its first field on the right, and back to the drawing.
      i: (e) => {
        if (insideInspector(e.target)) focusDrawing();
        else focusInspectorField('first');
      },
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
      if (el?.closest('button,[role=button],[role=radio],[role=tab],a') && !pointerFocused.has(el))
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

/**
 * A keyboard-focused control that takes Enter itself (a button, link, chip, tab or row). One
 * the mouse focused does not: Enter there verifies the selection.
 */
function isActivatable(target: EventTarget | null): boolean {
  return (
    target instanceof Element &&
    target.closest(
      'button,a[href],tr[tabindex],[role=button],[role=radio],[role=tab],[role=option]',
    ) !== null &&
    !pointerFocused.has(target)
  );
}

/** Elements that took focus from a pointer press (and have not been reached by keys since). */
const pointerFocused = new WeakSet<Element>();
/** Keys that move focus: what they land on is keyboard-owned. */
const NAV_KEYS = new Set(['Tab', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End']);

/**
 * Track how focus arrives: the last input before a focus decides (a pointer press, or a key).
 * Radix gives focus back to a Select trigger after a mouse pick in its list: still the
 * pointer's. Focus moved by Tab, the arrow keys (the chip grid moves focus with .focus() after
 * its keydown), Home or End is the keyboard's.
 */
function useInputModality(): void {
  useEffect(() => {
    let pointer = false;
    const onPointerDown = () => {
      pointer = true;
    };
    const onKeyDown = (e: KeyboardEvent) => {
      // Focus a key moves (N to the drawing, I to the inspector, Enter's next item) is the
      // keyboard's; the control the mouse focused keeps its mark until a key moves on it.
      pointer = false;
      if (NAV_KEYS.has(e.key) && document.activeElement)
        pointerFocused.delete(document.activeElement);
    };
    const onFocusIn = (e: FocusEvent) => {
      if (!(e.target instanceof Element)) return;
      if (pointer) pointerFocused.add(e.target);
      else pointerFocused.delete(e.target);
    };
    window.addEventListener('pointerdown', onPointerDown, true);
    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('focusin', onFocusIn, true);
    return () => {
      window.removeEventListener('pointerdown', onPointerDown, true);
      window.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('focusin', onFocusIn, true);
    };
  }, []);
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
